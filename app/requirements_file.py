"""ツールごとの依存ライブラリ一覧（requirements.txt / pyproject.toml / Pipfile / setup.cfg / package.json）を読み込むモジュール。

読み込みの入口は parse_dependency_file()。ファイル名で形式を判定する。
以下は requirements.txt 形式についての説明。

pip の requirements 形式のうち、「ライブラリ名 + バージョン指定」の行を対象にする。

対応:
  - `name==1.2.3` / `name>=1.0,<2` / `name~=1.4` / `name` （制約なし）
  - extras（`name[extra]`）、環境マーカー（`name; sys_platform == "win32"`）
  - コメント（行頭 `#` / 行末 ` #`）、行末 `\\` による行継続
  - `-r other.txt` / `--requirement other.txt` による別ファイルの取り込み（相対パスは読み込み元基準）

対応しない行（警告として返し、一覧には含めない）:
  - `-e` / URL・ローカルパス指定 / `--index-url` 等のpipオプション / `-c`（constraints）
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name

_INLINE_COMMENT_RE = re.compile(r"(^|\s)#.*$")
_INCLUDE_RE = re.compile(r"^(?:-r|--requirement)(?:\s+|=)(?P<path>.+)$")


class RequirementsFileError(Exception):
    pass


@dataclass
class ToolRequirement:
    name: str             # requirements.txt に書かれた表記（表示用）
    key: str              # 正規化名（PEP 503。pip list側との突き合わせに使う）
    specifier: str        # 例: "==1.26.4" / ">=1.24,<2" / ""（制約なし）
    extras: list[str] = field(default_factory=list)
    marker: str = ""      # 環境マーカー（例: 'sys_platform == "win32"'）
    source: str = ""      # 定義元ファイル名:行番号（ツールチップ表示用）
    ecosystem: str = "pip"   # "pip" または "npm"
    raw_spec: str = ""       # npm の元のバージョン指定（例: "^1.2.3"）。specifier はPEP 440に変換した近似値
    cwd: str = ""            # npm の導入先（package.json のあるフォルダ）
    python: str = ""         # 専用環境のツールの場合、導入先の python（空なら共用の対象Python）

    def install_spec(self, specifier: str | None = None) -> str:
        """インストールコマンドに渡す文字列（マーカーは付けない。対象外の行は呼び出し側で除外済みの前提）。"""
        if self.ecosystem == "npm":
            return f"{self.name}@{self.raw_spec or 'latest'}"
        extras = f"[{','.join(self.extras)}]" if self.extras else ""
        spec = self.specifier if specifier is None else specifier
        return f"{self.name}{extras}{spec}"


@dataclass
class ParsedRequirements:
    requirements: list[ToolRequirement]
    warnings: list[str]


def _logical_lines(text: str):
    """行継続（末尾 \\）を連結し、(開始行番号, 行) を返す。"""
    buf = ""
    start = 0
    for lineno, raw in enumerate(text.splitlines(), start=1):
        if not buf:
            start = lineno
        line = raw.rstrip()
        if line.endswith("\\"):
            buf += line[:-1] + " "
            continue
        yield start, buf + line
        buf = ""
    if buf:
        yield start, buf


def parse_requirements_text(text: str, source_name: str = "requirements.txt",
                            base_dir: Path | None = None, _seen: set[Path] | None = None) -> ParsedRequirements:
    reqs: list[ToolRequirement] = []
    warnings: list[str] = []
    seen = _seen if _seen is not None else set()

    for lineno, line in _logical_lines(text):
        line = _INLINE_COMMENT_RE.sub("", line).strip()
        if not line:
            continue
        where = f"{source_name}:{lineno}"

        include = _INCLUDE_RE.match(line)
        if include:
            if base_dir is None:
                warnings.append(f"{where}: -r の取り込み元ディレクトリが不明なためスキップしました: {line}")
                continue
            child = (base_dir / include.group("path").strip()).resolve()
            sub = parse_requirements_file(child, _seen=seen)
            reqs.extend(sub.requirements)
            warnings.extend(sub.warnings)
            continue

        if line.startswith("-"):
            warnings.append(f"{where}: pipオプション行は対象外です: {line}")
            continue

        try:
            req = Requirement(line)
        except InvalidRequirement as e:
            warnings.append(f"{where}: 解釈できない行をスキップしました（{e}）: {line}")
            continue
        if req.url:
            warnings.append(f"{where}: URL指定のライブラリは対象外です: {line}")
            continue

        reqs.append(ToolRequirement(
            name=req.name,
            key=canonicalize_name(req.name),
            specifier=str(req.specifier),
            extras=sorted(req.extras),
            marker=str(req.marker) if req.marker else "",
            source=where,
        ))

    return ParsedRequirements(reqs, warnings)


def parse_requirements_file(path: Path, _seen: set[Path] | None = None) -> ParsedRequirements:
    seen = _seen if _seen is not None else set()
    path = Path(path)
    resolved = path.resolve()
    if resolved in seen:
        return ParsedRequirements([], [f"{path.name}: -r の循環参照を検出したためスキップしました"])
    seen.add(resolved)

    if not path.exists():
        raise RequirementsFileError(f"requirements.txt が見つかりません: {path}")
    try:
        # Windowsのメモ帳で保存されたBOM付きUTF-8にも対応する
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as e:
        raise RequirementsFileError(f"requirements.txt を読み込めません: {path}（{e}）") from e

    return parse_requirements_text(text, source_name=path.name, base_dir=path.parent, _seen=seen)


# ---------------------------------------------------------------------------
# requirements.txt 以外の形式
# ---------------------------------------------------------------------------

DEPENDENCY_FILE_NAMES = ("requirements.txt", "pyproject.toml", "Pipfile", "setup.cfg")
NODE_DEPENDENCY_FILE = "package.json"


def _req_from_string(line: str, where: str, warnings: list[str]) -> ToolRequirement | None:
    try:
        req = Requirement(line)
    except InvalidRequirement as e:
        warnings.append(f"{where}: 解釈できない指定をスキップしました（{e}）: {line}")
        return None
    if req.url:
        warnings.append(f"{where}: URL指定のライブラリは対象外です: {line}")
        return None
    return ToolRequirement(
        name=req.name, key=canonicalize_name(req.name), specifier=str(req.specifier),
        extras=sorted(req.extras), marker=str(req.marker) if req.marker else "", source=where,
    )


def _caret_or_tilde(op: str, ver: str) -> str:
    """Poetry/npm の ^ ~ をPEP 440の範囲に変換する（例: ^1.2.3 → >=1.2.3,<2.0.0）。"""
    parts = [int(x) if x.isdigit() else 0 for x in re.split(r"[.]", ver)[:3]]
    while len(parts) < 3:
        parts.append(0)
    major, minor, patch = parts
    given = len(ver.split("."))
    if op == "^":
        if major > 0 or given == 1:
            upper = f"{major + 1}.0.0"
        elif minor > 0 or given == 2:
            upper = f"0.{minor + 1}.0"
        else:
            upper = f"0.0.{patch + 1}"
    else:  # "~"
        upper = f"{major + 1}.0.0" if given == 1 else f"{major}.{minor + 1}.0"
    return f">={ver},<{upper}"


def poetry_constraint_to_pep440(spec: str) -> str:
    spec = spec.strip()
    if spec in ("", "*"):
        return ""
    out = []
    for part in [p.strip() for p in spec.split(",") if p.strip()]:
        m = re.match(r"^([\^~])\s*([0-9][0-9A-Za-z.]*)$", part)
        if m:
            out.append(_caret_or_tilde(m.group(1), m.group(2)))
        elif re.match(r"^[0-9]", part):
            out.append(f"=={part}")
        else:
            out.append(part)
    return ",".join(out)


def parse_pyproject(path: Path) -> ParsedRequirements:
    import tomllib

    try:
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise RequirementsFileError(f"pyproject.toml を読み込めません: {path}（{e}）") from e
    reqs, warnings = [], []
    for i, line in enumerate(data.get("project", {}).get("dependencies", []), start=1):
        r = _req_from_string(line, f"{path.name}:[project].dependencies[{i}]", warnings)
        if r:
            reqs.append(r)
    poetry = data.get("tool", {}).get("poetry", {}).get("dependencies", {})
    for name, spec in poetry.items():
        if name.lower() == "python":
            continue
        where = f"{path.name}:[tool.poetry.dependencies].{name}"
        if isinstance(spec, dict):
            if any(k in spec for k in ("git", "path", "url")):
                warnings.append(f"{where}: git/パス/URL指定のライブラリは対象外です")
                continue
            spec = spec.get("version", "")
        r = _req_from_string(f"{name}{poetry_constraint_to_pep440(str(spec))}", where, warnings)
        if r:
            reqs.append(r)
    if not reqs and not warnings:
        warnings.append(f"{path.name}: 依存ライブラリの記載（[project].dependencies / [tool.poetry.dependencies]）がありません")
    return ParsedRequirements(reqs, warnings)


def parse_pipfile(path: Path) -> ParsedRequirements:
    import tomllib

    try:
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise RequirementsFileError(f"Pipfile を読み込めません: {path}（{e}）") from e
    reqs, warnings = [], []
    for name, spec in data.get("packages", {}).items():
        where = f"{path.name}:[packages].{name}"
        if isinstance(spec, dict):
            if any(k in spec for k in ("git", "path", "file")):
                warnings.append(f"{where}: git/パス指定のライブラリは対象外です")
                continue
            spec = spec.get("version", "*")
        spec = "" if spec in ("*", "") else str(spec)
        r = _req_from_string(f"{name}{spec}", where, warnings)
        if r:
            reqs.append(r)
    return ParsedRequirements(reqs, warnings)


def parse_setup_cfg(path: Path) -> ParsedRequirements:
    import configparser

    parser = configparser.ConfigParser()
    try:
        parser.read(path, encoding="utf-8-sig")
    except (OSError, configparser.Error) as e:
        raise RequirementsFileError(f"setup.cfg を読み込めません: {path}（{e}）") from e
    text = parser.get("options", "install_requires", fallback="")
    parsed = parse_requirements_text(text, source_name=f"{path.name}:[options].install_requires")
    if not parsed.requirements:
        parsed.warnings.append(f"{path.name}: [options] install_requires の記載がありません")
    return parsed


def npm_range_to_pep440(spec: str) -> tuple[str, str | None]:
    """npm のバージョン範囲をPEP 440の範囲へ近似変換する。(変換結果, 警告) を返す。"""
    spec = spec.strip()
    if spec in ("", "*", "latest", "x"):
        return "", None
    if re.match(r"^(git\+|git:|https?:|file:|github:|link:|workspace:|npm:|\.{1,2}/|/|~/)", spec) or re.match(r"^[\w.-]+/[\w.-]+(#.*)?$", spec):
        return "", "git/URL/ローカル指定のためバージョン比較の対象外です"
    warn = None
    if "||" in spec:
        warn = f"「{spec}」の || 指定は先頭の候補だけで判定します"
        spec = spec.split("||")[0].strip()
    m = re.match(r"^([0-9][^\s]*)\s+-\s+([0-9][^\s]*)$", spec)
    if m:
        return f">={m.group(1)},<={m.group(2)}", warn
    out = []
    for tok in spec.split():
        tok = tok.lstrip("v=") if re.match(r"^v?=?[0-9]", tok) else tok
        m = re.match(r"^([\^~])v?([0-9][0-9A-Za-z.\-]*)$", tok)
        if m:
            out.append(_caret_or_tilde(m.group(1), m.group(2).split("-")[0]))
            continue
        m = re.match(r"^(>=|<=|>|<)v?([0-9][0-9A-Za-z.\-]*)$", tok)
        if m:
            out.append(f"{m.group(1)}{m.group(2)}")
            continue
        m = re.match(r"^([0-9]+)(?:\.([0-9]+|x|\*))?(?:\.([0-9]+|x|\*))?$", tok)
        if m:
            nums = [g for g in m.groups() if g is not None]
            if any(g in ("x", "*") for g in nums) or len(nums) < 3:
                fixed = [g for g in nums if g not in ("x", "*")]
                out.append(f"=={'.'.join(fixed)}.*")
            else:
                out.append(f"=={tok}")
            continue
        if re.match(r"^[0-9]", tok):
            out.append(f"=={tok}")
            continue
        return "", f"「{spec}」は解釈できないためバージョン比較の対象外です"
    return ",".join(out), warn


def parse_package_json(path: Path, include_dev: bool = True) -> ParsedRequirements:
    import json

    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        raise RequirementsFileError(f"package.json を読み込めません: {path}（{e}）") from e
    reqs, warnings = [], []
    sections = ["dependencies"] + (["devDependencies"] if include_dev else [])
    for section in sections:
        for name, raw in (data.get(section) or {}).items():
            where = f"{path.name}:{section}.{name}"
            spec, warn = npm_range_to_pep440(str(raw))
            if warn:
                warnings.append(f"{where}: {warn}")
            reqs.append(ToolRequirement(
                name=name, key=f"npm:{name.lower()}", specifier=spec, source=where,
                ecosystem="npm", raw_spec=str(raw), cwd=str(path.parent),
            ))
    return ParsedRequirements(reqs, warnings)


def parse_dependency_file(path: Path) -> ParsedRequirements:
    """ファイル名から形式を判定して読み込む。"""
    path = Path(path)
    if not path.exists():
        raise RequirementsFileError(f"依存ライブラリのファイルが見つかりません: {path}")
    name = path.name.lower()
    if name == "pyproject.toml":
        return parse_pyproject(path)
    if name == "pipfile":
        return parse_pipfile(path)
    if name == "setup.cfg":
        return parse_setup_cfg(path)
    if name == "package.json":
        return parse_package_json(path)
    return parse_requirements_file(path)
