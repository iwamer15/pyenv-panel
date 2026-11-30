"""GUI/CLIどちらからも呼び出せる、機能をまとめたサービス層。"""
from __future__ import annotations

from pathlib import Path

from dataclasses import dataclass, field

from packaging.utils import canonicalize_name

from . import scanner, status, tools_registry, venv_manager
from .venv_manager import EnvInfo
from .config import RuntimePaths, write_user_config
from .manifest import ManifestData, ManifestError, load_manifest
from .models import ScanReport, SyncResult
from .python_installer import PythonInstallResult, install_python_silently
from .requirements_file import RequirementsFileError, parse_dependency_file
from .syncer import install_npm, install_specs, sync_packages
from .tool_compare import InstallTarget, LibraryTable, build_library_table


def run_scan(paths: RuntimePaths, target_python: str, group: str = "default") -> tuple[ManifestData, ScanReport]:
    manifest = load_manifest(paths.manifest_path, group=group)

    local_version = scanner.get_local_python_version(target_python)
    installed = scanner.get_installed_packages(target_python)
    diff_items = scanner.compute_diff(manifest, installed)
    extra_count = scanner.count_extra_packages(manifest, installed)

    report = ScanReport(
        hostname=status.current_hostname(),
        user=status.current_user(),
        checked_at=status.now_iso(),
        local_python_version=local_version,
        manifest_python_version=manifest.python_version,
        python_compliant=(local_version == manifest.python_version),
        diff_items=diff_items,
        extra_package_count=extra_count,
    )
    return manifest, report


def run_sync_and_report(
    paths: RuntimePaths,
    target_python: str,
    manifest: ManifestData,
    report: ScanReport,
    progress_cb=None,
):
    wheelhouse = Path(manifest.wheelhouse_dir_name)
    wheels_dir = wheelhouse if wheelhouse.is_absolute() else paths.root / manifest.wheelhouse_dir_name

    results = sync_packages(target_python, wheels_dir, report.diff_items, progress_cb=progress_cb)

    # 再スキャンして最新状態を反映
    _, refreshed_report = run_scan(paths, target_python, group=manifest.group)
    refreshed_report.last_sync_at = status.now_iso()
    status.write_status_report(paths.status_dir, refreshed_report)
    return results, refreshed_report


def run_python_install(paths: RuntimePaths, manifest: ManifestData, progress_cb=None) -> PythonInstallResult:
    """マニフェストの要求バージョンでPython本体をサイレントインストールし、
    成功した場合は以降このツールが使う対象PythonをローカルAPPDATA配下の
    インストール先に切り替える（config.iniへ保存）。"""
    result = install_python_silently(paths, manifest, progress_cb=progress_cb)
    if result.success and result.python_exe is not None:
        write_user_config(root=str(paths.root), target_python=str(result.python_exe))
    return result


# ---------------------------------------------------------------------------
# ツール別ライブラリ（登録ツールの requirements.txt と実環境の比較）
# ---------------------------------------------------------------------------

@dataclass
class ToolsScanResult:
    registry: tools_registry.ToolsRegistry
    table: LibraryTable
    local_python_version: str
    target_python: str
    tool_envs: dict = field(default_factory=dict)   # tool_id → venv_manager.EnvInfo


def tool_env_info(paths: RuntimePaths, tool, target_python: str) -> EnvInfo:
    if tool.language != "python" or tool.env_mode != "venv":
        return EnvInfo(mode="shared", python=target_python)
    venv_dir = tools_registry.tool_venv_dir(paths, tool)
    status, version = venv_manager.probe(venv_dir)
    return EnvInfo(
        mode="venv", venv_dir=venv_dir, status=status, python=str(venv_manager.venv_python(venv_dir)),
        python_version=version,
        location_warnings=venv_manager.check_location(venv_dir.parent) if venv_dir.name == ".venv" else [],
    )


def run_tools_scan(paths: RuntimePaths, target_python: str) -> ToolsScanResult:
    registry = tools_registry.load_registry(paths)

    tool_reqs, warnings, errors, npm_installed = {}, {}, {}, {}
    tool_envs = {t.id: tool_env_info(paths, t, target_python) for t in registry.tools}
    for tool in registry.tools:
        try:
            parsed = parse_dependency_file(tools_registry.resolve_requirements_path(paths, tool))
        except RequirementsFileError as e:
            errors[tool.id] = str(e)
            continue
        env = tool_envs[tool.id]
        venv_installed = {}
        if env.mode == "venv" and env.status == "ok":
            try:
                venv_installed = {canonicalize_name(k): v for k, v in scanner.get_installed_packages(env.python).items()}
            except scanner.ScanError as e:
                warnings.setdefault(tool.id, []).append(f"専用環境のライブラリ一覧を取得できませんでした: {e}")
        for req in parsed.requirements:
            if env.mode == "venv" and req.ecosystem == "pip":
                # 専用環境のツールは、行をツールごとに分けて、その環境の実態と比べる
                req.key = f"venv:{tool.id}:{req.key}"
                req.python = env.python
                if req.key.split(":", 2)[2] in venv_installed:
                    npm_installed[req.key] = venv_installed[req.key.split(":", 2)[2]]
            elif req.ecosystem == "npm":
                # npm はツールのフォルダごとに導入されるので、行もツールごとに分ける
                req.key = f"npm:{tool.id}:{req.name.lower()}"
                version = read_node_module_version(Path(req.cwd), req.name)
                if version:
                    npm_installed[req.key] = version
        tool_reqs[tool.id] = parsed.requirements
        if parsed.warnings:
            warnings[tool.id] = parsed.warnings

    local_version = scanner.get_local_python_version(target_python)
    installed = scanner.get_installed_packages(target_python)
    marker_env = scanner.get_marker_environment(target_python)

    table = build_library_table(
        tool_reqs,
        {t.id: t.name for t in registry.tools},
        installed,
        marker_env=marker_env,
        npm_installed=npm_installed,
        tool_warnings=warnings,
        tool_errors=errors,
    )
    return ToolsScanResult(registry, table, local_version, target_python, tool_envs)


