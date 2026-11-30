"""GUIを起動しないヘッドレス実行（タスクスケジューラでの定期自己診断・自動レポート送信用）。

README「実運用に向けて」の TODO の一つ:
    「タスクスケジューラ連携による定期自己診断・自動レポート送信」

に対応する。Windowsのタスクスケジューラ（またはPyInstallerでビルドしたexe）から

    PyEnvPanel.exe check
    PyEnvPanel.exe check --sync

のように呼び出す想定。`check` は対象Pythonをスキャンし、結果を必ず
runtime/status/<hostname>.json に書き込んで終了する（GUIは一切開かない）。
`--sync` を付けた場合、パッケージの差分（不足・不一致）があれば
`pip install --no-index --find-links` によるオフライン同期まで自動実行する。

Pythonバージョン自体の不一致（要 python.org インストーラでのサイレントインストール）は、
無人実行では自動化しない（利用者の同意なくPython本体を差し替えることは避ける設計）。
その場合は準拠状況を「要対応」としてレポートするだけに留め、終了コード1を返す。

ログについて:
    pyenv_panel.spec は console=False（コンソールを出さないGUIアプリ）でビルドしているため、
    タスクスケジューラから実行した場合 print() の出力先（コンソール）は存在しない。
    そのため実行結果は runtime/logs/check_<hostname>.log にも必ず書き込む
    （config.RuntimePaths.logs_dir）。標準出力が使える場合（開発時の `python -m app.main check` 等）は
    そちらにも出力する。

終了コード:
    0  準拠（compliant）、または --sync で同期し準拠状態になった
    1  未準拠（パッケージ差分が残っている、またはPythonバージョン不一致）
    2  スキャン自体が失敗した（マニフェスト読み込み不可・対象Python実行不可 等）
"""
from __future__ import annotations

import argparse
import logging
import sys
from logging.handlers import RotatingFileHandler

from . import service, status
from .config import RuntimePaths, resolve_runtime_root, resolve_target_python
from .manifest import ManifestError
from .scanner import ScanError
from .tool_compare import LibStatus
from .tools_registry import ToolsRegistryError

logger = logging.getLogger("pyenv_panel.cli")


def _setup_logging(paths: RuntimePaths) -> None:
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    logger.propagate = False
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")

    # console=False ビルドではコンソールが無く sys.stdout が None のことがあるため、
    # 使える場合のみ標準出力ハンドラを追加する（開発時のターミナル実行では見えるようにする）。
    if sys.stdout is not None:
        try:
            stream_handler = logging.StreamHandler(sys.stdout)
            stream_handler.setFormatter(fmt)
            logger.addHandler(stream_handler)
        except (OSError, ValueError):
            pass

    try:
        paths.logs_dir.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            paths.logs_dir / f"check_{status.current_hostname()}.log",
            maxBytes=1_000_000, backupCount=3, encoding="utf-8",
        )
        file_handler.setFormatter(fmt)
        logger.addHandler(file_handler)
    except OSError as e:
        # ログファイルに書き込めなくても自己診断自体は継続する
        # （共有サーバに接続できない/読取専用等のケースを考慮）。
        if sys.stdout is not None:
            print(f"[WARN] ログファイルを書き込めませんでした: {e}", file=sys.stderr)


def run_check(group: str = "default", auto_sync: bool = False) -> int:
    paths = resolve_runtime_root()
    target_python = resolve_target_python()
    _setup_logging(paths)

    logger.info("runtime root  : %s", paths.root)
    logger.info("target python : %s", target_python)

    try:
        manifest, report = service.run_scan(paths, target_python, group=group)
    except (ManifestError, ScanError) as e:
        logger.error("スキャンに失敗しました: %s", e)
        return 2

    if report.compliant:
        status.write_status_report(paths.status_dir, report)
        logger.info("準拠しています（不足0・不一致0）。レポートを %s へ書き込みました。", paths.status_dir)
        return 0

    logger.warning(
        "未準拠です: Python=%s 不足=%d 不一致=%d",
        "OK" if report.python_compliant else "NG",
        report.missing_count, report.mismatch_count,
    )

    if not auto_sync:
        status.write_status_report(paths.status_dir, report)
        logger.info("--sync 未指定のため、自動同期は行わずレポートのみ書き込みました。")
        return 1

    if not report.python_compliant:
        status.write_status_report(paths.status_dir, report)
        logger.warning(
            "Pythonバージョン自体が不一致のため、無人実行では自動インストールしません"
            "（端末モードから手動で「Pythonをインストール」を実行してください）。"
        )
        return 1

    logger.info("パッケージ差分を自動同期します...")
    try:
        results, refreshed = service.run_sync_and_report(
            paths, target_python, manifest, report, progress_cb=logger.info,
        )
    except Exception as e:  # noqa: BLE001 - CLIとして状況をそのまま伝える
        logger.error("同期に失敗しました: %s", e)
        status.write_status_report(paths.status_dir, report)
        return 2

    for r in results:
        mark = "OK" if r.success else "NG"
        logger.info("  [%s] %s==%s: %s", mark, r.name, r.version, r.message)

    if refreshed.compliant:
        logger.info("同期完了・準拠状態になりました。")
        return 0

    logger.warning("同期後も未準拠です: 不足=%d 不一致=%d", refreshed.missing_count, refreshed.mismatch_count)
    return 1


