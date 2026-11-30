"""ソース解析ダイアログ。

依存ライブラリの一覧が無い（または内容を確かめたい）Pythonツールについて
  - 左: フローチャート（処理の流れ / モジュール構成）
  - 右: 検出した外部ライブラリの一覧（含める・パッケージ名の修正・バージョン）と requirements.txt のプレビュー
を表示し、確認後にツールのフォルダへ requirements.txt を保存する（既存ファイルは上書きしない）。
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QBrush, QColor, QGuiApplication
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QMessageBox,
    QPlainTextEdit, QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from .. import py_analyzer, service
from . import theme
from .flowchart import FlowChartView

COL_USE, COL_IMPORT, COL_DIST, COL_VERSION, COL_BASIS, COL_FILES = range(6)


class AnalyzeWorker(QThread):
    finished_ok = Signal(object)
    failed = Signal(str)

    def __init__(self, tool_dir: Path, target_python: str, declared: set[str] | None):
        super().__init__()
        self._args = (tool_dir, target_python, declared)

    def run(self):
        try:
            self.finished_ok.emit(py_analyzer.analyze_project(*self._args))
        except Exception as e:  # noqa: BLE001 - UIに伝える
            self.failed.emit(str(e))


class AnalysisDialog(QDialog):
    """saved_path: 保存した requirements.txt（保存しなかった場合は None）。"""

    def __init__(self, tool_dir: Path, target_python: str, tool_name: str = "",
                 declared: set[str] | None = None, parent=None):
        super().__init__(parent)
        self.tool_dir = Path(tool_dir)
        self.target_python = target_python
        self.analysis: py_analyzer.Analysis | None = None
        self.saved_path: Path | None = None
        self._declared = declared
        self._updating = False

        self.setWindowTitle(f"ソース解析 — {tool_name or self.tool_dir.name}")
        self.resize(1320, 820)
        self._build_ui()
        self._start()

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        head = QLabel(f"<b style='font-size:16px'>{self.tool_dir.name}</b>　"
                      f"<span style='color:#64748b'>{self.tool_dir}</span>")
        root.addWidget(head)
        intro = QLabel(
            "ソースコードの import 文を解析して、このツールが使う外部ライブラリを洗い出しました。"
            "左のフローチャートで処理の流れを確認し、右の一覧で内容を確かめてから保存してください。"
            if self._declared is None else
            "既存の依存ファイルに書かれていないライブラリが無いかを、ソースコードの import 文と照らし合わせて確認します。"
        )
        intro.setObjectName("muted")
        intro.setWordWrap(True)
        root.addWidget(intro)

        self.status_label = QLabel("解析中…")
        root.addWidget(self.status_label)

        splitter = QSplitter(Qt.Horizontal)
        root.addWidget(splitter, 1)

        # 左: フローチャート
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        top.addWidget(QLabel("起点:"))
        self.entry_combo = QComboBox()
        self.entry_combo.setMinimumWidth(260)
        self.entry_combo.currentIndexChanged.connect(self._show_flow)
        top.addWidget(self.entry_combo, 1)
        for text, factor in (("－", 1 / 1.25), ("＋", 1.25)):
            b = QPushButton(text)
            b.setFixedWidth(34)
            b.clicked.connect(lambda _=False, f=factor: self._current_chart().zoom(f))
            top.addWidget(b)
        fit = QPushButton("全体表示")
        fit.clicked.connect(lambda: self._current_chart().fit())
        top.addWidget(fit)
        self.copy_mermaid_btn = QPushButton("Mermaid形式でコピー")
        self.copy_mermaid_btn.setToolTip("ドキュメント（Markdown）に貼り付けられる形式で、表示中の図をコピーします")
        self.copy_mermaid_btn.clicked.connect(self._copy_mermaid)
        top.addWidget(self.copy_mermaid_btn)
        ll.addLayout(top)
        self.tabs = QTabWidget()
        self.flow_view = FlowChartView()
        self.module_view = FlowChartView()
        self.tabs.addTab(self.flow_view, "処理の流れ")
        self.tabs.addTab(self.module_view, "モジュール構成")
        self.tabs.currentChanged.connect(lambda i: self.entry_combo.setEnabled(i == 0))
        ll.addWidget(self.tabs, 1)
        hint = QLabel("ドラッグで移動、Ctrl＋ホイールで拡大縮小。点線の先は、その関数の中で呼んでいる処理です。")
        hint.setObjectName("muted")
        hint.setStyleSheet("font-size:12px;")
        ll.addWidget(hint)
        splitter.addWidget(left)

        # 右: ライブラリ一覧とプレビュー
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        title = QLabel("検出した外部ライブラリ")
        title.setObjectName("h2")
        rl.addWidget(title)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["含める", "import名", "パッケージ名（編集可）", "このPCのバージョン", "判定根拠", "使用ファイル"])
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(QHeaderView.ResizeToContents)
        h.setSectionResizeMode(COL_FILES, QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.itemChanged.connect(self._on_item_changed)
        rl.addWidget(self.table, 3)

        opt_row = QHBoxLayout()
        opt_row.addWidget(QLabel("バージョンの書き方:"))
        self.pin_combo = QComboBox()
        self.pin_combo.addItem("== （このPCと同じバージョンに固定。推奨）", "==")
        self.pin_combo.addItem(">= （このPCのバージョン以上）", ">=")
        self.pin_combo.addItem("~= （同じ系列の範囲）", "~=")
        self.pin_combo.addItem("書かない（最新を入れる）", "")
        self.pin_combo.currentIndexChanged.connect(self._refresh_preview)
        opt_row.addWidget(self.pin_combo)
        opt_row.addStretch(1)
        rl.addLayout(opt_row)

        rl.addWidget(QLabel("requirements.txt のプレビュー"))
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        rl.addWidget(self.preview, 2)

        self.warn_label = QLabel("")
        self.warn_label.setWordWrap(True)
        bg, fg = theme.CAUTION_COLORS
        self.warn_label.setStyleSheet(f"background:{bg}; color:{fg}; border-radius:6px; padding:6px 10px;")
        self.warn_label.setVisible(False)
        rl.addWidget(self.warn_label)
        splitter.addWidget(right)
        splitter.setSizes([720, 600])

        btns = QHBoxLayout()
        btns.addStretch(1)
        self.save_btn = QPushButton("requirements.txt を保存")
        self.save_btn.setObjectName("primary")
        self.save_btn.setEnabled(False)
        self.save_btn.clicked.connect(self._save)
        close = QPushButton("閉じる")
        close.clicked.connect(self.reject)
        btns.addWidget(close)
        btns.addWidget(self.save_btn)
        root.addLayout(btns)
        if self._declared is not None or (self.tool_dir / "requirements.txt").exists():
            self.save_btn.setVisible(False)   # 既存の依存ファイルがあるときは確認用（上書きしない）

    def _current_chart(self) -> FlowChartView:
        return self.flow_view if self.tabs.currentIndex() == 0 else self.module_view

    # ------------------------------------------------------------------ 解析
    def _start(self):
        QApplication.setOverrideCursor(Qt.BusyCursor)
        self._worker = AnalyzeWorker(self.tool_dir, self.target_python, self._declared)
        self._worker.finished_ok.connect(self._on_done)
        self._worker.failed.connect(self._on_failed)
        self._worker.start()

    def _on_failed(self, message: str):
        QApplication.restoreOverrideCursor()
        self.status_label.setText(f"解析に失敗しました: {message}")

    def _on_done(self, analysis: py_analyzer.Analysis):
        QApplication.restoreOverrideCursor()
        self.analysis = analysis
        n_lib = len(analysis.libs)
        missing = sum(1 for c in analysis.libs if c.installable and not c.version)
        self.status_label.setText(
            f"ソース {len(analysis.files)} ファイル / 外部ライブラリ {n_lib} 件"
            f"（このPCに未インストール {missing} 件）/ 標準ライブラリ {len(analysis.stdlib_used)} 件は除外"
            + (f" / 解析Python {analysis.python_version}" if analysis.python_version else "")
        )
        self._fill_table()
        entries = sorted(analysis.entry_files, key=lambda f: (Path(f.rel).name not in py_analyzer.ENTRY_FILE_NAMES, f.rel.count("/"), f.rel))
        self.entry_combo.blockSignals(True)
        for f in entries:
            self.entry_combo.addItem(f.rel, f.module)
        self.entry_combo.blockSignals(False)
        self._show_flow()
        self.module_view.show_modules(analysis, self._missing_libs())
        if analysis.warnings:
            self.warn_label.setText("⚠ " + "\n⚠ ".join(analysis.warnings[:8])
                                    + (f"\n…ほか {len(analysis.warnings) - 8} 件" if len(analysis.warnings) > 8 else ""))
            self.warn_label.setVisible(True)
        self.save_btn.setEnabled(n_lib > 0)
        self._refresh_preview()

    def _missing_libs(self) -> set[str]:
        return {c.dist for c in self.analysis.libs if not c.version}

    def _show_flow(self):
        if not self.analysis:
            return
        module = self.entry_combo.currentData()
        entry = next((f for f in self.analysis.files if f.module == module), None)
        flow = py_analyzer.build_flow(self.analysis, entry) if entry else None
        self.flow_view.show_flow(flow, self._missing_libs())
        self.flow_view.fit()

    def _fill_table(self):
        self._updating = True
        libs = self.analysis.libs
        self.table.setRowCount(len(libs))
        for r, c in enumerate(libs):
            use = QTableWidgetItem()
            use.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            # pipで入らないもの・任意（try/except 内）のものは既定で外す
            use.setCheckState(Qt.Checked if (c.installable and not c.optional) else Qt.Unchecked)
            self.table.setItem(r, COL_USE, use)
            values = {
                COL_IMPORT: c.import_name,
                COL_DIST: c.dist,
                COL_VERSION: c.version or "未インストール",
                COL_BASIS: c.basis + (" / 任意（try/except 内）" if c.optional else "")
                + (f" / 候補: {', '.join(c.alternatives)}" if c.alternatives else "")
                + ("" if c.declared is None else (" / 依存ファイルに記載あり" if c.declared else " / ⚠ 依存ファイルに未記載")),
                COL_FILES: ", ".join(c.files),
            }
            for col, v in values.items():
                item = QTableWidgetItem(v)
                if col != COL_DIST:
                    item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                item.setToolTip(v)
                if col == COL_VERSION and not c.version:
                    item.setForeground(QBrush(QColor(theme.ERROR_COLORS[1])))
                if col == COL_BASIS and ("推定" in v or "導入不可" in v or "未記載" in v):
                    item.setForeground(QBrush(QColor(theme.WARN_COLORS[1])))
                self.table.setItem(r, col, item)
        self._updating = False

    def _on_item_changed(self, _item):
        if not self._updating:
            self._refresh_preview()

    def _choices(self) -> list[py_analyzer.RequirementChoice]:
        out = []
        for r, c in enumerate(self.analysis.libs):
            dist = (self.table.item(r, COL_DIST).text() or c.dist).strip()
            checked = self.table.item(r, COL_USE).checkState() == Qt.Checked
            # チェックを外した行は消さずにコメント行として残す（後から有効にしやすいように）
            out.append(py_analyzer.RequirementChoice(
                dist=dist, version=c.version, marker=c.marker, installable=c.installable,
                optional=not checked,
                comment=f"{c.import_name}: {', '.join(c.files[:3])}{' ほか' if len(c.files) > 3 else ''}",
            ))
        return out

    def _refresh_preview(self):
        if not self.analysis:
            return
        text = py_analyzer.build_requirements_text(self._choices(), pin=self.pin_combo.currentData(),
                                                   python_version=self.analysis.python_version)
        self.preview.setPlainText(text)

    # ------------------------------------------------------------------ 保存・コピー
    def _copy_mermaid(self):
        if not self.analysis:
            return
        if self.tabs.currentIndex() == 0:
            module = self.entry_combo.currentData()
            entry = next((f for f in self.analysis.files if f.module == module), None)
            if entry is None:
                return
            text = py_analyzer.flow_to_mermaid(py_analyzer.build_flow(self.analysis, entry))
        else:
            text = py_analyzer.module_graph_to_mermaid(self.analysis)
        QGuiApplication.clipboard().setText("```mermaid\n" + text + "```\n")
        self.copy_mermaid_btn.setText("✔ コピーしました")

    def _save(self):
        text = self.preview.toPlainText()
        if QMessageBox.question(
            self, "保存の確認",
            f"{self.tool_dir / 'requirements.txt'} に保存します。\n"
            "（チェックを外したライブラリと、pipで導入できないライブラリはコメント行として残します）",
        ) != QMessageBox.Yes:
            return
        try:
            self.saved_path = service.write_generated_requirements(self.tool_dir, text)
        except (FileExistsError, OSError) as e:
            QMessageBox.warning(self, "保存できませんでした", str(e))
            return
        self.accept()