def resolve_wheels_dir(paths: RuntimePaths) -> Path:
    """マニフェストの wheelhouse 設定を優先し、読めなければ runtime/wheels を使う。"""
    try:
        wheelhouse = Path(load_manifest(paths.manifest_path).wheelhouse_dir_name)
    except ManifestError:
        return paths.wheels_dir
    return wheelhouse if wheelhouse.is_absolute() else paths.root / wheelhouse


def read_node_module_version(cwd: Path, name: str) -> str | None:
    """node_modules/<name>/package.json に書かれた実際の導入済みバージョン。"""
    import json

    pkg = cwd / "node_modules" / Path(*name.split("/")) / "package.json"
    try:
        return json.loads(pkg.read_text(encoding="utf-8")).get("version")
    except (OSError, ValueError):
        return None


def run_tool_install(
    paths: RuntimePaths,
    target_python: str,
    targets: list[InstallTarget],
    allow_online: bool,
    upgrade: bool = False,
    progress_cb=None,
) -> list[SyncResult]:
    """pip の対象は対象Python（専用環境のツールはその環境の python）へ、npm の対象は各ツールのフォルダへ導入する。"""
    results: list[SyncResult] = []
    by_python: dict[str, list[str]] = {}
    for t in targets:
        if t.ecosystem == "pip":
            by_python.setdefault(t.python or target_python, []).append(t.spec)
    for python, specs in by_python.items():
        results += install_specs(
            python, specs, resolve_wheels_dir(paths),
            allow_online=allow_online, upgrade=upgrade, progress_cb=progress_cb,
        )
    by_cwd: dict[str, list[str]] = {}
    for t in targets:
        if t.ecosystem == "npm":
            by_cwd.setdefault(t.cwd, []).append(t.spec)
    for cwd, specs in by_cwd.items():
        results += install_npm(cwd, specs, progress_cb=progress_cb)
    return results


def write_generated_requirements(tool_dir: Path, text: str) -> Path:
    """自動作成した requirements.txt をツールのフォルダに保存する。既存ファイルは上書きしない。"""
    path = Path(tool_dir) / "requirements.txt"
    if path.exists():
        raise FileExistsError(f"既に requirements.txt があるため保存しませんでした: {path}")
    path.write_text(text, encoding="utf-8")
    return path


def setup_tool_env(paths: RuntimePaths, tool_id: str, base_python: str, venv_dir: Path, entry: str = "",
                   make_launcher: bool = True, rebuild: bool = False, progress_cb=None) -> tuple[bool, list[str]]:
    """ツール専用の仮想環境を作り、登録内容を「専用環境」に切り替える。(成功, メッセージ一覧) を返す。"""
    registry = tools_registry.load_registry(paths)
    tool = registry.find(tool_id)
    if tool is None:
        return False, [f"未登録のツールです: {tool_id}"]
    folder = tools_registry.tool_folder(paths, tool)
    messages = []
    status_, _ = venv_manager.probe(venv_dir)
    if rebuild and status_ != "none":
        venv_manager.remove_venv(venv_dir)
        messages.append(f"既存の環境を削除しました: {venv_dir}")
        status_ = "none"
    if status_ == "broken":
        return False, [f"既存の環境が壊れています（フォルダを移動した等）。「作り直す」を選んでください: {venv_dir}"]
    if status_ == "none":
        ok, msg = venv_manager.create_venv(base_python, venv_dir, progress_cb=progress_cb)
        messages.append(msg)
        if not ok:
            return False, messages
    else:
        messages.append(f"既存の環境を使います: {venv_dir}")
    default_dir = venv_manager.default_venv_dir(folder)
    tools_registry.update_tool(
        paths, tool_id, env_mode="venv", entry=entry,
        venv_dir="" if Path(venv_dir).resolve() == default_dir.resolve() else str(venv_dir),
    )
    if make_launcher and entry:
        try:
            path = venv_manager.write_launcher(folder, venv_dir, entry)
            messages.append(f"起動用ファイルを作成しました: {path}")
        except (FileExistsError, OSError) as e:
            messages.append(f"起動用ファイルは作成しませんでした: {e}")
    return True, messages
