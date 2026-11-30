"""ツール登録簿（runtime/config/tools.json）の読み書き。

「どのツールがどの依存ファイル（requirements.txt / pyproject.toml / package.json 等）を必要とするか」を管理する。
フィールド名は互換性のため "requirements" のままだが、中身は依存ファイルのパス全般。
requirements.txt の場所は次のどちらでもよい:
  - 共有ランタイム内に保存したもの（相対パス。例: config/tools/<id>/requirements.txt）
    → 全端末で同じ内容を参照できる。登録時に「共有ランタイムへ保存」を選ぶとここへコピーされる
  - 各ツールのリポジトリ等にある既存ファイル（絶対パス）

tools.json の例:
    {
      "schema_version": 1,
      "allow_online": true,
      "tools": [
        {"id": "report-tool", "name": "帳票出力ツール",
         "requirements": "config/tools/report-tool/requirements.txt",
         "description": "月次帳票の自動作成"}
      ]
    }
"""
from __future__ import annotations

import json
import re
import shutil
from dataclasses import asdict, dataclass
from pathlib import Path

from .config import RuntimePaths

SCHEMA_VERSION = 1
_ID_SAFE_RE = re.compile(r"[^0-9A-Za-z_.-]+")


class ToolsRegistryError(Exception):
    pass


@dataclass
class ToolEntry:
    id: str
    name: str
    requirements: str   # 依存ファイルの場所。共有ランタイムルートからの相対パス、または絶対パス
    description: str = ""
    language: str = "python"   # "python" / "node"
    tool_dir: str = ""         # ツール本体のフォルダ（フォルダ一括登録・ソース解析で使う）
    env_mode: str = "shared"   # "shared": 共用の対象Pythonに導入 / "venv": ツール専用の仮想環境に導入（Pythonのみ）
    venv_dir: str = ""         # 専用環境の場所。空なら <tool_dir>/.venv
    entry: str = ""            # 起動するファイル（tool_dir からの相対パス）


@dataclass
class ToolsRegistry:
    tools: list[ToolEntry]
    allow_online: bool = True   # PyPI（インターネット）からの取得を既定で許可するか
    scan_root: str = ""         # 最後に「フォルダから一括登録」で選んだフォルダ

    def find(self, tool_id: str) -> ToolEntry | None:
        return next((t for t in self.tools if t.id == tool_id), None)


def tools_json_path(paths: RuntimePaths) -> Path:
    return paths.root / "config" / "tools.json"


def resolve_requirements_path(paths: RuntimePaths, tool: ToolEntry) -> Path:
    p = Path(tool.requirements)
    return p if p.is_absolute() else paths.root / p


def load_registry(paths: RuntimePaths) -> ToolsRegistry:
    path = tools_json_path(paths)
    if not path.exists():
        return ToolsRegistry(tools=[])
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        tools = [
            ToolEntry(
                id=str(t["id"]),
                name=str(t.get("name") or t["id"]),
                requirements=str(t["requirements"]),
                description=str(t.get("description", "")),
                language=str(t.get("language", "python")),
                tool_dir=str(t.get("tool_dir", "")),
                env_mode=str(t.get("env_mode", "shared")),
                venv_dir=str(t.get("venv_dir", "")),
                entry=str(t.get("entry", "")),
            )
            for t in raw.get("tools", [])
        ]
    except (OSError, json.JSONDecodeError, KeyError, TypeError) as e:
        raise ToolsRegistryError(f"ツール登録簿を読み込めません: {path}（{e}）") from e
    return ToolsRegistry(tools=tools, allow_online=bool(raw.get("allow_online", True)),
                         scan_root=str(raw.get("scan_root", "")))


