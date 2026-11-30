"""メインウィンドウ。

  - 左のサイドバー: ツール / 組織標準 / 設定 の切替。下部に現在の対象Python・共有フォルダを小さく表示
    （クリックで「設定」へ）
  - 対象Python・共有フォルダの変更処理（設定画面から呼ばれる）
"""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QFileDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QPushButton,
    QStackedWidget, QVBoxLayout, QWidget,
)

from ..config import RuntimePaths, is_env_overridden, write_user_config
from ..scanner import ScanError, get_local_python_version
from . import theme
from .org_view import OrgView
from .settings_view import SettingsView
from .tools_view import ToolsView

PAGE_TOOLS, PAGE_ORG, PAGE_SETTINGS = range(3)
NAV_ITEMS = [
    ("🧰  ツール", "登録したツールのライブラリ・環境・実行"),
    ("🏢  組織標準", "組織として決めた Python・ライブラリへの準拠状況（このPC／全端末）"),
    ("🔧  設定", "対象Python・共有フォルダ・ライブラリの取得元"),
]


class MainWindow(QMainWindow):
    def __init__(self, paths: RuntimePaths, target_python: str, group: str = "default"):
        super().__init__()
        self.setWindowTitle("PyEnvPanel — Python環境統一管理ツール")
        self.paths = paths
        self.group = group
        self._fit_to_screen()

        central = QWidget()
        outer = QHBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._build_sidebar())
        self.stack = QStackedWidget()
        outer.addWidget(self.stack, 1)
        self.setCentralWidget(central)

        self._build_views(target_python)
        self.nav.setCurrentRow(PAGE_TOOLS)

    def _fit_to_screen(self):
        """社用ノートPC（1366×768 等）でもはみ出さない大きさにする。"""
        screen = QGuiApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else None
        w, h = 1280, 800
        if avail is not None:
            w, h = min(w, avail.width() - 20), min(h, avail.height() - 40)
        self.resize(w, h)
        self.setMinimumSize(min(1000, w), min(620, h))

    def _build_sidebar(self) -> QWidget:
        side = QWidget()
        side.setFixedWidth(190)
        side.setStyleSheet("background:#0f172a;")
        layout = QVBoxLayout(side)
        layout.setContentsMargins(0, 16, 0, 12)
        title = QLabel("PyEnvPanel")
        title.setStyleSheet("color:white; font-size:18px; font-weight:bold; padding:0 18px;")
        sub = QLabel("Python環境統一管理ツール")
        sub.setStyleSheet("color:#94a3b8; font-size:11px; padding:0 18px 10px 18px;")
        layout.addWidget(title)
        layout.addWidget(sub)
        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        for label, tip in NAV_ITEMS:
            item = QListWidgetItem(label)
            item.setToolTip(tip)
            self.nav.addItem(item)
        self.nav.currentRowChanged.connect(self._show_page)
        layout.addWidget(self.nav, 1)
        # 現在の環境（クリックで設定へ）
        self.env_status = QPushButton("")
        self.env_status.setStyleSheet(
            "QPushButton { color:#cbd5e1; background:#1e293b; border:none; border-radius:6px; text-align:left;"
            " padding:8px 10px; margin:0 8px; font-size:11px; }"
            "QPushButton:hover { background:#334155; }"
        )
        self.env_status.setToolTip("クリックで設定を開きます")
        self.env_status.clicked.connect(lambda: self.nav.setCurrentRow(PAGE_SETTINGS))
        layout.addWidget(self.env_status)
        return side

    def _build_views(self, target_python: str):
        """共有フォルダを切り替えたときも、ここで各画面を作り直す。"""
        while self.stack.count():
            w = self.stack.widget(0)
            self.stack.removeWidget(w)
            w.deleteLater()
        self.org_view = OrgView(self.paths, target_python, group=self.group)
        self.terminal_view = self.org_view.terminal_view
        self.admin_view = self.org_view.admin_view
        # 組織標準の画面でPython本体を入れ直すと対象Pythonが切り替わるため、常に最新値を参照する
        self.tools_view = ToolsView(self.paths, lambda: self.terminal_view.target_python)
        self.settings_view = SettingsView(self)
        for w in (self.tools_view, self.org_view, self.settings_view):
            self.stack.addWidget(w)
        self._refresh_env_status()

    @property
    def target_python(self) -> str:
        return self.terminal_view.target_python

    def _refresh_env_status(self):
        try:
            ver = f"Python {get_local_python_version(self.target_python)}"
        except ScanError:
            ver = "Python: 実行できません"
        root = "同梱のサンプル" if self.paths.root.name == "sample_runtime" else theme.elide_middle(str(self.paths.root), 22)
        self.env_status.setText(f"対象: {ver}\n共有: {root}")

    def _show_page(self, index: int):
        if index < 0:
            return
        self.stack.setCurrentIndex(index)
        self._refresh_env_status()
        if index == PAGE_TOOLS:
            self.tools_view.ensure_loaded()
        elif index == PAGE_ORG and self.org_view.tabs.currentIndex() == 1:
            self.admin_view.refresh()
        elif index == PAGE_SETTINGS:
            self.settings_view.refresh()

    # ------------------------------------------------------------------ 環境の変更（設定画面から）
    def change_target_python(self):
        pattern = "python.exe (python.exe);;すべて (*)" if sys.platform == "win32" else "python (python python3*);;すべて (*)"
        path, _ = QFileDialog.getOpenFileName(self, "対象にするPythonを選択", str(Path(self.target_python).parent), pattern)
        if not path:
            return
        try:
            version = get_local_python_version(path)
        except ScanError as e:
            QMessageBox.warning(self, "Pythonとして実行できません", str(e))
            return
        write_user_config(target_python=path)
        self.terminal_view.target_python = path
        self.terminal_view.rescan()
        self.tools_view.set_paths(self.paths)
        self._refresh_env_status()
        self.settings_view.refresh()
        note = ("\n\n※ 環境変数 PYENV_PANEL_TARGET_PYTHON が設定されているため、次回起動時はそちらが優先されます。"
                if is_env_overridden("target") else "")
        QMessageBox.information(self, "対象Pythonを変更しました", f"Python {version}\n{path}{note}")

    def change_runtime_root(self):
        path = QFileDialog.getExistingDirectory(self, "共有フォルダ（runtime）を選択", str(self.paths.root))
        if not path:
            return
        new_root = Path(path)
        if not (new_root / "config").is_dir() and QMessageBox.question(
            self, "確認",
            f"{new_root} に config フォルダがありません。\n"
            "新しい共有フォルダとして使いますか？（ツールを登録すると config/tools.json が作られます）",
        ) != QMessageBox.Yes:
            return
        write_user_config(root=str(new_root))
        if is_env_overridden("runtime"):
            QMessageBox.information(
                self, "お知らせ",
                "環境変数 PYENV_PANEL_RUNTIME_ROOT が設定されているため、次回起動時はそちらが優先されます。",
            )
        self.paths = RuntimePaths(new_root)
        self._build_views(self.target_python)
        self.nav.setCurrentRow(PAGE_SETTINGS)
        self._show_page(PAGE_SETTINGS)
