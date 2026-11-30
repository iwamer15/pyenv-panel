"""設定画面。アプリ全体に効く設定をここに集める。

  - 対象Python: 共用の環境としてライブラリを導入する先／専用環境を作るときの元になるPython
  - 共有フォルダ: ツールの登録内容・組織標準（マニフェスト）・承認済みの .whl を置く場所
  - ライブラリの取得元: PyPI（インターネット）から取得するか（tools.json の allow_online）
  - Node.js（npm）の有無
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QFrame, QGridLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from .. import service, tools_registry
from ..config import _user_config_ini_path, is_env_overridden
from ..scanner import ScanError, get_local_python_version
from ..syncer import find_npm
from ..tools_registry import ToolsRegistryError


class SettingsView(QScrollArea):
    def __init__(self, window, parent=None):
        super().__init__(parent)
        self._window = window
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        body = QWidget()
        self.setWidget(body)
        root = QVBoxLayout(body)
        root.setContentsMargins(24, 16, 24, 16)
        root.setSpacing(14)
        title = QLabel("設定")
        title.setObjectName("h1")
        root.addWidget(title)

        self.python_value, self.python_note = self._row(
            root, "対象Python",
            "共用の環境のツールはこのPythonにライブラリを導入します。専用の仮想環境はこのPythonを元に作成します。",
            [("変更…", window.change_target_python)],
        )
        self.root_value, self.root_note = self._row(
            root, "共有フォルダ",
            "ツールの登録内容（config/tools.json）・組織標準（config/manifest.json）・承認済みの .whl（wheels/）を置く場所です。",
            [("変更…", window.change_runtime_root), ("開く", lambda: self._open(self._window.paths.root))],
        )

        card, lay = self._card("ライブラリの取得元")
        self.online_check = QCheckBox("PyPI（インターネット）からも取得する")
        self.online_check.toggled.connect(self._save_online)
        lay.addWidget(self.online_check)
        self.online_note = QLabel("")
        self.online_note.setObjectName("muted")
        self.online_note.setWordWrap(True)
        lay.addWidget(self.online_note)
        root.addWidget(card)

        card, lay = self._card("Node.js")
        self.npm_label = QLabel("")
        self.npm_label.setWordWrap(True)
        self.npm_label.setTextFormat(Qt.RichText)
        lay.addWidget(self.npm_label)
        root.addWidget(card)

        self.ini_label = QLabel("")
        self.ini_label.setObjectName("muted")
        self.ini_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        root.addWidget(self.ini_label)
        root.addStretch(1)

    # ------------------------------------------------------------------ 部品
    def _card(self, title: str):
        frame = QFrame()
        frame.setObjectName("card")
        lay = QVBoxLayout(frame)
        lay.setContentsMargins(16, 12, 16, 14)
        lay.setSpacing(6)
        t = QLabel(title)
        t.setObjectName("h2")
        lay.addWidget(t)
        return frame, lay

    def _row(self, root, title: str, desc: str, buttons: list):
        card, lay = self._card(title)
        d = QLabel(desc)
        d.setObjectName("muted")
        d.setWordWrap(True)
        lay.addWidget(d)
        grid = QGridLayout()
        value = QLabel("-")
        value.setTextFormat(Qt.RichText)
        value.setTextInteractionFlags(Qt.TextSelectableByMouse)
        value.setWordWrap(True)
        grid.addWidget(value, 0, 0)
        for i, (label, handler) in enumerate(buttons, start=1):
            b = QPushButton(label)
            b.clicked.connect(handler)
            grid.addWidget(b, 0, i)
        grid.setColumnStretch(0, 1)
        lay.addLayout(grid)
        note = QLabel("")
        note.setWordWrap(True)
        note.setStyleSheet("color:#9a3412;")
        lay.addWidget(note)
        root.addWidget(card)
        return value, note

    def _open(self, path):
        if path.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    # ------------------------------------------------------------------ 表示・保存
    def refresh(self):
        w = self._window
        target = w.target_python
        try:
            ver = get_local_python_version(target)
            self.python_value.setText(f"<b>Python {ver}</b><br><span style='color:#64748b'>{target}</span>")
        except ScanError:
            self.python_value.setText(f"<b style='color:#991b1b'>実行できません</b><br>{target}")
        self.python_note.setText("環境変数 PYENV_PANEL_TARGET_PYTHON が設定されているため、次回起動時はそちらが優先されます。"
                                 if is_env_overridden("target") else "")
        sample = " <span style='color:#9a3412'>（同梱のサンプル）</span>" if w.paths.root.name == "sample_runtime" else ""
        self.root_value.setText(f"<b>{w.paths.root}</b>{sample}")
        self.root_note.setText("環境変数 PYENV_PANEL_RUNTIME_ROOT が設定されているため、次回起動時はそちらが優先されます。"
                               if is_env_overridden("runtime") else "")

        try:
            registry = tools_registry.load_registry(w.paths)
            self.online_check.blockSignals(True)
            self.online_check.setChecked(registry.allow_online)
            self.online_check.blockSignals(False)
            self.online_check.setEnabled(True)
        except ToolsRegistryError:
            self.online_check.setEnabled(False)
        wheels = service.resolve_wheels_dir(w.paths)
        self.online_note.setText(
            f"共有フォルダの .whl（{wheels}）を常に優先し、OFFのときはそれだけから導入します（社内で承認済みのものだけを使う運用）。"
            "ONにすると、.whl が無いものは PyPI から取得します。Node.js（npm）は常にインターネットから取得します。"
        )
        npm = find_npm()
        self.npm_label.setText(f"npm: {npm}" if npm else
                               "<span style='color:#991b1b'>Node.js（npm）が見つかりません。</span>"
                               "Node.js のツールのライブラリを導入するには、Node.js をインストールしてください。")
        self.ini_label.setText(f"設定ファイル: {_user_config_ini_path()}")

    def _save_online(self, checked: bool):
        try:
            registry = tools_registry.load_registry(self._window.paths)
            registry.allow_online = checked
            tools_registry.save_registry(self._window.paths, registry)
        except ToolsRegistryError as e:
            self.online_note.setText(f"保存できませんでした: {e}")