def save_registry(paths: RuntimePaths, registry: ToolsRegistry) -> Path:
    path = tools_json_path(paths)
    data = {
        "schema_version": SCHEMA_VERSION,
        "allow_online": registry.allow_online,
        "scan_root": registry.scan_root,
        "tools": [asdict(t) for t in registry.tools],
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError as e:
        raise ToolsRegistryError(f"ツール登録簿を保存できません（共有サーバが読取専用の可能性があります）: {e}") from e
    return path


def make_tool_id(name: str, existing: set[str]) -> str:
    base = _ID_SAFE_RE.sub("-", name).strip("-.").lower() or "tool"
    candidate, n = base, 2
    while candidate in existing:
        candidate, n = f"{base}-{n}", n + 1
    return candidate


def register_tool(paths: RuntimePaths, name: str, source_requirements: Path,
                  description: str = "", copy_to_runtime: bool = True,
                  language: str = "python", tool_dir: str = "") -> ToolEntry:
    """ツールを登録する。copy_to_runtime=True なら共有ランタイム内へ依存ファイルをコピーして保存する。
    （npm は導入先が package.json のフォルダになるため、常に元の場所を参照する）"""
    name = name.strip()
    if not name:
        raise ToolsRegistryError("ツール名を入力してください。")
    source_requirements = Path(source_requirements)
    if not source_requirements.is_file():
        raise ToolsRegistryError(f"requirements.txt が見つかりません: {source_requirements}")

    registry = load_registry(paths)
    if any(t.name == name for t in registry.tools):
        raise ToolsRegistryError(f"同名のツールが既に登録されています: {name}")
    tool_id = make_tool_id(name, {t.id for t in registry.tools})

    if copy_to_runtime and language != "node":
        rel = Path("config") / "tools" / tool_id / source_requirements.name
        dest = paths.root / rel
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source_requirements, dest)
        except OSError as e:
            raise ToolsRegistryError(f"requirements.txt を共有ランタイムへ保存できません: {e}") from e
        req_value = rel.as_posix()
    else:
        req_value = str(source_requirements.resolve())

    entry = ToolEntry(id=tool_id, name=name, requirements=req_value, description=description.strip(),
                      language=language, tool_dir=tool_dir or str(source_requirements.parent.resolve()))
    registry.tools.append(entry)
    save_registry(paths, registry)
    return entry


def unregister_tool(paths: RuntimePaths, tool_id: str) -> None:
    """登録簿から外すだけ（requirements.txt 自体は削除しない）。"""
    registry = load_registry(paths)
    registry.tools = [t for t in registry.tools if t.id != tool_id]
    save_registry(paths, registry)


def is_registered(registry: ToolsRegistry, paths: RuntimePaths, tool_dir: Path) -> ToolEntry | None:
    """そのフォルダのツールが登録済みか（ツールのフォルダ、または依存ファイルの置き場所で判定）。"""
    tool_dir = tool_dir.resolve()
    for t in registry.tools:
        if t.tool_dir and Path(t.tool_dir).resolve() == tool_dir:
            return t
        if resolve_requirements_path(paths, t).resolve().parent == tool_dir:
            return t
    return None


def save_scan_root(paths: RuntimePaths, scan_root: str) -> None:
    registry = load_registry(paths)
    registry.scan_root = scan_root
    save_registry(paths, registry)


def update_tool(paths: RuntimePaths, tool_id: str, **fields) -> ToolEntry:
    """登録内容の一部（env_mode / venv_dir / entry 等）を書き換える。"""
    registry = load_registry(paths)
    tool = registry.find(tool_id)
    if tool is None:
        raise ToolsRegistryError(f"未登録のツールです: {tool_id}")
    for key, value in fields.items():
        if not hasattr(tool, key):
            raise ToolsRegistryError(f"不明な項目です: {key}")
        setattr(tool, key, value)
    save_registry(paths, registry)
    return tool


def tool_folder(paths: RuntimePaths, tool: ToolEntry) -> Path:
    return Path(tool.tool_dir) if tool.tool_dir else resolve_requirements_path(paths, tool).parent


def tool_venv_dir(paths: RuntimePaths, tool: ToolEntry) -> Path:
    from .venv_manager import default_venv_dir

    return Path(tool.venv_dir) if tool.venv_dir else default_venv_dir(tool_folder(paths, tool))
