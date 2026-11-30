"""指定フォルダ配下のツールを検出する（フォルダ一括登録用）。

指定フォルダの直下にある各サブフォルダを「1ツール」とみなし、中のファイルから
  - 使われている言語（拡張子の集計）
  - 依存ライブラリのファイル（requirements.txt / pyproject.toml / Pipfile / setup.cfg / package.json）
を調べる。指定フォルダ自体にソースや依存ファイルが直接ある場合は、そのフォルダも1ツールとして扱う。
"""
from __future__ import annotations

import os
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .requirements_file import DEPENDENCY_FILE_NAMES, NODE_DEPENDENCY_FILE

# 走査しないフォルダ（仮想環境・ビルド成果物・バージョン管理など）
SKIP_DIRS = {
    ".git", ".hg", ".svn", "__pycache__", "node_modules", ".venv", "venv", "env", ".env", ".tox",
    ".mypy_cache", ".pytest_cache", ".ruff_cache", "build", "dist", ".idea", ".vscode", "site-packages",
    ".ipynb_checkpoints",
}
MAX_DEPTH = 5          # サブフォルダをどこまで潜るか
MAX_FILES = 5000       # 巨大なフォルダで固まらないための上限

LANGUAGE_BY_EXT = {
    ".py": "Python", ".pyw": "Python", ".ipynb": "Python",
    ".js": "Node.js", ".mjs": "Node.js", ".cjs": "Node.js", ".ts": "Node.js", ".jsx": "Node.js", ".tsx": "Node.js",
    ".r": "R", ".rmd": "R",
    ".ps1": "PowerShell", ".psm1": "PowerShell",
    ".bat": "バッチ", ".cmd": "バッチ",
    ".vba": "VBA", ".bas": "VBA", ".cls": "VBA", ".xlsm": "VBA",
    ".cs": "C#", ".java": "Java", ".go": "Go", ".rs": "Rust", ".c": "C/C++", ".cpp": "C/C++", ".h": "C/C++",
    ".m": "MATLAB", ".sh": "シェル",
}
# 依存ライブラリの導入まで対応する言語
MANAGED_LANGUAGES = {"Python", "Node.js"}


@dataclass
class DiscoveredTool:
    path: Path
    name: str
    languages: Counter = field(default_factory=Counter)   # 言語 → ファイル数
    python_dep_files: list[Path] = field(default_factory=list)
    node_dep_file: Path | None = None
    truncated: bool = False

    @property
    def primary_language(self) -> str:
        if self.node_dep_file and not self.python_dep_files and self.languages.get("Python", 0) == 0:
            return "Node.js"
        if self.python_dep_files or self.languages.get("Python"):
            return "Python"
        if self.node_dep_file:
            return "Node.js"
        return self.languages.most_common(1)[0][0] if self.languages else "不明"

    @property
    def managed(self) -> bool:
        return self.primary_language in MANAGED_LANGUAGES

    @property
    def dependency_file(self) -> Path | None:
        """登録に使う依存ファイル。Pythonは requirements.txt を最優先する。"""
        if self.primary_language == "Node.js":
            return self.node_dep_file
        return self.python_dep_files[0] if self.python_dep_files else None

    def languages_label(self) -> str:
        return " / ".join(f"{lang}({n})" for lang, n in self.languages.most_common())


def _scan_dir(tool: DiscoveredTool) -> None:
    root = tool.path
    count = 0
    for dirpath, dirnames, filenames in os.walk(root):
        rel_depth = len(Path(dirpath).relative_to(root).parts)
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")
                       and not (Path(dirpath, d) / "pyvenv.cfg").exists()]
        if rel_depth >= MAX_DEPTH:
            dirnames[:] = []
        for fn in filenames:
            count += 1
            if count > MAX_FILES:
                tool.truncated = True
                return
            lang = LANGUAGE_BY_EXT.get(Path(fn).suffix.lower())
            if lang:
                tool.languages[lang] += 1
            # 依存ファイルはツールのフォルダ直下（と1階層下）のものだけを見る
            if rel_depth <= 1:
                p = Path(dirpath, fn)
                if fn in DEPENDENCY_FILE_NAMES or (fn.startswith("requirements") and fn.endswith(".txt")):
                    tool.python_dep_files.append(p)
                elif fn == NODE_DEPENDENCY_FILE and tool.node_dep_file is None:
                    tool.node_dep_file = p


def _dep_priority(p: Path) -> tuple:
    order = {"requirements.txt": 0, "pyproject.toml": 1, "Pipfile": 2, "setup.cfg": 3}
    depth = len(p.parts)
    # requirements-dev.txt 等は本番用 requirements.txt より後ろにする
    return (depth, order.get(p.name, 4), p.name)


def inspect_tool(path: Path, name: str | None = None) -> DiscoveredTool:
    tool = DiscoveredTool(path=path, name=name or path.name)
    _scan_dir(tool)
    tool.python_dep_files.sort(key=_dep_priority)
    return tool


def discover_tools(root: Path) -> list[DiscoveredTool]:
    root = Path(root)
    if not root.is_dir():
        raise FileNotFoundError(f"フォルダが見つかりません: {root}")
    tools: list[DiscoveredTool] = []
    for child in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        if not child.is_dir() or child.name in SKIP_DIRS or child.name.startswith("."):
            continue
        if (child / "pyvenv.cfg").exists():   # 仮想環境そのもの
            continue
        tool = inspect_tool(child)
        if tool.languages or tool.python_dep_files or tool.node_dep_file:
            tools.append(tool)

    # 指定フォルダ直下にソースや依存ファイルがある場合は、指定フォルダ自体も1ツールとして加える
    direct = [p for p in root.iterdir() if p.is_file()]
    if any(p.suffix.lower() in LANGUAGE_BY_EXT or p.name in DEPENDENCY_FILE_NAMES
           or p.name == NODE_DEPENDENCY_FILE for p in direct):
        self_tool = DiscoveredTool(path=root, name=root.name)
        for p in direct:
            lang = LANGUAGE_BY_EXT.get(p.suffix.lower())
            if lang:
                self_tool.languages[lang] += 1
            if p.name in DEPENDENCY_FILE_NAMES or (p.name.startswith("requirements") and p.suffix == ".txt"):
                self_tool.python_dep_files.append(p)
            elif p.name == NODE_DEPENDENCY_FILE:
                self_tool.node_dep_file = p
        self_tool.python_dep_files.sort(key=_dep_priority)
        tools.insert(0, self_tool)
    return tools
