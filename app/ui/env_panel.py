"""ツール詳細の「環境と実行」タブ。

  - 環境: 共用の環境（対象Python） / このツール専用の仮想環境
  - 専用環境の作成場所: ツールのフォルダ直下の .venv（既定） / このPCのローカル
    （OneDrive・共有ドライブ・書き込み不可の場所では警告を出し、ローカルを既定にする）
  - 起動するファイル・起動用ファイル（run_venv.bat）・▶実行
Node.js のツールは、導入先（node_modules）と npm の有無を表示する。
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QFormLayout, QFrame, QHBoxLayout, QLabel, QPushButton, QRadioButton,
    QScrollArea, QVBoxLayout, QWidget,
)

from .. import tools_registry, venv_manager
from ..config import RuntimePaths
from ..syncer import find_npm
from ..venv_manager import EnvInfo
from . import theme


def _card(title: str) -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName("card")
    lay = QVBoxLayout(frame)
    lay.setContentsMargins(16, 12, 16, 14)
    lay.setSpacing(8)
    t = QLabel(title)
    t.setObjectName("h2")
    lay.addWidget(t)
    return frame, lay


class EnvPanel(QScrollArea):
    """apply_requested(dict): 適用ボタン。キー: use_venv, venv_dir, entry, make_launcher, install_after, rebuild
    run_requested(): ▶実行ボタン"""
    apply_requested = Signal(dict)
    run_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.tool = None
        self.folder: Path | None = None
        self.inside_dir: Path | None = None
        self.local_dir: Path | None = None
        body = QWidget()
        self.setWidget(body)
        self.layout_ = QVBoxLayout(body)
        self.layout_.setContentsMargins(0, 4, 8, 4)
        self.layout_.setSpacing(12)
        self._build_python_cards()
        self._build_node_card()
        self.layout_.addStretch(1)

    # ------------------------------------------------------------------ UI
    def _build_python_cards(self):
        # 環境の選択
        self.env_card, lay = _card("ライブラリを導入する環境")
        self.shared_radio = QRadioButton("共用の環境（設定の「対象Python」に導入。ほかのツールと共有）")
        self.venv_radio = QRadioButton("このツール専用の仮想環境（ほかのツールとライブラリが競合しません。推奨）")
        group = QButtonGroup(self)
        group.addButton(self.shared_radio)
        group.addButton(self.venv_radio)
        lay.addWidget(self.shared_radio)
        lay.addWidget(self.venv_radio)

        self.venv_detail = QWidget()
        form = QFormLayout(self.venv_detail)
        form.setContentsMargins(24, 4, 0, 0)
        place = QWidget()
        place_lay = QVBoxLayout(place)
        place_lay.setContentsMargins(0, 0, 0, 0)
        self.inside_radio = QRadioButton("ツールのフォルダ直下（.venv）")
        self.local_radio = QRadioButton("このPCのローカル")
        place_group = QButtonGroup(self)
        place_group.addButton(self.inside_radio)
        place_group.addButton(self.local_radio)
        self.place_warn = QLabel("")
        self.place_warn.setWordWrap(True)
        bg, fg = theme.WARN_COLORS
        self.place_warn.setStyleSheet(f"background:{bg}; color:{fg}; border-radius:6px; padding:6px 10px;")
        place_lay.addWidget(self.inside_radio)
        place_lay.addWidget(self.place_warn)
        place_lay.addWidget(self.local_radio)
        form.addRow("作成場所", place)
        self.status_label = QLabel("")
        self.status_label.setTextFormat(Qt.RichText)
        form.addRow("現在の状態", self.status_label)
        self.rebuild_check = QCheckBox("既存の環境を削除して作り直す")
        form.addRow("", self.rebuild_check)
        self.install_check = QCheckBox("適用後、このツールに必要なライブラリを導入する")
        self.install_check.setChecked(True)
        form.addRow("", self.install_check)
        lay.addWidget(self.venv_detail)
        note = QLabel("専用環境は標準の venv で作成します（追加のソフトやインターネット接続は不要）。"
                      "元になるPythonは「設定」の対象Pythonです。")
        note.setObjectName("muted")
        note.setWordWrap(True)
        lay.addWidget(note)
        self.layout_.addWidget(self.env_card)

        # 起動
        self.run_card, lay = _card("起動")
        form = QFormLayout()
        self.entry_combo = QComboBox()
        self.entry_combo.setEditable(True)
        self.entry_combo.setMinimumWidth(280)
        form.addRow("起動するファイル", self.entry_combo)
        self.launcher_check = QCheckBox(f"ツールのフォルダに起動用ファイル（{venv_manager.LAUNCHER_NAME}）を作る")
        self.launcher_check.setChecked(True)
        self.launcher_check.setToolTip("ダブルクリックするだけで、専用環境のPythonでツールを起動できます（専用環境のときのみ）")
        form.addRow("", self.launcher_check)
        lay.addLayout(form)

        btns = QHBoxLayout()
        self.apply_btn = QPushButton("適用")
        self.apply_btn.setObjectName("primary")
        self.apply_btn.clicked.connect(self._emit_apply)
        self.run_btn = QPushButton("▶ 実行")
        self.run_btn.clicked.connect(self.run_requested.emit)
        self.open_btn = QPushButton("フォルダを開く")
        self.open_btn.clicked.connect(lambda: self.folder and QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.folder))))
        btns.addWidget(self.apply_btn)
        btns.addWidget(self.run_btn)
        btns.addStretch(1)
        btns.addWidget(self.open_btn)
        self.layout_.addWidget(self.run_card)
        self.layout_.addLayout(btns)

        for r in (self.shared_radio, self.venv_radio, self.inside_radio, self.local_radio):
            r.toggled.connect(self._refresh_state)

    def _build_node_card(self):
        self.node_card, lay = _card("ライブラリを導入する環境")
        self.node_label = QLabel("")
        self.node_label.setWordWrap(True)
        self.node_label.setTextFormat(Qt.RichText)
        lay.addWidget(self.node_label)
        self.layout_.addWidget(self.node_card)

    # ------------------------------------------------------------------ 表示
    def set_tool(self, paths: RuntimePaths, tool: tools_registry.ToolEntry, env: EnvInfo | None, busy: bool = False):
        self.tool = tool
        self.folder = tools_registry.tool_folder(paths, tool)
        is_py = tool.language == "python"
        for w in (self.env_card, self.run_card, self.apply_btn, self.run_btn):
            w.setVisible(is_py)
        self.node_card.setVisible(not is_py)
        if not is_py:
            npm = find_npm()
            self.node_label.setText(
                "このツールのライブラリは、ツールのフォルダの <b>node_modules</b> に npm で導入します"
                "（package.json は変更しません）。<br>"
                + (f"npm: {npm}" if npm else "<span style='color:#991b1b'>Node.js（npm）がこのPCに見つかりません。"
                                             "Node.js をインストールしてください。</span>")
            )
            return

        self.inside_dir = venv_manager.default_venv_dir(self.folder)
        self.local_dir = venv_manager.local_venv_dir(tool.id)
        self.inside_radio.setText(f"ツールのフォルダ直下（推奨）: {theme.elide_middle(str(self.inside_dir), 56)}")
        self.inside_radio.setToolTip(str(self.inside_dir))
        self.local_radio.setText(f"このPCのローカル: {theme.elide_middle(str(self.local_dir), 56)}")
        self.local_radio.setToolTip(str(self.local_dir))
        warnings = venv_manager.check_location(self.folder)
        self.place_warn.setText("⚠ " + "\n⚠ ".join(warnings) + "\n→ このPCのローカルに作ることをおすすめします" if warnings else "")
        self.place_warn.setVisible(bool(warnings))

        for r in (self.shared_radio, self.venv_radio, self.inside_radio, self.local_radio):
            r.blockSignals(True)
        (self.venv_radio if tool.env_mode == "venv" else self.shared_radio).setChecked(True)
        current = tools_registry.tool_venv_dir(paths, tool)
        use_local = (current.resolve() == self.local_dir.resolve()) if tool.venv_dir else bool(warnings)
        (self.local_radio if use_local else self.inside_radio).setChecked(True)
        for r in (self.shared_radio, self.venv_radio, self.inside_radio, self.local_radio):
            r.blockSignals(False)

        candidates = venv_manager.entry_candidates(self.folder)
        if tool.entry and tool.entry not in candidates:
            candidates.insert(0, tool.entry)
        self.entry_combo.clear()
        self.entry_combo.addItems(candidates)
        self.entry_combo.setCurrentText(tool.entry or (candidates[0] if candidates else ""))

        ready = env is not None and env.ready
        self.run_btn.setEnabled(ready and bool(tool.entry) and not busy)
        self.run_btn.setToolTip("" if tool.entry else "起動するファイルを選んで「適用」すると実行できます")
        self.apply_btn.setEnabled(not busy)
        self._refresh_state()

    def _refresh_state(self):
        if self.tool is None or self.tool.language != "python":
            return
        use_venv = self.venv_radio.isChecked()
        self.venv_detail.setEnabled(use_venv)
        self.launcher_check.setEnabled(use_venv)
        status, version = venv_manager.probe(self.venv_dir)
        text = {"none": "<span style='color:#9a3412'>未作成</span>（「適用」で作成します）",
                "ok": f"<span style='color:#166534'>作成済み（Python {version}）</span>",
                "broken": "<span style='color:#991b1b'>壊れています（フォルダを移動した等）。作り直してください</span>"}[status]
        self.status_label.setText(text)
        self.rebuild_check.setEnabled(status != "none")
        self.rebuild_check.setChecked(status == "broken")
        self.apply_btn.setText("専用環境を作成して適用" if use_venv and status == "none" else "適用")

    @property
    def venv_dir(self) -> Path:
        return self.local_dir if self.local_radio.isChecked() else self.inside_dir

    def _emit_apply(self):
        self.apply_requested.emit({
            "use_venv": self.venv_radio.isChecked(),
            "venv_dir": self.venv_dir,
            "entry": self.entry_combo.currentText().strip(),
            "make_launcher": self.launcher_check.isChecked(),
            "install_after": self.install_check.isChecked(),
            "rebuild": self.rebuild_check.isEnabled() and self.rebuild_check.isChecked(),
        })
