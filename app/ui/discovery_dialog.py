"""フォルダから一括登録するダイアログ。

指定フォルダ直下のツールを検出して一覧にし、チェックしたものをまとめて登録する。
  - Python: requirements.txt / pyproject.toml / Pipfile / setup.cfg があればそのまま登録できる。
            無ければ「解析して作成…」でソースを解析し、requirements.txt を作ってから登録する
  - Node.js: package.json があれば登録できる（導入は npm install）
  - その他の言語: 一覧に表示するだけ（依存ライブラリの導入には対応しない）
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .. import tools_registry, venv_manager
from ..config import RuntimePaths
from ..tool_discovery import DiscoveredTool, discover_tools, inspect_tool
from ..tools_registry import ToolsRegistryError
from . import theme
from .analysis_dialog import AnalysisDialog

COL_CHECK, COL_NAME, COL_LANG, COL_DEP, COL_STATE, COL_ACTION = range(6)


class DiscoveryDialog(QDialog):
    def __init__(self, paths: RuntimePaths, target_python: str, initial_root: str = "", parent=None):
        super().__init__(parent)
        self.paths = paths
        self.target_python = target_python
        self.tools: list[DiscoveredTool] = []
        self.registered_ids: list[str] = []
        self.env_jobs: list = []   # 専用環境の作成依頼 [(tool_id, venv_dir, entry, make_launcher, rebuild)]
        self._dep_combos: dict[int, QComboBox] = {}

        self.setWindowTitle("フォルダから一括登録")
        self.resize(1100, 640)
        self._build_ui()
        if initial_root and Path(initial_root).is_dir():
            self.root_edit.setText(initial_root)
            self.scan()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(10)
        intro = QLabel(
            "ツールを置いているフォルダを選ぶと、その中の各フォルダを1つのツールとして検出します。"
            "Python は requirements.txt / pyproject.toml など、Node.js は package.json を依存ライブラリの一覧として使います。"
        )
        intro.setWordWrap(True)
        intro.setObjectName("muted")
        root.addWidget(intro)

        row = QHBoxLayout()
        self.root_edit = QLineEdit()
        self.root_edit.setPlaceholderText("ツールを置いているフォルダ（例: C:\\Tools）")
        self.root_edit.returnPressed.connect(self.scan)
        browse = QPushButton("参照…")
        browse.clicked.connect(self._browse)
        scan = QPushButton("検出")
        scan.setObjectName("primary")
        scan.clicked.connect(self.scan)
        row.addWidget(self.root_edit, 1)
        row.addWidget(browse)
        row.addWidget(scan)
        root.addLayout(row)

        self.summary = QLabel("")
        root.addWidget(self.summary)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["登録", "ツール", "言語（ファイル数）", "依存ライブラリの一覧", "状態", "操作"])
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(QHeaderView.ResizeToContents)
        h.setSectionResizeMode(COL_STATE, QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(36)
        self.table.setShowGrid(False)
        self.table.itemChanged.connect(lambda *_: self._update_register_button())
        root.addWidget(self.table, 1)

        self.venv_check = QCheckBox(
            "Pythonのツールは、ツールごとの専用の仮想環境（ツールのフォルダ直下の .venv）に導入する（推奨）")
        self.venv_check.setChecked(True)
        self.venv_check.setToolTip(
            "ツール同士でライブラリのバージョンが競合しなくなります。\n"
            "OneDrive・共有ドライブ・書き込みできない場所のツールは、このPCのローカルに作ります。\n"
            "起動用ファイル（run_venv.bat）もツールのフォルダに作ります。")
        self.venv_check.toggled.connect(lambda *_: self._fill() if self.tools else None)
        root.addWidget(self.venv_check)

        opts = QHBoxLayout()
        self.copy_check = QCheckBox("Pythonの依存ファイルを共有フォルダにコピーして保存（OFF: 各ツールのフォルダのファイルを直接参照）")
        self.install_check = QCheckBox("登録後、足りないライブラリをまとめて導入する")
        self.install_check.setChecked(True)
        opts.addWidget(self.copy_check)
        opts.addStretch(1)
        opts.addWidget(self.install_check)
        root.addLayout(opts)

        btns = QHBoxLayout()
        btns.addStretch(1)
        close = QPushButton("閉じる")
        close.clicked.connect(self.reject)
        self.register_btn = QPushButton("選択したツールを登録")
        self.register_btn.setObjectName("primary")
        self.register_btn.setEnabled(False)
        self.register_btn.clicked.connect(self.register_selected)
        btns.addWidget(close)
        btns.addWidget(self.register_btn)
        root.addLayout(btns)

    def _browse(self):
        path = QFileDialog.getExistingDirectory(self, "ツールを置いているフォルダを選択", self.root_edit.text())
        if path:
            self.root_edit.setText(path)
            self.scan()

    # ------------------------------------------------------------------ 検出
    def scan(self):
        folder = Path(self.root_edit.text().strip())
        if not folder.is_dir():
            QMessageBox.warning(self, "フォルダがありません", f"見つかりません: {folder}")
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.tools = discover_tools(folder)
        finally:
            QApplication.restoreOverrideCursor()
        try:
            tools_registry.save_scan_root(self.paths, str(folder))
        except ToolsRegistryError:
            pass   # 共有フォルダが読取専用でも検出自体は続ける
        self._fill()

    def _fill(self):
        registry = tools_registry.load_registry(self.paths)
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.tools))
        self._dep_combos.clear()
        counts = {"ready": 0, "need": 0, "done": 0, "other": 0}
        for r, t in enumerate(self.tools):
            registered = tools_registry.is_registered(registry, self.paths, t.path)
            state, kind = self._state_of(t, registered)
            counts[kind] += 1

            check = QTableWidgetItem()
            if kind == "ready":
                check.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
                check.setCheckState(Qt.Checked)
            else:
                check.setFlags(Qt.ItemIsEnabled)
            self.table.setItem(r, COL_CHECK, check)

            name = QTableWidgetItem(t.name)
            name.setToolTip(str(t.path))
            name.setFlags(name.flags() | Qt.ItemIsEditable)   # 登録名は変更できる
            self.table.setItem(r, COL_NAME, name)
            lang = QTableWidgetItem(t.languages_label() or "-")
            lang.setFlags(lang.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(r, COL_LANG, lang)

            self._set_dep_cell(r, t)
            colors = {"ready": theme.OK_COLORS, "need": theme.WARN_COLORS, "done": theme.INFO_COLORS,
                      "other": theme.MUTED_COLORS}[kind]
            st = QTableWidgetItem(state)
            st.setFlags(st.flags() & ~Qt.ItemIsEditable)
            st.setBackground(QBrush(QColor(colors[0])))
            st.setForeground(QBrush(QColor(colors[1])))
            self.table.setItem(r, COL_STATE, st)
            self._set_action_cell(r, t, kind)
        self.table.blockSignals(False)
        self.summary.setText(
            f"検出 {len(self.tools)} 件：登録できる {counts['ready']} ／ 依存リストの作成が必要 {counts['need']} ／ "
            f"登録済み {counts['done']} ／ 対象外 {counts['other']}"
        )
        self._update_register_button()

    def _state_of(self, t: DiscoveredTool, registered) -> tuple[str, str]:
        if registered:
            return f"登録済み（{registered.name}）", "done"
        lang = t.primary_language
        if lang == "Python":
            if t.dependency_file:
                return "登録できます" + self._env_note(t), "ready"
            return "依存ライブラリの一覧がありません →「解析して作成…」で作れます", "need"
        if lang == "Node.js":
            if t.node_dep_file:
                return "登録できます（npm install で導入）", "ready"
            return "package.json がないため登録できません", "other"
        return f"対象外（{lang} は依存ライブラリの導入に未対応。一覧表示のみ）", "other"

    def _env_plan(self, t: DiscoveredTool) -> tuple[Path, str]:
        """(専用環境を作る場所, 説明)。"""
        inside = venv_manager.default_venv_dir(t.path)
        if (inside / "pyvenv.cfg").exists():
            return inside, "既存の .venv を使用"
        warnings = venv_manager.check_location(t.path)
        if warnings:
            return venv_manager.local_venv_dir(t.path.name), f"{warnings[0].split('（')[0]}のため、専用環境はこのPCのローカルに作成"
        return inside, "専用環境: フォルダ直下に .venv を作成"

    def _env_note(self, t: DiscoveredTool) -> str:
        if not self.venv_check.isChecked():
            return ""
        return f"（{self._env_plan(t)[1]}）"

    def _set_dep_cell(self, r: int, t: DiscoveredTool):
        if t.primary_language == "Python" and len(t.python_dep_files) > 1:
            combo = QComboBox()
            for p in t.python_dep_files:
                combo.addItem(str(p.relative_to(t.path)), str(p))
            self.table.setCellWidget(r, COL_DEP, combo)
            self._dep_combos[r] = combo
            self.table.setItem(r, COL_DEP, QTableWidgetItem(""))
            return
        dep = t.dependency_file
        text = str(dep.relative_to(t.path)) if dep else "—"
        item = QTableWidgetItem(text)
        item.setFlags(item.flags() & ~Qt.ItemIsEditable)
        self.table.setItem(r, COL_DEP, item)
        self.table.removeCellWidget(r, COL_DEP)

    def _set_action_cell(self, r: int, t: DiscoveredTool, kind: str):
        holder = QWidget()
        lay = QHBoxLayout(holder)
        lay.setContentsMargins(6, 2, 6, 2)
        if t.primary_language == "Python":
            if kind == "need":
                btn = QPushButton("解析して作成…")
                btn.setObjectName("rowaction")
                btn.setToolTip("ソースの import 文を解析し、フローチャートで確認してから requirements.txt を作ります")
                btn.clicked.connect(lambda _=False, row=r: self.analyze(row, create=True))
            else:
                btn = QPushButton("解析を見る")
                btn.setObjectName("link")
                btn.setToolTip("処理の流れ（フローチャート）と、依存ファイルに書かれていない import が無いかを確認します")
                btn.clicked.connect(lambda _=False, row=r: self.analyze(row, create=False))
            lay.addWidget(btn)
        lay.addStretch(1)
        self.table.setCellWidget(r, COL_ACTION, holder)

    # ------------------------------------------------------------------ 解析
    def analyze(self, row: int, create: bool):
        t = self.tools[row]
        declared = None
        if not create and t.dependency_file:
            from packaging.utils import canonicalize_name

            from ..requirements_file import RequirementsFileError, parse_dependency_file

            try:
                declared = {canonicalize_name(r.name) for r in parse_dependency_file(self._dep_file_of(row)).requirements}
            except RequirementsFileError:
                declared = set()
        dlg = AnalysisDialog(t.path, self.target_python, tool_name=t.name, declared=declared, parent=self)
        dlg.exec()
        if dlg.saved_path:
            # 作成した requirements.txt を反映して、その行を「登録できます」にする
            self.tools[row] = inspect_tool(t.path, name=self.table.item(row, COL_NAME).text() or t.name)
            self._fill()

    # ------------------------------------------------------------------ 登録
    def _dep_file_of(self, row: int) -> Path | None:
        combo = self._dep_combos.get(row)
        if combo is not None:
            return Path(combo.currentData())
        return self.tools[row].dependency_file

    def _checked_rows(self) -> list[int]:
        return [r for r in range(self.table.rowCount())
                if self.table.item(r, COL_CHECK) and self.table.item(r, COL_CHECK).checkState() == Qt.Checked]

    def _update_register_button(self):
        n = len(self._checked_rows())
        self.register_btn.setEnabled(n > 0)
        self.register_btn.setText(f"選択したツールを登録（{n}件）")

    def register_selected(self):
        errors = []
        for r in self._checked_rows():
            t = self.tools[r]
            name = (self.table.item(r, COL_NAME).text() or t.name).strip()
            language = "node" if t.primary_language == "Node.js" else "python"
            try:
                entry = tools_registry.register_tool(
                    self.paths, name, self._dep_file_of(r),
                    copy_to_runtime=self.copy_check.isChecked() and language == "python",
                    language=language, tool_dir=str(t.path),
                )
                self.registered_ids.append(entry.id)
                if language == "python" and self.venv_check.isChecked():
                    venv_dir, _ = self._env_plan(t)
                    if venv_dir.parent == venv_manager.local_env_root():
                        venv_dir = venv_manager.local_venv_dir(entry.id)   # ID確定後の名前にそろえる
                    entry_file = next(iter(venv_manager.entry_candidates(t.path)), "")
                    self.env_jobs.append((entry.id, str(venv_dir), entry_file, True, False))
            except ToolsRegistryError as e:
                errors.append(f"{name}: {e}")
        if errors:
            QMessageBox.warning(self, "一部登録できませんでした", "\n".join(errors))
        if self.registered_ids:
            self.accept()
        else:
            self._fill()

    @property
    def install_after(self) -> bool:
        return self.install_check.isChecked()