def run_tools(tool_id: str | None = None, install: bool = False, online: bool | None = None) -> int:
    """登録ツールの requirements.txt と対象Pythonを比較して表示する（--install で要対応分を導入）。

    終了コード: 0 全て要件を満たす / 1 要対応あり / 2 スキャン失敗・ツール未登録
    """
    paths = resolve_runtime_root()
    target_python = resolve_target_python()
    try:
        result = service.run_tools_scan(paths, target_python)
    except (ScanError, ToolsRegistryError) as e:
        print(f"[ERROR] スキャンに失敗しました: {e}", file=sys.stderr)
        return 2
    table = result.table
    if tool_id is not None and tool_id not in table.tool_names:
        print(f"[ERROR] 未登録のツールです: {tool_id}（登録済み: {', '.join(table.tool_names) or 'なし'}）", file=sys.stderr)
        return 2

    label = table.tool_names[tool_id] if tool_id else "全ツール合算"
    print(f"対象Python: {target_python}（{result.local_python_version}） / 表示: {label}")
    for tid, err in table.tool_errors.items():
        print(f"[ERROR] {table.tool_names[tid]}: {err}")
    for tid, warns in table.tool_warnings.items():
        for w in warns:
            print(f"[WARN] {table.tool_names[tid]}: {w}")

    print(f"{'ライブラリ':<24}{'要件':<18}{'インストール済':<16}{'判定':<10}使用ツール")
    for row in table.rows:
        ev = row.evaluate(tool_id)
        if tool_id is not None and not ev.needed and ev.status != LibStatus.NOT_APPLICABLE:
            continue
        users = ", ".join([table.tool_names[t] for t in row.reqs] + [f"{table.tool_names[t]}(対象外)" for t in row.excluded])
        conflict = f"  ⚠競合: {' / '.join(row.conflicts)}" if row.conflicts else ""
        print(f"{row.name:<24}{ev.specifier or '(指定なし)':<18}{row.installed_version or '-':<16}{ev.status.value:<10}{users}{conflict}")

    actions = table.action_specs(tool_id)
    if not actions:
        print("すべて要件を満たしています。")
        return 0
    print(f"要対応: {len(actions)} 件（{', '.join(ev.target.label() for _, ev in actions)}）")
    if not install:
        return 1

    allow_online = result.registry.allow_online if online is None else online
    results = service.run_tool_install(
        paths, target_python, [ev.target for _, ev in actions],
        allow_online=allow_online, progress_cb=print,
    )
    for r in results:
        print(f"  [{'OK' if r.success else 'NG'}] {r.name}: {r.message}")
    return 0 if all(r.success for r in results) else 1


def run_discover(folder: str) -> int:
    """指定フォルダ配下のツールを一覧表示する（登録はしない）。"""
    from pathlib import Path

    from .tool_discovery import discover_tools

    try:
        tools = discover_tools(Path(folder))
    except FileNotFoundError as e:
        print(f"[ERROR] {e}", file=sys.stderr)
        return 2
    for t in tools:
        dep = t.dependency_file.name if t.dependency_file else ("（なし: analyze で作成できます）" if t.primary_language == "Python" else "-")
        print(f"{t.name:<30} {t.primary_language:<10} 依存ファイル: {dep:<20} {t.languages_label()}")
    return 0


def run_analyze(folder: str, write: bool, mermaid: bool) -> int:
    """Pythonツールの import 文を解析し、requirements.txt の案と処理の流れを表示する。"""
    from pathlib import Path

    from . import py_analyzer

    root = Path(folder)
    if not root.is_dir():
        print(f"[ERROR] フォルダが見つかりません: {root}", file=sys.stderr)
        return 2
    analysis = py_analyzer.analyze_project(root, resolve_target_python())
    for w in analysis.warnings:
        print(f"[WARN] {w}")
    text = py_analyzer.build_requirements_text(py_analyzer.default_choices(analysis), python_version=analysis.python_version)
    print(text)
    if mermaid:
        for entry in analysis.entry_files[:3]:
            print(f"--- 処理の流れ: {entry.rel}")
            print(py_analyzer.flow_to_mermaid(py_analyzer.build_flow(analysis, entry)))
        print("--- モジュール構成")
        print(py_analyzer.module_graph_to_mermaid(analysis))
    if write:
        try:
            path = service.write_generated_requirements(root, text)
        except FileExistsError as e:
            print(f"[ERROR] {e}", file=sys.stderr)
            return 1
        print(f"保存しました: {path}")
    return 0


