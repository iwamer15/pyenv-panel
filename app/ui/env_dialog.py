"""ツール専用の仮想環境の設定ダイアログ。

  - 共用環境（今まで通り、対象Pythonに導入） / このツール専用の仮想環境 を選ぶ
  - 専用環境の作成場所: ツールのフォルダ直下の .venv（既定） / このPCのローカル
    （OneDrive・共有ドライブ・書き込み不可の場所では警告を出し、ローカルを既定にする）
  - 起動するファイル、起動用ファイル（run_venv.bat）の作成、作成後に必要なライブラリを導入するか
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QRadioButton,
    QVBoxLayout, QWidget,
)

from .. import tools_registry, venv_manager
from ..config import RuntimePaths
from . import theme


class EnvSetupDialog(QDialog):
    """accept 後に結果を属性で返す: use_venv, venv_dir, entry, make_launcher, install_after, rebuild。"""

    def __init__(self, paths: RuntimePaths, tool: tools_registry.ToolEntry, base_python: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"環境の設定 — {tool.name}")
        self.resize(640, 0)
        self.tool = tool
        self.folder = tools_registry.tool_folder(paths, tool)
        self.inside_dir = venv_manager.default_venv_dir(self.folder)
        self.local_dir = venv_manager.local_venv_dir(tool.id)
        self.warnings = venv_manager.check_location(self.folder)
        current_dir = tools_registry.tool_venv_dir(paths, tool)

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        # どちらの環境に導入するか
        mode_box = QWidget()
        mode_layout = QVBoxLayout(mode_box)
        mode_layout.setContentsMargins(0, 0, 0, 0)
        self.shared_radio = QRadioButton(f"共用の環境に導入する（今まで通り。対象Python: {theme.elide_middle(base_python, 50)}）")
        self.venv_radio = QRadioButton("このツール専用の仮想環境に導入する（ほかのツールとライブラリが競合しません）")
        self.mode_group = QButtonGroup(self)
        self.mode_group.addButton(self.shared_radio)
        self.mode_group.addButton(self.venv_radio)
        (self.venv_radio if tool.env_mode == "venv" else self.shared_radio).setChecked(True)
        mode_layout.addWidget(self.shared_radio)
        mode_layout.addWidget(self.venv_radio)
        layout.addWidget(mode_box)

        # 専用環境の詳細
        self.detail = QWidget()
        form = QFormLayout(self.detail)
        form.setContentsMargins(24, 0, 0, 0)

        place_box = QWidget()
        place_layout = QVBoxLayout(place_box)
        place_layout.setContentsMargins(0, 0, 0, 0)
        self.inside_radio = QRadioButton(f"ツールのフォルダ直下（推奨）: {theme.elide_middle(str(self.inside_dir), 60)}")
        self.inside_radio.setToolTip(str(self.inside_dir))
        self.local_radio = QRadioButton(f"このPCのローカル: {theme.elide_middle(str(self.local_dir), 60)}")
        self.local_radio.setToolTip(str(self.local_dir))
        self.place_group = QButtonGroup(self)
        self.place_group.addButton(self.inside_radio)
        self.place_group.addButton(self.local_radio)
        place_layout.addWidget(self.inside_radio)
        if self.warnings:
            bg, fg = theme.WARN_COLORS
            warn = QLabel("⚠ " + "\n⚠ ".join(self.warnings) + "\n→ このPCのローカルに作ることをおすすめします")
            warn.setWordWrap(True)
            warn.setStyleSheet(f"background:{bg}; color:{fg}; border-radius:6px; padding:6px 10px;")
            place_layout.addWidget(warn)
        place_layout.addWidget(self.local_radio)
        use_local = (current_dir.resolve() == self.local_dir.resolve()) if tool.venv_dir else bool(self.warnings)
        (self.local_radio if use_local else self.inside_radio).setChecked(True)
        form.addRow("作成場所", place_box)

        self.status_label = QLabel("")
        form.addRow("現在の状態", self.status_label)
        self.rebuild_check = QCheckBox("既存の環境を削除して作り直す")
        form.addRow("", self.rebuild_check)

        self.entry_combo = QComboBox()
        self.entry_combo.setEditable(True)
        candidates = venv_manager.entry_candidates(self.folder)
        if tool.entry and tool.entry not in candidates:
            candidates.insert(0, tool.entry)
        self.entry_combo.addItems(candidates)
        if tool.entry:
            self.entry_combo.setCurrentText(tool.entry)
        form.addRow("起動するファイル", self.entry_combo)

        self.launcher_check = QCheckBox(f"ツールのフォルダに起動用ファイル（{venv_manager.LAUNCHER_NAME}）を作る")
        self.launcher_check.setChecked(True)
        self.launcher_check.setToolTip("ダブルクリックするだけで、専用環境のPythonでツールを起動できます")
        form.addRow("", self.launcher_check)
        self.install_check = QCheckBox("作成後、このツールに必要なライブラリを導入する")
        self.install_check.setChecked(True)
        form.addRow("", self.install_check)
        layout.addWidget(self.detail)

        note = QLabel("専用環境は標準の venv で作成します（追加のソフトやインターネット接続は不要）。"
                      "ベースのPythonは画面上部の「対象Python」です。")
        note.setObjectName("muted")
        note.setWordWrap(True)
        layout.addWidget(note)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("適用")
        buttons.button(QDialogButtonBox.Ok).setObjectName("primary")
        buttons.button(QDialogButtonBox.Cancel).setText("キャンセル")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        for radio in (self.shared_radio, self.venv_radio, self.inside_radio, self.local_radio):
            radio.toggled.connect(self._refresh)
        self._refresh()

    def _refresh(self):
        self.detail.setEnabled(self.venv_radio.isChecked())
        status, version = venv_manager.probe(self.venv_dir)
        text = {"none": "未作成（適用すると作成します）",
                "ok": f"作成済み（Python {version}）。そのまま使います",
                "broken": "壊れています（フォルダを移動した等）。作り直してください"}[status]
        self.status_label.setText(text)
        self.rebuild_check.setEnabled(status != "none")
        if status == "broken":
            self.rebuild_check.setChecked(True)

    # ------------------------------------------------------------------ 結果
    @property
    def use_venv(self) -> bool:
        return self.venv_radio.isChecked()

    @property
    def venv_dir(self) -> Path:
        return self.local_dir if self.local_radio.isChecked() else self.inside_dir

    @property
    def entry(self) -> str:
        return self.entry_combo.currentText().strip()

    @property
    def make_launcher(self) -> bool:
        return self.launcher_check.isChecked()

    @property
    def install_after(self) -> bool:
        return self.install_check.isChecked()

    @property
    def rebuild(self) -> bool:
        return self.rebuild_check.isEnabled() and self.rebuild_check.isChecked()
