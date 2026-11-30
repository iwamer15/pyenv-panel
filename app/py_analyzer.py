"""Pythonツールのソースコード解析。

依存ライブラリの一覧（requirements.txt 等）が無いツールについて、
  1. 全 .py / .ipynb の import 文を構文解析（ast）で集める
  2. 標準ライブラリ・ツール自身のモジュール（自作ファイル）を除外する
  3. import 名を pip のパッケージ名へ変換する（cv2 → opencv-python 等）
     - 対象Pythonにインストール済みなら、そのメタデータ（importlib.metadata）で正確に変換
     - 未インストールなら既知の対応表、それも無ければ import 名そのまま（推定）
  4. 対象Pythonのインストール済みバージョンで requirements.txt の案を作る
あわせて、処理の流れ（エントリポイントから呼ばれる関数の順番）とモジュール構成を
フローチャート用のデータとして組み立てる（描画は ui/flowchart.py）。
"""
from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from packaging.utils import canonicalize_name

from .tool_discovery import SKIP_DIRS

# import 名と pip パッケージ名が異なる代表例（このPCに未インストールの場合の推定に使う）
KNOWN_IMPORT_TO_DIST = {
    "cv2": "opencv-python", "PIL": "Pillow", "sklearn": "scikit-learn", "skimage": "scikit-image",
    "yaml": "PyYAML", "bs4": "beautifulsoup4", "dateutil": "python-dateutil", "dotenv": "python-dotenv",
    "serial": "pyserial", "usb": "pyusb", "Crypto": "pycryptodome", "Cryptodome": "pycryptodomex",
    "docx": "python-docx", "pptx": "python-pptx", "fitz": "PyMuPDF", "attr": "attrs", "jwt": "PyJWT",
    "magic": "python-magic", "OpenGL": "PyOpenGL", "Levenshtein": "python-Levenshtein",
    "win32com": "pywin32", "win32api": "pywin32", "win32con": "pywin32", "win32gui": "pywin32",
    "win32clipboard": "pywin32", "pywintypes": "pywin32", "pythoncom": "pywin32",
    "wx": "wxPython", "gi": "PyGObject", "mpl_toolkits": "matplotlib", "pkg_resources": "setuptools",
    "RPi": "RPi.GPIO", "smbus2": "smbus2", "board": "adafruit-blinka", "busio": "adafruit-blinka",
    "google.protobuf": "protobuf", "tensorflow": "tensorflow", "torch": "torch", "torchvision": "torchvision",
    "ultralytics": "ultralytics", "lxml": "lxml", "openpyxl": "openpyxl", "xlrd": "xlrd", "xlwings": "xlwings",
    "pyodbc": "pyodbc", "psycopg2": "psycopg2-binary", "MySQLdb": "mysqlclient", "zmq": "pyzmq",
    "Bio": "biopython", "ruamel": "ruamel.yaml", "jose": "python-jose", "multipart": "python-multipart",
    "socketio": "python-socketio", "engineio": "python-engineio", "telegram": "python-telegram-bot",
    "slugify": "python-slugify", "pydantic_settings": "pydantic-settings", "sentencepiece": "sentencepiece",
    "keras": "keras", "pygame": "pygame", "PySide6": "PySide6", "PyQt5": "PyQt5", "PyQt6": "PyQt6",
    "Jetson": "Jetson.GPIO", "pytorch_grad_cam": "grad-cam", "Adafruit_PCA9685": "Adafruit-PCA9685",
    "Adafruit_GPIO": "Adafruit-GPIO", "pydrive2": "PyDrive2", "websocket": "websocket-client",
    "flask_cors": "Flask-Cors", "sklearn_crfsuite": "sklearn-crfsuite", "speech_recognition": "SpeechRecognition",
}
# pip では導入できない（ROS2・Colab・OS/機器に付属する）ライブラリ。requirements.txt にはコメントとして残す
NON_PIP_IMPORTS = {
    "rclpy", "rclpy_message_converter", "tf2_ros", "tf2_geometry_msgs", "cv_bridge", "sensor_msgs_py",
    "launch", "launch_ros", "ament_index_python", "message_filters", "rosbag2_py", "libcamera",
    "google.colab", "ydlidar", "f1tenth_gym",
}
NON_PIP_SUFFIXES = ("_msgs", "_srvs", "_interfaces")
# このPCのOSによっては不要になるライブラリ（requirements.txt に環境マーカーを付ける）
DIST_MARKERS = {
    "pywin32": 'sys_platform == "win32"',
    "RPi.GPIO": 'sys_platform == "linux"',
    "adafruit-blinka": 'sys_platform == "linux"',
}
ENTRY_FILE_NAMES = {"main.py", "app.py", "run.py", "__main__.py", "manage.py", "cli.py"}
# フローチャートに出しても情報にならない組み込み関数
NOISY_CALLS = {
    "print", "len", "range", "str", "int", "float", "bool", "list", "dict", "set", "tuple", "isinstance",
    "enumerate", "zip", "min", "max", "sum", "sorted", "open", "super", "getattr", "setattr", "hasattr",
    "type", "repr", "round", "abs", "any", "all", "map", "filter", "format", "iter", "next", "id", "vars",
}
MAX_CHILDREN = 10   # 1つの関数から展開する呼び出し数の上限
MAX_DEPTH = 2       # 関数呼び出しを何段まで展開するか


