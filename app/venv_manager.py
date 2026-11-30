"""ツールごとの専用仮想環境（venv）の作成・状態確認・起動。

既定ではツールのフォルダ直下に `.venv` を作る。次の場所では問題が出やすいため、
check_location() で警告し、このPCのローカル（%LOCALAPPDATA%\\PyEnvPanel\\envs\\<ツールID>）に作る選択肢を出す。
  - OneDrive の同期対象（大量のファイルが同期され重くなる・同期の競合で壊れる）
  - 共有ドライブ・UNCパス（遅い。別のPCから使うとPythonの場所が違うため壊れる）
  - 書き込み権限が無い場所（Program Files 等）

作成には標準ライブラリの venv を使う（uv 等の追加ツールやインターネット接続が不要で、社用PCでも動く）。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

VENV_DIR_NAME = ".venv"
LAUNCHER_MARK = "PyEnvPanel"          # 起動用ファイルに書く目印（自分が作ったファイルだけ上書きする）
LAUNCHER_NAME = "run_venv.bat" if sys.platform == "win32" else "run_venv.sh"


@dataclass
class EnvInfo:
    """ツール1件分の環境の状態（画面表示用）。"""
    mode: str                       # "shared"（共用の対象Python） / "venv"（専用環境）
    venv_dir: Path | None = None
    status: str = "none"            # "none" 未作成 / "ok" / "broken" 壊れている（移動した等）
    python: str = ""                # 比較・導入に使う python 実行ファイル
    python_version: str = ""
    location_warnings: list[str] = field(default_factory=list)

    @property
    def ready(self) -> bool:
        return self.mode == "shared" or self.status == "ok"


def venv_python(venv_dir: Path) -> Path:
    return venv_dir / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")


def local_env_root() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    return Path(base) / "PyEnvPanel" / "envs"


def default_venv_dir(tool_dir: Path) -> Path:
    return Path(tool_dir) / VENV_DIR_NAME


def local_venv_dir(tool_id: str) -> Path:
    return local_env_root() / tool_id


# ---------------------------------------------------------------------------
# 作成場所のチェック
# ---------------------------------------------------------------------------

def _is_onedrive(path: Path) -> bool:
    resolved = str(path.resolve())
    for var in ("OneDrive", "OneDriveCommercial", "OneDriveConsumer"):
        root = os.environ.get(var)
        if root and resolved.lower().startswith(str(Path(root).resolve()).lower()):
            return True
    return any(part.lower().startswith("onedrive") for part in Path(resolved).parts)


def _is_network(path: Path) -> bool:
    text = str(path)
    if text.startswith("\\\\") or text.startswith("//"):
        return True
    if sys.platform == "win32":
        try:
            import ctypes

            drive = os.path.splitdrive(str(path.resolve()))[0] + "\\"
            return ctypes.windll.kernel32.GetDriveTypeW(drive) == 4   # DRIVE_REMOTE
        except (OSError, AttributeError):
            return False
    return False


def _is_writable(folder: Path) -> bool:
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=folder, prefix=".pyenvpanel_", delete=True):
            pass
        return True
    except OSError:
        return False


def check_location(tool_dir: Path) -> list[str]:
    """ツールのフォルダ直下に .venv を作るのに問題がある場合、その理由を返す（問題なければ空）。"""
    tool_dir = Path(tool_dir)
    warnings = []
    if _is_onedrive(tool_dir):
        warnings.append("OneDrive の同期対象のフォルダです（大量のファイルが同期され、重くなったり壊れたりします）")
    if _is_network(tool_dir):
        warnings.append("共有ドライブ・ネットワーク上のフォルダです（動作が遅く、別のPCから使うと壊れます）")
    if tool_dir.exists() and not _is_writable(tool_dir):
        warnings.append("書き込み権限が無いフォルダです")
    return warnings


# ---------------------------------------------------------------------------
# 状態確認・作成・削除
# ---------------------------------------------------------------------------

def probe(venv_dir: Path, timeout: int = 20) -> tuple[str, str]:
    """(状態, Pythonバージョン)。状態は "none" / "ok" / "broken"。"""
    if not (venv_dir / "pyvenv.cfg").exists():
        return "none", ""
    py = venv_python(venv_dir)
    if not py.exists():
        return "broken", ""
    try:
        proc = subprocess.run([str(py), "-c", "import platform; print(platform.python_version())"],
                              capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return "broken", ""
    if proc.returncode != 0:
        return "broken", ""
    return "ok", proc.stdout.strip()


def create_venv(base_python: str, venv_dir: Path, progress_cb: Callable[[str], None] | None = None,
                timeout: int = 600) -> tuple[bool, str]:
    venv_dir = Path(venv_dir)
    if progress_cb:
        progress_cb(f"専用環境を作成中: {venv_dir}")
    try:
        venv_dir.parent.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run([base_python, "-m", "venv", str(venv_dir)],
                              capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as e:
        return False, f"作成に失敗しました: {e}"
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()
        return False, f"作成に失敗しました: {tail[-1] if tail else '不明なエラー'}"
    # git 管理のツールでも .venv がコミット対象に出ないようにする（ツール側の .gitignore は触らない）
    try:
        (venv_dir / ".gitignore").write_text("*\n", encoding="utf-8")
    except OSError:
        pass
    status, version = probe(venv_dir)
    if status != "ok":
        return False, "作成した環境のPythonを起動できませんでした"
    return True, f"Python {version} の専用環境を作成しました"


def remove_venv(venv_dir: Path) -> None:
    """venv だけを削除する（pyvenv.cfg が無いフォルダは消さない安全策）。"""
    venv_dir = Path(venv_dir)
    if not (venv_dir / "pyvenv.cfg").exists():
        raise ValueError(f"仮想環境ではないため削除しません: {venv_dir}")
    shutil.rmtree(venv_dir)


# ---------------------------------------------------------------------------
# 起動
# ---------------------------------------------------------------------------

def entry_candidates(tool_dir: Path, limit: int = 30) -> list[str]:
    """起動するファイルの候補（ツールのフォルダ直下と1階層下の .py）。よくある名前・main判定ありを先頭に。"""
    from .py_analyzer import ENTRY_FILE_NAMES

    tool_dir = Path(tool_dir)
    found: list[tuple[int, str]] = []
    for pattern in ("*.py", "*/*.py"):
        for p in tool_dir.glob(pattern):
            if any(part.startswith(".") or part in ("venv", "__pycache__", "tests") for part in p.relative_to(tool_dir).parts[:-1]):
                continue
            rel = p.relative_to(tool_dir).as_posix()
            try:
                has_main = "__main__" in p.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                has_main = False
            score = (0 if p.name in ENTRY_FILE_NAMES else 2) + (0 if has_main else 1) + rel.count("/")
            found.append((score, rel))
    return [rel for _, rel in sorted(found)][:limit]


def launcher_path(tool_dir: Path) -> Path:
    return Path(tool_dir) / LAUNCHER_NAME


def write_launcher(tool_dir: Path, venv_dir: Path, entry: str) -> Path:
    """ツールのフォルダに起動用ファイルを作る。自分（PyEnvPanel）が作ったもの以外は上書きしない。"""
    tool_dir, venv_dir = Path(tool_dir), Path(venv_dir)
    path = launcher_path(tool_dir)
    if path.exists() and LAUNCHER_MARK not in path.read_text(encoding="utf-8", errors="ignore"):
        raise FileExistsError(f"同名のファイルがあるため作成しませんでした: {path}")
    inside = venv_dir.resolve().is_relative_to(tool_dir.resolve())
    if sys.platform == "win32":
        py = (f'"%~dp0{venv_dir.resolve().relative_to(tool_dir.resolve())}\\Scripts\\python.exe"' if inside
              else f'"{venv_python(venv_dir)}"')
        entry_win = entry.replace("/", "\\")
        text = (
            "@echo off\r\n"
            # UTF-8 の日本語は chcp で切り替えた後にしか書かない（既定のコードページでは行の解釈が崩れることがある）
            "chcp 65001 > nul\r\n"
            f"REM {LAUNCHER_MARK}: run this tool in its own virtual environment\r\n"
            'cd /d "%~dp0"\r\n'
            f'{py} "%~dp0{entry_win}" %*\r\n'
            "if errorlevel 1 pause\r\n"
        )
        path.write_bytes(text.encode("utf-8"))
    else:
        py = f'"$(dirname "$0")/{venv_dir.resolve().relative_to(tool_dir.resolve())}/bin/python"' if inside \
            else f'"{venv_python(venv_dir)}"'
        text = (
            "#!/bin/sh\n"
            f"# {LAUNCHER_MARK}: このツール専用の仮想環境で起動します\n"
            'cd "$(dirname "$0")"\n'
            f'exec {py} "{entry}" "$@"\n'
        )
        path.write_text(text, encoding="utf-8")
        path.chmod(0o755)
    return path


def run_tool(tool_dir: Path, python: str, entry: str) -> subprocess.Popen:
    """ツールを起動する（Windowsでは新しいコンソールを開いて出力を見られるようにする）。"""
    kwargs = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NEW_CONSOLE
    else:
        kwargs["start_new_session"] = True
        kwargs["stdout"] = subprocess.DEVNULL
        kwargs["stderr"] = subprocess.DEVNULL
    return subprocess.Popen([python, str(Path(tool_dir) / entry)], cwd=str(tool_dir), **kwargs)