def run_venv(tool_id: str, local: bool, entry: str, rebuild: bool, install: bool, online: bool | None) -> int:
    """ツール専用の仮想環境を作る（既定はツールのフォルダ直下の .venv）。"""
    from . import tools_registry, venv_manager

    paths = resolve_runtime_root()
    registry = tools_registry.load_registry(paths)
    tool = registry.find(tool_id)
    if tool is None or tool.language != "python":
        print(f"[ERROR] 未登録、または Python 以外のツールです: {tool_id}", file=sys.stderr)
        return 2
    folder = tools_registry.tool_folder(paths, tool)
    venv_dir = venv_manager.local_venv_dir(tool.id) if local else venv_manager.default_venv_dir(folder)
    for w in ([] if local else venv_manager.check_location(folder)):
        print(f"[WARN] {w}（--local でこのPCのローカルに作れます）")
    entry = entry or tool.entry or next(iter(venv_manager.entry_candidates(folder)), "")
    ok, messages = service.setup_tool_env(paths, tool.id, resolve_target_python(), venv_dir, entry=entry,
                                          rebuild=rebuild, progress_cb=print)
    for m in messages:
        print(m)
    if not ok:
        return 1
    return run_tools(tool_id=tool.id, install=install, online=online)


def run_launch(tool_id: str) -> int:
    from . import tools_registry, venv_manager

    paths = resolve_runtime_root()
    tool = tools_registry.load_registry(paths).find(tool_id)
    if tool is None:
        print(f"[ERROR] 未登録のツールです: {tool_id}", file=sys.stderr)
        return 2
    env = service.tool_env_info(paths, tool, resolve_target_python())
    if not env.ready or not tool.entry:
        print("[ERROR] 専用環境が未作成か、起動するファイルが未設定です（venv コマンドで設定してください）", file=sys.stderr)
        return 1
    proc = venv_manager.run_tool(tools_registry.tool_folder(paths, tool), env.python, tool.entry)
    print(f"起動しました（PID {proc.pid}）: {env.python} {tool.entry}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="app.cli",
        description="GUIを開かずにスキャン・自己診断レポート送信（同期）を行う。タスクスケジューラ用。",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    check_p = sub.add_parser("check", help="スキャンして runtime/status/<hostname>.json を更新する")
    check_p.add_argument(
        "--group", default="default",
        help="マニフェストの配布グループ名（既定: default）",
    )
    check_p.add_argument(
        "--sync", action="store_true",
        help="パッケージ差分があれば --no-index --find-links によるオフライン同期まで自動実行する"
        "（Pythonバージョン自体の不一致は対象外）",
    )

    tools_p = sub.add_parser("tools", help="登録ツールの requirements.txt と対象Pythonのライブラリを比較する")
    tools_p.add_argument("--tool", default=None, help="ツールID（省略時は全ツール合算）")
    tools_p.add_argument("--install", action="store_true", help="未インストール・古い・新しいライブラリを要件どおりに導入する")
    online = tools_p.add_mutually_exclusive_group()
    online.add_argument("--online", dest="online", action="store_true", default=None, help="PyPIからの取得を許可する")
    online.add_argument("--offline", dest="online", action="store_false", help="共有ホイールハウスのみから導入する")

    disc_p = sub.add_parser("discover", help="指定フォルダ配下のツール（言語・依存ファイル）を一覧表示する")
    disc_p.add_argument("folder")

    an_p = sub.add_parser("analyze", help="Pythonツールの import 文から requirements.txt の案を作る")
    an_p.add_argument("folder")
    an_p.add_argument("--write", action="store_true", help="ツールのフォルダに requirements.txt として保存する（既存ファイルは上書きしない）")
    an_p.add_argument("--mermaid", action="store_true", help="処理の流れ・モジュール構成をMermaid形式で出力する")

    venv_p = sub.add_parser("venv", help="ツール専用の仮想環境を作る（既定: ツールのフォルダ直下の .venv）")
    venv_p.add_argument("--tool", required=True, help="ツールID")
    venv_p.add_argument("--local", action="store_true", help="ツールのフォルダではなく、このPCのローカルに作る")
    venv_p.add_argument("--entry", default="", help="起動するファイル（ツールのフォルダからの相対パス）")
    venv_p.add_argument("--rebuild", action="store_true", help="既存の環境を削除して作り直す")
    venv_p.add_argument("--install", action="store_true", help="作成後、必要なライブラリを導入する")
    venv_online = venv_p.add_mutually_exclusive_group()
    venv_online.add_argument("--online", dest="online", action="store_true", default=None)
    venv_online.add_argument("--offline", dest="online", action="store_false")

    run_p = sub.add_parser("run", help="ツールを専用環境で起動する")
    run_p.add_argument("--tool", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "check":
        return run_check(group=args.group, auto_sync=args.sync)
    if args.command == "tools":
        return run_tools(tool_id=args.tool, install=args.install, online=args.online)
    if args.command == "discover":
        return run_discover(args.folder)
    if args.command == "analyze":
        return run_analyze(args.folder, write=args.write, mermaid=args.mermaid)
    if args.command == "venv":
        return run_venv(args.tool, args.local, args.entry, args.rebuild, args.install, args.online)
    if args.command == "run":
        return run_launch(args.tool)

    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