@dataclass
class ImportUse:
    top: str          # トップレベル名（numpy.linalg → numpy）
    full: str         # 完全な名前
    file: str
    lineno: int
    optional: bool    # try/except ImportError の中（無くても動く）


@dataclass
class FileInfo:
    rel: str                                   # ツールのフォルダからの相対パス
    module: str                                # ドット区切りのモジュール名（src/pkg/a.py → src.pkg.a）
    imports: list[ImportUse] = field(default_factory=list)
    local_imports: set[str] = field(default_factory=set)        # 参照している自作モジュール
    aliases: dict[str, str] = field(default_factory=dict)       # 名前 → import元（外部ライブラリの別名解決用）
    local_names: dict[str, str] = field(default_factory=dict)   # from x import f の f → "x.f"
    functions: dict[str, list[str]] = field(default_factory=dict)   # 関数名 → 中で呼んでいる関数（順番通り）
    entry_calls: list[str] = field(default_factory=list)        # 起動時に実行される呼び出し
    has_main_guard: bool = False
    parse_error: str | None = None

    @property
    def is_entry(self) -> bool:
        return self.has_main_guard or Path(self.rel).name in ENTRY_FILE_NAMES


@dataclass
class LibCandidate:
    import_name: str
    dist: str
    version: str | None             # 対象Pythonのインストール済みバージョン
    basis: str                      # 判定根拠（表示用）
    files: list[str] = field(default_factory=list)
    optional: bool = True           # すべての使用箇所が try/except ImportError 内なら True
    marker: str = ""
    alternatives: list[str] = field(default_factory=list)
    installable: bool = True        # pip で導入できるか（ROS2 等は False）
    declared: bool | None = None    # 既存の依存ファイルに記載があるか（依存ファイルが無い場合は None）


@dataclass
class FlowStep:
    label: str
    kind: str                       # "start" / "local" / "lib" / "other"
    lib: str = ""                   # 使っている外部ライブラリ（kind == "lib"）
    file: str = ""
    children: list["FlowStep"] = field(default_factory=list)


@dataclass
class Analysis:
    root: Path
    files: list[FileInfo]
    libs: list[LibCandidate]
    stdlib_used: list[str]
    warnings: list[str]
    python_version: str = ""

    @property
    def entry_files(self) -> list[FileInfo]:
        entries = [f for f in self.files if f.is_entry and not f.parse_error]
        if entries:
            return entries
        # エントリが判別できない場合は、他から import されていないファイルを起点にする
        imported = {m for f in self.files for m in f.local_imports}
        return [f for f in self.files if f.module not in imported and not f.parse_error][:3]

    def file_by_module(self, module: str) -> FileInfo | None:
        return next((f for f in self.files if f.module == module or f.module.endswith("." + module)), None)


# ---------------------------------------------------------------------------
# 対象Pythonの情報（標準ライブラリ一覧・import名→パッケージ名・バージョン）
# ---------------------------------------------------------------------------

_ENV_SCRIPT = r"""
import json, sys, platform
try:
    import importlib.metadata as m
    pd = dict(m.packages_distributions()) if hasattr(m, "packages_distributions") else {}
    vers = {}
    for d in m.distributions():
        name = d.metadata["Name"]
        if name:
            vers[name] = d.version
except Exception:
    pd, vers = {}, {}
std = sorted(getattr(sys, "stdlib_module_names", ())) + list(sys.builtin_module_names)
print(json.dumps({"pd": pd, "versions": vers, "stdlib": std, "python": platform.python_version()}))
"""


