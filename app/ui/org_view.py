"""組織標準の画面（旧: 端末モード / 管理者モード）。

組織として決めた Python・ライブラリ（マニフェスト）に対する準拠状況を扱う。
  - 「このPCの準拠状況」: このPCとマニフェストの比較・同期（TerminalView）
  - 「全端末の集計（管理者）」: 全端末のレポート集計・マニフェスト編集（AdminView）
"""
from __future__ import annotations

from PySide6.QtWidgets import QLabel, QTabWidget, QVBoxLayout, QWidget

from ..config import RuntimePaths
from .admin_view import AdminView
from .terminal_view import TerminalView


class OrgView(QWidget):
    def __init__(self, paths: RuntimePaths, target_python: str, group: str = "default", parent=None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        title = QLabel("組織標準")
        title.setObjectName("h1")
        root.addWidget(title)
        desc = QLabel("組織として決めた Python・ライブラリ（マニフェスト）に、このPCや各端末がそろっているかを確認します。"
                      "ツールごとのライブラリは「ツール」画面で管理します。")
        desc.setObjectName("muted")
        desc.setWordWrap(True)
        root.addWidget(desc)
        self.tabs = QTabWidget()
        self.terminal_view = TerminalView(paths, target_python, group=group)
        self.admin_view = AdminView(paths)
        # 各画面の見出しはタブ名と重複するため隠す
        for view in (self.terminal_view, self.admin_view):
            view.layout().setContentsMargins(8, 8, 8, 8)
        for label in self.terminal_view.findChildren(QLabel):
            if label.objectName() == "h1":
                label.hide()
        self.tabs.addTab(self.terminal_view, "このPCの準拠状況")
        self.tabs.addTab(self.admin_view, "全端末の集計（管理者）")
        self.tabs.currentChanged.connect(lambda i: self.admin_view.refresh() if i == 1 else None)
        root.addWidget(self.tabs, 1)