@dataclass
class TargetEnv:
    packages_distributions: dict[str, list[str]]
    versions: dict[str, str]          # 正規化名 → バージョン
    display_names: dict[str, str]     # 正規化名 → 表記
    stdlib: set[str]
    python_version: str


def load_target_env(target_python: str | None, timeout: int = 60) -> TargetEnv:
    data = {}
    if target_python:
        try:
            proc = subprocess.run([target_python, "-c", _ENV_SCRIPT], capture_output=True, text=True, timeout=timeout)
            if proc.returncode == 0:
                data = json.loads(proc.stdout)
        except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
            data = {}
    stdlib = set(data.get("stdlib") or (set(getattr(sys, "stdlib_module_names", ())) | set(sys.builtin_module_names)))
    stdlib |= {"__future__", "__main__"}
    versions_raw = data.get("versions", {})
    return TargetEnv(
        packages_distributions=data.get("pd", {}),
        versions={canonicalize_name(k): v for k, v in versions_raw.items()},
        display_names={canonicalize_name(k): k for k in versions_raw},
        stdlib=stdlib,
        python_version=data.get("python", ""),
    )


# ---------------------------------------------------------------------------
# ソースの読み込みと構文解析
# ---------------------------------------------------------------------------

def iter_source_files(root: Path):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")
                             and not (Path(dirpath, d) / "pyvenv.cfg").exists())
        for fn in sorted(filenames):
            if fn.endswith((".py", ".pyw", ".ipynb")):
                yield Path(dirpath, fn)


def _read_source(path: Path) -> str:
    if path.suffix == ".ipynb":
        nb = json.loads(path.read_text(encoding="utf-8"))
        cells = []
        for cell in nb.get("cells", []):
            if cell.get("cell_type") != "code":
                continue
            src = cell.get("source", "")
            src = "".join(src) if isinstance(src, list) else src
            # %matplotlib や !pip install のようなノートブック専用の行は除く
            lines = [ln for ln in src.splitlines() if not ln.lstrip().startswith(("%", "!", "?"))]
            cells.append("\n".join(lines))
        return "\n\n".join(cells)
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp932"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _module_name(rel: Path) -> str:
    parts = list(rel.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _call_name(node: ast.Call) -> str:
    try:
        name = ast.unparse(node.func)
    except Exception:  # noqa: BLE001
        return ""
    return name if len(name) <= 60 else name[:57] + "..."


def _is_main_guard(node: ast.If) -> bool:
    t = node.test
    return (isinstance(t, ast.Compare) and isinstance(t.left, ast.Name) and t.left.id == "__name__"
            and any(isinstance(c, ast.Constant) and c.value == "__main__" for c in t.comparators))


def _calls_in(nodes) -> list[str]:
    """文の並び順に、呼び出している関数名を集める（入れ子の関数定義の中は見ない）。"""
    out: list[str] = []

    class V(ast.NodeVisitor):
        def visit_FunctionDef(self, n):  # 入れ子の関数は別扱い
            pass

        visit_AsyncFunctionDef = visit_FunctionDef

        def visit_ClassDef(self, n):
            pass

        def visit_Call(self, n):
            self.generic_visit(n)   # 引数の中の呼び出しを先に（実行順に近づける）
            name = _call_name(n)
            if name and name.split(".")[0] not in NOISY_CALLS and name not in NOISY_CALLS:
                out.append(name)

    v = V()
    for n in nodes:
        v.visit(n)
    # 連続する同じ呼び出しはまとめる
    dedup: list[str] = []
    for c in out:
        if not dedup or dedup[-1] != c:
            dedup.append(c)
    return dedup


def _analyze_file(path: Path, root: Path) -> FileInfo:
    rel = path.relative_to(root)
    info = FileInfo(rel=rel.as_posix(), module=_module_name(rel))
    try:
        tree = ast.parse(_read_source(path), filename=str(path))
    except (SyntaxError, ValueError, OSError, json.JSONDecodeError) as e:
        info.parse_error = f"{rel.as_posix()}: 構文解析できませんでした（{e.__class__.__name__}: {e}）"
        return info

    optional_depth = 0

    class ImportVisitor(ast.NodeVisitor):
        def visit_Try(self, node):
            nonlocal optional_depth
            catches = any(
                h.type is None or any(n in ast.unparse(h.type) for n in ("ImportError", "ModuleNotFoundError", "Exception"))
                for h in node.handlers
            )
            if catches:
                optional_depth += 1
                for n in node.body:
                    self.visit(n)
                optional_depth -= 1
                for n in node.handlers + node.orelse + node.finalbody:
                    self.visit(n)
            else:
                self.generic_visit(node)

        visit_TryStar = visit_Try

        def visit_Import(self, node):
            for a in node.names:
                info.imports.append(ImportUse(a.name.split(".")[0], a.name, info.rel, node.lineno, optional_depth > 0))
                info.aliases[a.asname or a.name.split(".")[0]] = a.name

        def visit_ImportFrom(self, node):
            if node.level:   # 相対 import（from . import x）は自作モジュール
                base = ".".join(info.module.split(".")[: -node.level] + ([node.module] if node.module else []))
                info.local_imports.add(base or (node.module or ""))
                for a in node.names:
                    info.local_names[a.asname or a.name] = f"{base}.{a.name}" if base else a.name
                return
            mod = node.module or ""
            info.imports.append(ImportUse(mod.split(".")[0], mod, info.rel, node.lineno, optional_depth > 0))
            for a in node.names:
                info.aliases[a.asname or a.name] = f"{mod}.{a.name}"
                info.local_names[a.asname or a.name] = f"{mod}.{a.name}"

    ImportVisitor().visit(tree)

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            info.functions[node.name] = _calls_in(node.body)
        elif isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    info.functions[f"{node.name}.{item.name}"] = _calls_in(item.body)
        elif isinstance(node, ast.If) and _is_main_guard(node):
            info.has_main_guard = True
            info.entry_calls = _calls_in(node.body)
    if not info.has_main_guard:
        # スクリプト形式（関数に包まずトップレベルに処理を書いている）の場合
        top = [n for n in tree.body if isinstance(n, (ast.Expr, ast.Assign, ast.AugAssign, ast.For, ast.While, ast.With, ast.If))]
        info.entry_calls = _calls_in(top)
    return info


# ---------------------------------------------------------------------------
# 解析本体
# ---------------------------------------------------------------------------

def analyze_project(root: Path, target_python: str | None, declared_keys: set[str] | None = None,
                    env: TargetEnv | None = None) -> Analysis:
    """declared_keys: 既存の依存ファイルに記載済みのパッケージ（正規化名）。比較表示に使う。"""
    root = Path(root)
    env = env or load_target_env(target_python)
    files = [_analyze_file(p, root) for p in iter_source_files(root)]
    warnings = [f.parse_error for f in files if f.parse_error]
    if not files:
        warnings.append("Pythonのソースファイル（.py / .ipynb）が見つかりませんでした")
    if target_python and not env.python_version:
        warnings.append(f"対象Python（{target_python}）を実行できなかったため、パッケージ名とバージョンはこのPCの情報なしで推定しています")

    # ツール自身のモジュール名（ファイル名・フォルダ名のどの階層でも import されうる）
    local_names: set[str] = set()
    for f in files:
        parts = Path(f.rel).with_suffix("").parts
        local_names.update(parts)
        local_names.update(".".join(parts[i:]) for i in range(len(parts)))

    libs: dict[str, LibCandidate] = {}
    stdlib_used: set[str] = set()
    for f in files:
        for imp in f.imports:
            top = imp.top
            if not top:
                continue
            if top in env.stdlib:
                stdlib_used.add(top)
                continue
            if top in local_names or imp.full in local_names:
                f.local_imports.add(imp.full if imp.full in local_names else top)
                continue
            non_pip = _is_non_pip(imp)
            if non_pip:
                two = ".".join(imp.full.split(".")[:2])
                dist = two if two in NON_PIP_IMPORTS else imp.top
                basis, alts = "pipでは導入不可（ROS2・Colab・機器付属など）", []
            else:
                dist, basis, alts = _resolve_dist(imp, env)
            key = canonicalize_name(dist)
            cand = libs.get(key)
            if cand is None:
                version = env.versions.get(key)
                cand = libs[key] = LibCandidate(
                    import_name=top, dist=env.display_names.get(key, dist), version=version, basis=basis,
                    marker=DIST_MARKERS.get(dist, ""), alternatives=alts, installable=not non_pip,
                    declared=(key in declared_keys) if declared_keys is not None else None,
                )
            if imp.file not in cand.files:
                cand.files.append(imp.file)
            cand.optional = cand.optional and imp.optional

    # from pkg import mod の mod が自作モジュールなら、そのファイルへの参照としても記録する
    modules = {f.module for f in files}
    for f in files:
        for target in f.local_names.values():
            if target in modules or any(m.endswith("." + target) for m in modules):
                f.local_imports.add(target)

    return Analysis(
        root=root, files=files, libs=sorted(libs.values(), key=lambda c: c.dist.lower()),
        stdlib_used=sorted(stdlib_used), warnings=warnings, python_version=env.python_version,
    )


def _is_non_pip(imp: ImportUse) -> bool:
    two = ".".join(imp.full.split(".")[:2])
    return (imp.top in NON_PIP_IMPORTS or two in NON_PIP_IMPORTS or imp.top.endswith(NON_PIP_SUFFIXES)
            or imp.top.startswith("isaac_ros"))


def _resolve_dist(imp: ImportUse, env: TargetEnv) -> tuple[str, str, list[str]]:
    """import名 → (パッケージ名, 判定根拠, 他の候補)。"""
    # google.protobuf のように2階層目まで見ないと決まらないもの
    two = ".".join(imp.full.split(".")[:2])
    if two in KNOWN_IMPORT_TO_DIST and two != imp.top:
        return KNOWN_IMPORT_TO_DIST[two], "既知の対応表", []
    dists = env.packages_distributions.get(imp.top) or []
    dists = list(dict.fromkeys(dists))
    if len(dists) == 1:
        return dists[0], "このPCのインストール情報", []
    if len(dists) > 1:
        preferred = KNOWN_IMPORT_TO_DIST.get(imp.top)
        chosen = preferred if preferred in dists else dists[0]
        return chosen, "このPCのインストール情報（候補複数）", [d for d in dists if d != chosen]
    if imp.top in KNOWN_IMPORT_TO_DIST:
        return KNOWN_IMPORT_TO_DIST[imp.top], "既知の対応表（このPCに未インストール）", []
    return imp.top, "import名からの推定（このPCに未インストール）", []


# ---------------------------------------------------------------------------
# requirements.txt の作成
# ---------------------------------------------------------------------------

@dataclass
class RequirementChoice:
    """画面で調整した1行分。"""
    dist: str
    version: str | None
    enabled: bool = True
    marker: str = ""
    comment: str = ""
    optional: bool = False
    installable: bool = True


def build_requirements_text(choices: list[RequirementChoice], pin: str = "==", python_version: str = "") -> str:
    lines = [
        f"# このツールが使う外部ライブラリ（ソースコードの import 文から作成: {date.today().isoformat()}）",
    ]
    if python_version:
        lines.append(f"# バージョンは作成時のPython {python_version} 環境にインストールされていたものです")
    lines.append("")
    for c in sorted(choices, key=lambda c: c.dist.lower()):
        if not c.enabled:
            continue
        if not c.installable:
            lines.append(f"# {c.dist}  # pipでは導入できません（ROS2・Colab・機器付属など。別途セットアップ）{' / ' + c.comment if c.comment else ''}")
            continue
        spec = f"{pin}{c.version}" if (c.version and pin) else ""
        line = f"{c.dist}{spec}" + (f"; {c.marker}" if c.marker else "")
        notes = []
        if not c.version:
            notes.append("バージョン未確認（このPCに未インストール）")
        if c.comment:
            notes.append(c.comment)
        if c.optional:
            # 無くても動く（try/except ImportError 内）ものはコメントとして残す
            lines.append(f"# {line}  # 任意: {' / '.join(notes) if notes else 'try/except ImportError 内で使用'}")
            continue
        lines.append(line + (f"  # {' / '.join(notes)}" if notes else ""))
    return "\n".join(lines) + "\n"


def default_choices(analysis: Analysis) -> list[RequirementChoice]:
    return [
        RequirementChoice(
            dist=c.dist, version=c.version, marker=c.marker, optional=c.optional, installable=c.installable,
            comment=f"{c.import_name}: {', '.join(c.files[:3])}{' ほか' if len(c.files) > 3 else ''}",
        )
        for c in analysis.libs
    ]


# ---------------------------------------------------------------------------
# フローチャート用データ
# ---------------------------------------------------------------------------

def _lib_of_call(name: str, info: FileInfo, analysis: Analysis) -> str:
    """呼び出し名から、外部ライブラリの呼び出しならそのパッケージ名を返す。"""
    head = name.split(".")[0].split("(")[0]
    origin = info.aliases.get(head)
    if not origin:
        return ""
    top = origin.split(".")[0]
    for c in analysis.libs:
        if c.import_name == top:
            return c.dist
    return ""


def _resolve_local(name: str, info: FileInfo, analysis: Analysis) -> tuple[FileInfo, str] | None:
    """呼び出し名が自作の関数なら (定義しているファイル, 関数名) を返す。"""
    if name in info.functions:
        return info, name
    head, _, rest = name.partition(".")
    # from mod import func → func()
    target = info.local_names.get(head)
    if target:
        mod, _, func = target.rpartition(".")
        f = analysis.file_by_module(mod)
        fn = f"{func}.{rest}" if rest else func
        if f and fn in f.functions:
            return f, fn
        # from pkg import mod → mod.func()
        f = analysis.file_by_module(target)
        if f and rest in f.functions:
            return f, rest
    # import mod → mod.func()
    origin = info.aliases.get(head)
    if origin and rest:
        f = analysis.file_by_module(origin)
        if f and rest in f.functions:
            return f, rest
    # クラスのメソッド呼び出し self.xxx()
    if head == "self" and rest:
        for fn in info.functions:
            if fn.endswith("." + rest):
                return info, fn
    return None


def build_flow(analysis: Analysis, entry: FileInfo) -> FlowStep:
    start = FlowStep(label=f"{entry.rel} を実行", kind="start", file=entry.rel)

    def expand(names: list[str], info: FileInfo, depth: int, seen: set[tuple[str, str]]) -> list[FlowStep]:
        steps = []
        for name in names[:MAX_CHILDREN]:
            local = _resolve_local(name, info, analysis)
            if local:
                f, fn = local
                step = FlowStep(label=f"{fn}()", kind="local", file=f.rel)
                key = (f.rel, fn)
                if depth < MAX_DEPTH and key not in seen:
                    step.children = expand(f.functions.get(fn, []), f, depth + 1, seen | {key})
                steps.append(step)
                continue
            lib = _lib_of_call(name, info, analysis)
            if lib:
                steps.append(FlowStep(label=f"{name}()", kind="lib", lib=lib, file=info.rel))
            elif depth == 0:
                steps.append(FlowStep(label=f"{name}()", kind="other", file=info.rel))
        if len(names) > MAX_CHILDREN:
            steps.append(FlowStep(label=f"…ほか {len(names) - MAX_CHILDREN} 件の呼び出し", kind="other"))
        return steps

    start.children = expand(entry.entry_calls, entry, 0, set())
    return start


def flow_to_mermaid(flow: FlowStep) -> str:
    lines = ["flowchart TD"]
    counter = [0]

    def nid() -> str:
        counter[0] += 1
        return f"n{counter[0]}"

    def esc(s: str) -> str:
        return s.replace('"', "'")

    def walk(step: FlowStep, parent: str | None, prev_sibling: str | None) -> str:
        me = nid()
        text = esc(step.label) + (f"<br/>[{esc(step.lib)}]" if step.lib else "")
        shape = f'(["{text}"])' if step.kind == "start" else f'["{text}"]'
        lines.append(f"    {me}{shape}")
        if prev_sibling:
            lines.append(f"    {prev_sibling} --> {me}")
        elif parent:
            lines.append(f"    {parent} -.-> {me}")
        prev = None
        for child in step.children:
            prev = walk(child, me, prev)
        return me

    walk(flow, None, None)
    return "\n".join(lines) + "\n"


def module_graph_to_mermaid(analysis: Analysis) -> str:
    lines = ["flowchart LR"]
    ids: dict[str, str] = {}

    def node(key: str, label: str, shape: str = "[]") -> str:
        if key not in ids:
            ids[key] = f"m{len(ids) + 1}"
            left, right = shape[0], shape[1]
            lines.append(f'    {ids[key]}{left}"{label}"{right}')
        return ids[key]

    for f in analysis.files:
        node(f.module, f.rel)
    for f in analysis.files:
        for mod in sorted(f.local_imports):
            target = analysis.file_by_module(mod)
            if target:
                lines.append(f"    {ids[f.module]} --> {node(target.module, target.rel)}")
        for lib in sorted({c.dist for c in analysis.libs if f.rel in c.files}):
            lines.append(f"    {ids[f.module]} -.-> {node('lib:' + lib, lib, '()')}")
    return "\n".join(lines) + "\n"
