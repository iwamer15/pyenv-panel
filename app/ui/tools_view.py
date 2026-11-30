"""ツール画面。

  - 左: 登録ツールのカード一覧（状態バッジ付き）。「📁 フォルダから一括登録」が主な追加方法
  - 右: 「すべてのツール」を選ぶとツールの一覧表（言語・環境・状態・▶実行）、
        ツールを選ぶとその詳細。詳細は3つのタブで構成する
          ライブラリ: そのツールの環境に必要なライブラリと、古い／新しい／一致 の判定・導入
          環境と実行: 共用の環境 / 専用の仮想環境の切替・作成、起動するファイル、▶実行
          構成      : ソース解析（処理の流れ・モジュール構成のフローチャート、記載漏れの確認）
  - 下: 再スキャン・進捗・折りたたみ式のログ
"""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QBrush, QColor, QDesktopServices, QFont, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QFrame,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QMessageBox,
    QPlainTextEdit, QProgressBar, QPushButton, QStackedWidget, QTableWidget, QTableWidgetItem,
    QTabWidget, QToolButton, QVBoxLayout, QWidget,
)

from .. import service, tools_registry, venv_manager
from ..config import RuntimePaths
from ..scanner import ScanError
from ..tool_compare import ACTION_STATUSES, InstallTarget, LibraryRow, LibStatus, RowEval
from ..tools_registry import ToolsRegistryError
from . import theme
from .env_panel import EnvPanel

ALL_TOOLS = "__all__"

# 判定ごとの (セル背景, 文字色, 表示ラベル)
STATUS_STYLE: dict[LibStatus, tuple[str, str, str]] = {
    LibStatus.MATCH: (*theme.OK_COLORS, "✔ 一致"),
    LibStatus.SATISFIED: (*theme.OK_COLORS, "✔ OK"),
    LibStatus.UNCONSTRAINED: (*theme.OK_COLORS, "✔ 導入済"),
    LibStatus.MISSING: (*theme.ERROR_COLORS, "✖ 未インストール"),
    LibStatus.OLDER: (*theme.WARN_COLORS, "▼ 古い"),
    LibStatus.NEWER: (*theme.INFO_COLORS, "▲ 新しい"),
    LibStatus.UNKNOWN: (*theme.CAUTION_COLORS, "？ 要確認"),
    LibStatus.CONFLICT: (*theme.CAUTION_COLORS, "⚠ 競合"),
    LibStatus.NOT_APPLICABLE: (*theme.MUTED_COLORS, "対象外"),
    LibStatus.NOT_REQUIRED: ("#ffffff", "#94a3b8", "—"),
}
OK_STATUSES = {LibStatus.MATCH, LibStatus.SATISFIED, LibStatus.UNCONSTRAINED}
NEEDED_ROW_BG = QColor("#eff6ff")   # 選択ツールが必要とする行のハイライト
DIM_FG = QColor("#94a3b8")

COL_STAR, COL_NAME, COL_SPEC, COL_INSTALLED, COL_STATUS, COL_ACTION, COL_USERS = range(7)
COLUMNS = ["", "ライブラリ", "必要なバージョン", "この環境のバージョン", "状態", "操作", "使用ツール"]

OV_NAME, OV_LANG, OV_ENV, OV_STATE, OV_ACTION = range(5)
OV_COLUMNS = ["ツール", "言語", "環境", "状態", "操作"]

FILTER_ALL, FILTER_NEEDED, FILTER_ACTION = range(3)
PAGE_EMPTY, PAGE_OVERVIEW, PAGE_DETAIL = range(3)
TAB_LIBRARY, TAB_ENV, TAB_ANALYSIS = range(3)


def row_action(ev: RowEval) -> tuple[str, bool, str] | None:
    """行の「操作」ボタンの (ラベル, upgrade, 説明)。ボタンを出さない行は None。"""
    if not ev.needed or not ev.install_spec:
        return None
    if ev.status == LibStatus.MISSING:
        return "導入", False, f"{ev.install_spec} をインストールします"
    if ev.status == LibStatus.OLDER:
        return "更新", False, f"要件（{ev.specifier}）を満たすバージョンへ更新します"
    if ev.status == LibStatus.NEWER:
        return "戻す", False, f"要件（{ev.specifier}）の範囲へダウングレードします"
    if ev.status == LibStatus.UNKNOWN:
        return "合わせる", False, f"要件（{ev.specifier}）に合わせて入れ直します"
    return "最新へ", True, f"要件（{ev.specifier or '指定なし'}）の範囲内で最新版へ更新します"


class ToolInstallWorker(QThread):
    progress = Signal(str)
    finished_ok = Signal(list)
    failed = Signal(str)

    def __init__(self, paths: RuntimePaths, target_python: str, targets: list[InstallTarget], allow_online: bool,
                 upgrade: bool):
        super().__init__()
        self._args = (paths, target_python, targets, allow_online, upgrade)

    def run(self):
        paths, target_python, targets, allow_online, upgrade = self._args
        try:
            results = service.run_tool_install(
                paths, target_python, targets, allow_online=allow_online, upgrade=upgrade,
                progress_cb=self.progress.emit,
            )
            self.finished_ok.emit(results)
        except Exception as e:  # noqa: BLE001 - UIに伝える
            self.failed.emit(str(e))


class EnvWorker(QThread):
    """専用環境の作成（複数ツール分を順番に）。jobs: [(tool_id, venv_dir, entry, make_launcher, rebuild)]"""
    progress = Signal(str)
    finished_ok = Signal(list)   # [(tool_id, 成功, メッセージ一覧)]

    def __init__(self, paths: RuntimePaths, base_python: str, jobs: list):
        super().__init__()
        self._paths, self._base, self._jobs = paths, base_python, jobs

    def run(self):
        out = []
        for tool_id, venv_dir, entry, make_launcher, rebuild in self._jobs:
            try:
                ok, msgs = service.setup_tool_env(self._paths, tool_id, self._base, Path(venv_dir), entry=entry,
                                                  make_launcher=make_launcher, rebuild=rebuild,
                                                  progress_cb=self.progress.emit)
            except Exception as e:  # noqa: BLE001 - UIに伝える
                ok, msgs = False, [str(e)]
            out.append((tool_id, ok, msgs))
        self.finished_ok.emit(out)


def target_usable(t: InstallTarget | None) -> bool:
    """専用環境が未作成のツールへの導入は行わない。"""
    return bool(t) and (not t.python or Path(t.python).exists())


class RegisterToolDialog(QDialog):
    def __init__(self, parent=None, initial_path: str = ""):
        super().__init__(parent)
        self.setWindowTitle("ツールを追加")
        self.resize(560, 0)
        form = QFormLayout(self)

        intro = QLabel("ツール名と、そのツールが必要とするライブラリを書いた requirements.txt を指定してください。")
        intro.setWordWrap(True)
        intro.setObjectName("muted")
        form.addRow(intro)

        path_row = QHBoxLayout()
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("requirements.txt のパス")
        browse = QPushButton("参照…")
        browse.clicked.connect(self._browse)
        path_row.addWidget(self.path_edit, 1)
        path_row.addWidget(browse)
        form.addRow("requirements.txt", path_row)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("例: 画像学習ツール")
        form.addRow("ツール名", self.name_edit)

        self.desc_edit = QLineEdit()
        self.desc_edit.setPlaceholderText("例: 学習データの前処理と学習を行う")
        form.addRow("説明（任意）", self.desc_edit)

        self.copy_check = QCheckBox("共有フォルダにコピーして保存する（全PCで同じ内容を参照。推奨）")
        self.copy_check.setChecked(True)
        form.addRow("", self.copy_check)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("追加")
        buttons.button(QDialogButtonBox.Ok).setObjectName("primary")
        buttons.button(QDialogButtonBox.Cancel).setText("キャンセル")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

        if initial_path:
            self._set_path(initial_path)

    def _browse(self):
        path, _ = QFileDialog.getOpenFileName(self, "requirements.txt を選択", "", "requirements (*.txt);;すべて (*)")
        if path:
            self._set_path(path)

    def _set_path(self, path: str):
        self.path_edit.setText(path)
        if not self.name_edit.text().strip():
            # 多くの場合 requirements.txt はツールのフォルダ直下にあるので、フォルダ名を候補にする
            self.name_edit.setText(Path(path).parent.name)
            self.name_edit.selectAll()
            self.name_edit.setFocus()


class ToolCard(QWidget):
    """左の一覧に並べるツール1件分の表示（名前・説明・状態バッジ）。"""

    def __init__(self, name: str, description: str, badges: list[QLabel], parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(4)
        title = QLabel(name)
        title.setStyleSheet("font-weight:bold; font-size:14px; background:transparent;")
        layout.addWidget(title)
        if description:
            # 1行に収めて高さを揃える（全文はツールチップ）
            desc = QLabel()
            desc.setObjectName("muted")
            desc.setStyleSheet("font-size:12px; background:transparent;")
            desc.setText(desc.fontMetrics().elidedText(description, Qt.ElideRight, 220))
            desc.setToolTip(description)
            layout.addWidget(desc)
        badge_row = QHBoxLayout()
        badge_row.setSpacing(4)
        for b in badges:
            badge_row.addWidget(b)
        badge_row.addStretch(1)
        layout.addLayout(badge_row)


class ToolsView(QWidget):
    """ツール画面。左: ツール一覧 / 右: 「すべてのツール」の一覧表、またはツールの詳細（3つのタブ）。"""

    def __init__(self, paths: RuntimePaths, target_python_getter: Callable[[], str], parent=None):
        super().__init__(parent)
        self.paths = paths
        self._target_python_getter = target_python_getter
        self.result: service.ToolsScanResult | None = None
        self._worker: ToolInstallWorker | None = None
        self._env_worker: EnvWorker | None = None
        self._loaded = False
        self._busy = False
        self._rows_cache: list[tuple[LibraryRow, RowEval]] = []
        self._progress_done = 0
        self._selected: str | None = None   # 選択中のツールID（ALL_TOOLS含む）。None は「既定=すべてのツール」
        self._analysis_panels: dict[str, QWidget] = {}
        self._pending_install_ids: list[str] = []

        self.setAcceptDrops(True)
        self._build_ui()
        QShortcut(QKeySequence("F5"), self, activated=self.rescan)

    # ================================================================== UI構築
    def _build_ui(self):
        root = QHBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(16)
        root.addWidget(self._build_left())

        right = QVBoxLayout()
        right.setSpacing(8)
        self.right_stack = QStackedWidget()
        self.right_stack.addWidget(self._build_empty_state())   # 0
        self.right_stack.addWidget(self._build_overview())      # 1
        self.right_stack.addWidget(self._build_detail())        # 2
        right.addWidget(self.right_stack, 1)
        right.addLayout(self._build_bottom_bar())
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(500)
        self.log.setFixedHeight(120)
        self.log.setVisible(False)
        right.addWidget(self.log)
        root.addLayout(right, 1)

    def _build_left(self) -> QWidget:
        w = QWidget()
        w.setFixedWidth(250)
        left = QVBoxLayout(w)
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(6)
        title = QLabel("ツール")
        title.setObjectName("h2")
        left.addWidget(title)
        self.discover_btn = QPushButton("📁 フォルダから一括登録")
        self.discover_btn.setObjectName("primary")
        self.discover_btn.setToolTip("ツールを置いているフォルダを選ぶと、中の各ツールを検出してまとめて登録します")
        self.discover_btn.clicked.connect(self.discover_tools)
        left.addWidget(self.discover_btn)
        self.add_tool_btn = QPushButton("＋ 1件ずつ追加")
        self.add_tool_btn.setToolTip("requirements.txt を指定して、ツールを1件登録します")
        self.add_tool_btn.setObjectName("link")
        self.add_tool_btn.clicked.connect(lambda: self.add_tool())
        left.addWidget(self.add_tool_btn, 0, Qt.AlignLeft)
        self.tool_list = QListWidget()
        self.tool_list.setObjectName("toollist")
        self.tool_list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.tool_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tool_list.currentItemChanged.connect(self._on_tool_changed)
        left.addWidget(self.tool_list, 1)
        hint = QLabel("requirements.txt をドラッグ&ドロップしても追加できます")
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        hint.setStyleSheet("font-size:11px;")
        left.addWidget(hint)
        return w

    def _build_empty_state(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.addStretch(1)
        icon = QLabel("🧰")
        icon.setAlignment(Qt.AlignCenter)
        icon.setStyleSheet("font-size:48px;")
        msg = QLabel("まだツールが登録されていません")
        msg.setObjectName("h1")
        msg.setAlignment(Qt.AlignCenter)
        sub = QLabel("ツールを置いているフォルダを選ぶと、中のツールを検出して登録し、\n"
                     "必要なライブラリの導入（ツールごとの専用環境の作成）までまとめて行えます。")
        sub.setObjectName("muted")
        sub.setAlignment(Qt.AlignCenter)
        btn = QPushButton("📁 フォルダから一括登録")
        btn.setObjectName("primary")
        btn.clicked.connect(self.discover_tools)
        for x in (icon, msg, sub):
            layout.addWidget(x)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(btn)
        row.addStretch(1)
        layout.addLayout(row)
        layout.addStretch(2)
        return w

    def _make_banner(self) -> tuple[QFrame, QLabel, QHBoxLayout]:
        banner = QFrame()
        banner.setObjectName("banner")
        lay = QHBoxLayout(banner)
        lay.setContentsMargins(14, 10, 10, 10)
        label = QLabel("")
        label.setTextFormat(Qt.RichText)
        label.setWordWrap(True)
        lay.addWidget(label, 1)
        return banner, label, lay

    def _paint_banner(self, banner: QFrame, label: QLabel, colors, icon: str, text: str):
        bg, fg = colors
        banner.setStyleSheet(f"QFrame#banner {{ background:{bg}; }} QLabel {{ color:{fg}; background:transparent; }}")
        label.setText(f"<span style='font-size:20px'>{icon}</span>&nbsp;&nbsp;{text}")

    # ---- すべてのツール（一覧表）
    def _build_overview(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        head = QVBoxLayout()
        head.setSpacing(2)
        t = QLabel("すべてのツール")
        t.setObjectName("h1")
        self.ov_meta = QLabel("")
        self.ov_meta.setObjectName("muted")
        head.addWidget(t)
        head.addWidget(self.ov_meta)
        layout.addLayout(head)

        self.ov_banner, self.ov_banner_label, lay = self._make_banner()
        self.ov_env_btn = QPushButton("未作成の専用環境を作成")
        self.ov_env_btn.clicked.connect(self.create_missing_envs)
        self.ov_install_btn = QPushButton("要対応をまとめて導入")
        self.ov_install_btn.setObjectName("primary")
        self.ov_install_btn.clicked.connect(lambda: self.install_for_tools(list(self.result.table.tool_names)))
        lay.addWidget(self.ov_env_btn)
        lay.addWidget(self.ov_install_btn)
        layout.addWidget(self.ov_banner)

        self.ov_warn = QLabel("")
        self.ov_warn.setWordWrap(True)
        bg, fg = theme.CAUTION_COLORS
        self.ov_warn.setStyleSheet(f"background:{bg}; color:{fg}; border-radius:6px; padding:6px 10px;")
        layout.addWidget(self.ov_warn)

        self.ov_table = QTableWidget(0, len(OV_COLUMNS))
        self.ov_table.setHorizontalHeaderLabels(OV_COLUMNS)
        h = self.ov_table.horizontalHeader()
        h.setSectionResizeMode(QHeaderView.ResizeToContents)
        h.setSectionResizeMode(OV_NAME, QHeaderView.Stretch)
        h.setHighlightSections(False)
        self.ov_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.ov_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.ov_table.setSelectionMode(QTableWidget.SingleSelection)
        self.ov_table.setShowGrid(False)
        self.ov_table.verticalHeader().setVisible(False)
        self.ov_table.verticalHeader().setDefaultSectionSize(40)
        self.ov_table.cellDoubleClicked.connect(lambda r, _c: self._select_tool(self._ov_ids[r]))
        layout.addWidget(self.ov_table, 1)
        hint = QLabel("行をダブルクリックすると、そのツールの詳細（ライブラリ・環境と実行・構成）を開きます")
        hint.setObjectName("muted")
        hint.setStyleSheet("font-size:12px;")
        layout.addWidget(hint)
        self._ov_ids: list[str] = []
        return w

    # ---- ツールの詳細
    def _build_detail(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        head = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        self.title_label = QLabel("-")
        self.title_label.setObjectName("h1")
        self.meta_label = QLabel("")
        self.meta_label.setTextFormat(Qt.RichText)
        title_box.addWidget(self.title_label)
        title_box.addWidget(self.meta_label)
        head.addLayout(title_box, 1)
        self.run_btn = QPushButton("▶ 実行")
        self.run_btn.clicked.connect(lambda: self.run_tool(self._current_tool_id()))
        head.addWidget(self.run_btn, 0, Qt.AlignTop)
        self.more_btn = QToolButton()
        self.more_btn.setText("⋯")
        self.more_btn.setToolTip("その他の操作")
        self.more_btn.setStyleSheet(
            "QToolButton { border:1px solid #cbd5e1; border-radius:6px; padding:5px 12px; background:white; font-weight:bold; }"
            "QToolButton::menu-indicator { image:none; width:0; }"
        )
        self.more_btn.setPopupMode(QToolButton.InstantPopup)
        more_menu = QMenu(self.more_btn)
        more_menu.addAction("依存ファイルを開く", self.open_requirements)
        more_menu.addAction("ツールのフォルダを開く", lambda: self.open_requirements(folder=True))
        more_menu.addSeparator()
        more_menu.addAction("このツールの登録を解除…", self.remove_tool)
        self.more_btn.setMenu(more_menu)
        head.addWidget(self.more_btn, 0, Qt.AlignTop)
        layout.addLayout(head)

        self.banner, self.banner_label, lay = self._make_banner()
        self.install_all_btn = QPushButton("まとめて導入")
        self.install_all_btn.setObjectName("primary")
        self.install_all_btn.clicked.connect(self.install_all_actions)
        self.env_btn = QPushButton("専用環境を作成")
        self.env_btn.setObjectName("primary")
        self.env_btn.clicked.connect(lambda: self.tabs.setCurrentIndex(TAB_ENV))
        lay.addWidget(self.install_all_btn)
        lay.addWidget(self.env_btn)
        layout.addWidget(self.banner)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_library_tab(), "ライブラリ")
        self.env_panel = EnvPanel()
        self.env_panel.apply_requested.connect(self._on_env_apply)
        self.env_panel.run_requested.connect(lambda: self.run_tool(self._current_tool_id()))
        self.tabs.addTab(self.env_panel, "環境と実行")
        self.analysis_holder = QStackedWidget()
        self.tabs.addTab(self.analysis_holder, "構成（フローチャート）")
        self.tabs.currentChanged.connect(self._on_tab_changed)
        layout.addWidget(self.tabs, 1)
        return w

    def _build_library_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(8, 10, 8, 6)
        layout.setSpacing(8)
        self.warning_label = QLabel("")
        self.warning_label.setWordWrap(True)
        bg, fg = theme.CAUTION_COLORS
        self.warning_label.setStyleSheet(f"background:{bg}; color:{fg}; border-radius:6px; padding:6px 10px;")
        self.warning_label.setVisible(False)
        layout.addWidget(self.warning_label)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(0)
        self.filter_group = QButtonGroup(self)
        self.filter_buttons: dict[int, QPushButton] = {}
        for fid, label in ((FILTER_NEEDED, "必要なもの"), (FILTER_ACTION, "要対応のみ"), (FILTER_ALL, "共用環境のすべて")):
            b = QPushButton(label)
            b.setObjectName("segment")
            b.setCheckable(True)
            self.filter_group.addButton(b, fid)
            self.filter_buttons[fid] = b
            filter_row.addWidget(b)
        self.filter_buttons[FILTER_ALL].setToolTip("共用の環境に入れる、ほかのツールのライブラリも表示します")
        self.filter_buttons[FILTER_NEEDED].setChecked(True)
        self.filter_group.idClicked.connect(lambda _: self._refresh_table())
        filter_row.addStretch(1)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("🔍 ライブラリ名で絞り込み")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setFixedWidth(220)
        self.search_edit.textChanged.connect(self._refresh_table)
        filter_row.addWidget(self.search_edit)
        layout.addLayout(filter_row)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(COL_USERS, QHeaderView.Stretch)
        header.setHighlightSections(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.ExtendedSelection)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_context_menu)
        layout.addWidget(self.table, 1)
        legend = QLabel("▼古い / ▲新しい = 要件と比べたこの環境のバージョン　右クリックで複数行をまとめて操作")
        legend.setObjectName("muted")
        legend.setStyleSheet("font-size:12px;")
        layout.addWidget(legend)
        return w

    def _build_bottom_bar(self) -> QHBoxLayout:
        bottom = QHBoxLayout()
        self.rescan_btn = QPushButton("⟳ 再スキャン")
        self.rescan_btn.setToolTip("このPCのライブラリと依存ファイルを読み直します（F5）")
        self.rescan_btn.clicked.connect(self.rescan)
        bottom.addWidget(self.rescan_btn)
        bottom.addStretch(1)
        self.progress_label = QLabel("")
        self.progress_label.setObjectName("muted")
        self.progress = QProgressBar()
        self.progress.setFixedWidth(180)
        self.progress.setTextVisible(False)
        self.progress.setVisible(False)
        bottom.addWidget(self.progress_label)
        bottom.addWidget(self.progress)
        self.log_toggle = QPushButton("ログを表示 ▾")
        self.log_toggle.setObjectName("link")
        self.log_toggle.clicked.connect(lambda: self._set_log_visible(not self.log.isVisible()))
        bottom.addWidget(self.log_toggle)
        return bottom

    def _set_log_visible(self, visible: bool):
        self.log.setVisible(visible)
        self.log_toggle.setText("ログを隠す ▴" if visible else "ログを表示 ▾")

    def _append_log(self, text: str):
        self.log.appendPlainText(text)

    # ================================================================== ドラッグ&ドロップ登録
    def dragEnterEvent(self, event):
        urls = event.mimeData().urls()
        if urls and urls[0].isLocalFile() and urls[0].toLocalFile().lower().endswith(".txt"):
            event.acceptProposedAction()

    def dropEvent(self, event):
        self.add_tool(event.mimeData().urls()[0].toLocalFile())

    # ================================================================== スキャン
    def set_paths(self, paths: RuntimePaths):
        """共有フォルダ・対象Pythonを切り替えたときに呼ばれる。"""
        self.paths = paths
        self._loaded = False
        self._analysis_panels.clear()

    def ensure_loaded(self):
        """画面を初めて開いたときだけスキャンする（起動を遅くしないため）。"""
        if not self._loaded:
            self.rescan()

    def rescan(self):
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.result = service.run_tools_scan(self.paths, self._target_python_getter())
        except (ScanError, ToolsRegistryError) as e:
            self._append_log(f"[エラー] {e}")
            self._set_log_visible(True)
            QMessageBox.warning(self, "スキャン失敗", str(e))
            return
        finally:
            QApplication.restoreOverrideCursor()
        self._loaded = True
        self._populate_tool_list()
        self._refresh_current()
        table = self.result.table
        self._append_log(f"スキャン完了: 登録ツール {len(table.tool_names)} 件 / ライブラリ {len(table.rows)} 件")

    # ================================================================== 状態の集計（一覧・カード共通）
    def _tool(self, tool_id: str | None):
        return self.result.registry.find(tool_id) if (self.result and tool_id) else None

    def _env(self, tool_id: str | None):
        return self.result.tool_envs.get(tool_id) if (self.result and tool_id) else None

    def _usable_actions(self, tool_id: str | None) -> list[tuple[LibraryRow, RowEval]]:
        return [(r, ev) for r, ev in self.result.table.action_specs(tool_id) if target_usable(ev.target)]

    def _tool_state(self, tool_id: str) -> tuple[str, tuple[str, str], int]:
        """(状態ラベル, 色, 要対応件数)。"""
        table = self.result.table
        env = self._env(tool_id)
        if tool_id in table.tool_errors:
            return "✖ 読込エラー", theme.ERROR_COLORS, 0
        if env is not None and env.mode == "venv" and env.status != "ok":
            return ("⚙ 環境が壊れています" if env.status == "broken" else "⚙ 専用環境 未作成"), theme.WARN_COLORS, 0
        n = len(self._usable_actions(tool_id))
        if n:
            return f"! 要対応 {n}", theme.WARN_COLORS, n
        if self._conflict_rows(tool_id):
            return "⚠ 競合あり", theme.CAUTION_COLORS, 0
        return "✔ 使えます", theme.OK_COLORS, 0

    def _conflict_rows(self, tool_id: str) -> list[LibraryRow]:
        return [r for r in self.result.table.rows if r.conflicts and tool_id in r.reqs]

    def _env_short(self, tool) -> str:
        if tool.language == "node":
            return "node_modules（npm）"
        env = self._env(tool.id)
        if env is None or env.mode == "shared":
            return "共用の環境"
        inside = env.venv_dir is not None and env.venv_dir.parent.resolve() == self._tool_folder(tool).resolve()
        where = ".venv" if inside else "このPCのローカル"
        if env.status == "ok":
            return f"専用環境（{where}・Python {env.python_version}）"
        return f"専用環境（{where}・{'未作成' if env.status == 'none' else '壊れています'}）"

    def _tool_badges(self, tool_id: str) -> list[QLabel]:
        tool = self._tool(tool_id)
        badges = []
        if tool and tool.language == "node":
            badges.append(theme.pill("Node.js", theme.MUTED_COLORS))
        env = self._env(tool_id)
        if env is not None and env.mode == "venv" and env.status == "ok":
            badges.append(theme.pill("専用環境", theme.INFO_COLORS))
        label, colors, _ = self._tool_state(tool_id)
        badges.append(theme.pill(label, colors))
        return badges

    # ================================================================== 左の一覧
    def _populate_tool_list(self):
        self.tool_list.blockSignals(True)
        self.tool_list.clear()
        tools = self.result.registry.tools
        if tools:
            n_ok = sum(1 for t in tools if self._tool_state(t.id)[0].startswith("✔"))
            summary = theme.pill(f"使える {n_ok} / {len(tools)}", theme.OK_COLORS if n_ok == len(tools) else theme.WARN_COLORS)
            entries = [(ALL_TOOLS, "すべてのツール", "", [summary])]
            entries += [(t.id, t.name, t.description, self._tool_badges(t.id)) for t in tools]
        else:
            entries = []
        select_row = 0
        for i, (tid, name, desc, badges) in enumerate(entries):
            card = ToolCard(name, desc, badges)
            item = QListWidgetItem()
            item.setData(Qt.UserRole, tid)
            card.ensurePolished()
            item.setSizeHint(card.sizeHint() + QSize(0, 6))
            self.tool_list.addItem(item)
            self.tool_list.setItemWidget(item, card)
            if tid == self._selected:
                select_row = i
        if entries:
            self.tool_list.setCurrentRow(select_row)
            self._selected = entries[select_row][0]
        else:
            self._selected = None
        self.tool_list.blockSignals(False)

    def _on_tool_changed(self, current, _previous=None):
        if current is not None:
            self._selected = current.data(Qt.UserRole)
            self._refresh_current()

    def _current_tool_id(self) -> str | None:
        """表示中のツールID。「すべてのツール」は None。"""
        return None if self._selected in (None, ALL_TOOLS) else self._selected

    def _select_tool(self, tool_id: str, tab: int | None = None):
        for i in range(self.tool_list.count()):
            if self.tool_list.item(i).data(Qt.UserRole) == tool_id:
                self.tool_list.setCurrentRow(i)
                break
        if tab is not None:
            self.tabs.setCurrentIndex(tab)

    def _refresh_current(self):
        if self.result is None:
            return
        if not self.result.registry.tools:
            self.right_stack.setCurrentIndex(PAGE_EMPTY)
        elif self._current_tool_id() is None:
            self.right_stack.setCurrentIndex(PAGE_OVERVIEW)
            self._refresh_overview()
        else:
            self.right_stack.setCurrentIndex(PAGE_DETAIL)
            self._refresh_detail()

    # ================================================================== すべてのツール
    def _refresh_overview(self):
        table = self.result.table
        tools = self.result.registry.tools
        n_venv = sum(1 for t in tools if (self._env(t.id) and self._env(t.id).mode == "venv"))
        self.ov_meta.setText(f"登録 {len(tools)} 件（専用環境 {n_venv} 件・共用の環境 "
                             f"{sum(1 for t in tools if t.language == 'python') - n_venv} 件・Node.js "
                             f"{sum(1 for t in tools if t.language == 'node')} 件）")

        states = {t.id: self._tool_state(t.id) for t in tools}
        n_ok = sum(1 for s in states.values() if s[0].startswith("✔"))
        missing_env = [t.id for t in tools if (e := self._env(t.id)) and e.mode == "venv" and e.status != "ok"]
        targets, skipped = self._merged_targets([t.id for t in tools])
        if n_ok == len(tools):
            self._paint_banner(self.ov_banner, self.ov_banner_label, theme.OK_COLORS, "✔",
                               f"<b>{len(tools)} 件すべてのツールがこのPCでそのまま使えます</b>")
        else:
            parts = []
            if targets:
                parts.append(f"導入・更新が必要なライブラリ {len(targets)} 件")
            if missing_env:
                parts.append(f"専用環境が未作成のツール {len(missing_env)} 件")
            if skipped:
                parts.append(f"共用の環境で競合しているライブラリ {len(skipped)} 件（ツールを選んで個別に対応）")
            self._paint_banner(self.ov_banner, self.ov_banner_label, theme.WARN_COLORS, "!",
                               f"<b>{len(tools)} 件中 {n_ok} 件のツールが使える状態です</b><br>{' ／ '.join(parts)}")
        self.ov_install_btn.setVisible(bool(targets))
        self.ov_install_btn.setText(f"要対応をまとめて導入（{len(targets)}件）")
        self.ov_env_btn.setVisible(bool(missing_env))
        self.ov_env_btn.setText(f"未作成の専用環境を作成（{len(missing_env)}件）")

        notes = [f"{table.tool_names[t]}: {e}" for t, e in table.tool_errors.items()]
        for tid, warns in table.tool_warnings.items():
            notes += [f"{table.tool_names[tid]}: {w}" for w in warns]
        self.ov_warn.setText("⚠ " + "\n⚠ ".join(notes[:6]) + (f"\n…ほか {len(notes) - 6} 件" if len(notes) > 6 else "")
                             if notes else "")
        self.ov_warn.setVisible(bool(notes))

        self._ov_ids = [t.id for t in tools]
        self.ov_table.setRowCount(len(tools))
        bold = QFont()
        bold.setBold(True)
        for r, t in enumerate(tools):
            label, colors, _n = states[t.id]
            values = {
                OV_NAME: t.name,
                OV_LANG: "Node.js" if t.language == "node" else "Python",
                OV_ENV: self._env_short(t),
                OV_STATE: label,
            }
            for c, v in values.items():
                item = QTableWidgetItem(v)
                item.setToolTip(str(self._tool_folder(t)))
                if c == OV_NAME:
                    item.setFont(bold)
                if c == OV_STATE:
                    item.setBackground(QBrush(QColor(colors[0])))
                    item.setForeground(QBrush(QColor(colors[1])))
                    item.setFont(bold)
                    item.setTextAlignment(Qt.AlignCenter)
                self.ov_table.setItem(r, c, item)
            self.ov_table.setCellWidget(r, OV_ACTION, self._overview_actions(t))

    def _overview_actions(self, tool) -> QWidget:
        holder = QWidget()
        holder.setStyleSheet("background:transparent;")
        lay = QHBoxLayout(holder)
        lay.setContentsMargins(6, 2, 6, 2)
        lay.setSpacing(6)
        env = self._env(tool.id)
        if tool.language == "python" and env is not None and env.mode == "venv" and env.status != "ok":
            b = QPushButton("環境を作成")
            b.setObjectName("rowaction")
            b.clicked.connect(lambda _=False, tid=tool.id: self._select_tool(tid, TAB_ENV))
            lay.addWidget(b)
        elif self._runnable(tool):
            b = QPushButton("▶ 実行")
            b.setObjectName("rowaction")
            b.clicked.connect(lambda _=False, tid=tool.id: self.run_tool(tid))
            lay.addWidget(b)
        open_btn = QPushButton("詳細")
        open_btn.setObjectName("link")
        open_btn.clicked.connect(lambda _=False, tid=tool.id: self._select_tool(tid, TAB_LIBRARY))
        lay.addWidget(open_btn)
        lay.addStretch(1)
        return holder

    def _runnable(self, tool) -> bool:
        env = self._env(tool.id)
        return tool.language == "python" and bool(tool.entry) and env is not None and env.ready

    # ================================================================== ツールの詳細
    def _refresh_detail(self):
        tool_id = self._current_tool_id()
        tool = self._tool(tool_id)
        if tool is None:
            return
        self.title_label.setText(tool.name)
        folder = self._tool_folder(tool)
        lang = "Node.js" if tool.language == "node" else "Python"
        self.meta_label.setText(
            f"<span style='color:#64748b'>{lang} ・ {self._env_short(tool)} ・ フォルダ: {folder.name}</span>"
            + (f"<span style='color:#64748b'> ・ {tool.description}</span>" if tool.description else "")
        )
        self.meta_label.setToolTip(str(folder))
        self.run_btn.setVisible(self._runnable(tool))
        self.run_btn.setToolTip(f"{tool.entry} を起動します" if tool.entry else "")
        self._refresh_banner(tool_id)
        self._refresh_library_tab(tool)
        self.env_panel.set_tool(self.paths, tool, self._env(tool_id), busy=self._busy)
        self.tabs.setTabEnabled(TAB_ANALYSIS, tool.language == "python")
        if self.tabs.currentIndex() == TAB_ANALYSIS:
            self._show_analysis(tool)

    def _refresh_banner(self, tool_id: str):
        table = self.result.table
        name = table.tool_names.get(tool_id, "")
        counts = table.summary(tool_id)
        actions = self._usable_actions(tool_id)
        total = sum(counts.values())
        env = self._env(tool_id)
        self.env_btn.setVisible(False)
        self.install_all_btn.setVisible(False)

        if tool_id in table.tool_errors:
            self._paint_banner(self.banner, self.banner_label, theme.ERROR_COLORS, "✖",
                               f"<b>依存ファイルを読み込めません</b><br>{table.tool_errors[tool_id]}")
            return
        if env is not None and env.mode == "venv" and env.status != "ok":
            broken = env.status == "broken"
            self._paint_banner(
                self.banner, self.banner_label, theme.INFO_COLORS, "⚙",
                f"<b>専用環境が{'壊れています' if broken else 'まだ作られていません'}</b><br>"
                f"{'作り直す' if broken else '作成する'}と、必要なライブラリをその環境に導入できます")
            self.env_btn.setText("専用環境を作り直す" if broken else "専用環境を作成")
            self.env_btn.setVisible(True)
            return
        if actions:
            parts = [f"{label} {counts[st]}" for st, label in
                     ((LibStatus.MISSING, "未インストール"), (LibStatus.OLDER, "古い"),
                      (LibStatus.NEWER, "新しい"), (LibStatus.UNKNOWN, "要確認")) if counts.get(st)]
            self._paint_banner(self.banner, self.banner_label, theme.WARN_COLORS, "!",
                               f"<b>あと {len(actions)} 件の対応で使えます</b><br>{' ／ '.join(parts)}")
            self.install_all_btn.setText(f"まとめて導入（{len(actions)}件）")
            self.install_all_btn.setVisible(True)
            return
        conflicts = self._conflict_rows(tool_id)
        if conflicts:
            self._paint_banner(
                self.banner, self.banner_label, theme.CAUTION_COLORS, "⚠",
                f"<b>使えますが、共用の環境でほかのツールと競合しているライブラリがあります</b><br>"
                f"{', '.join(r.name for r in conflicts)}　→「環境と実行」で専用環境にすると競合しなくなります")
            return
        tail = "　▶ 実行 で起動できます" if self._runnable(self._tool(tool_id)) else ""
        self._paint_banner(self.banner, self.banner_label, theme.OK_COLORS, "✔",
                           f"<b>{name} はこのPCでそのまま使えます</b><br>必要なライブラリ {total} 件がすべて要件を満たしています{tail}")

    # ---- ライブラリタブ
    def _refresh_library_tab(self, tool):
        table = self.result.table
        scoped = tool.language == "node" or (self._env(tool.id) and self._env(tool.id).mode == "venv")
        # 専用環境・npm のツールでは、ほかのツールの行は無関係なので「共用環境のすべて」は出さない
        self.filter_buttons[FILTER_ALL].setVisible(not scoped)
        if scoped and self.filter_group.checkedId() == FILTER_ALL:
            self.filter_buttons[FILTER_NEEDED].setChecked(True)
        notes = [f"{w}" for w in table.tool_warnings.get(tool.id, [])]
        self.warning_label.setText("⚠ " + "\n⚠ ".join(notes) if notes else "")
        self.warning_label.setVisible(bool(notes))
        self._refresh_table()

    def _visible_rows(self) -> list[tuple[LibraryRow, RowEval]]:
        tool_id = self._current_tool_id()
        mode = self.filter_group.checkedId()
        query = self.search_edit.text().strip().lower()
        tool = self._tool(tool_id)
        scoped = tool is not None and (tool.language == "node" or (self._env(tool_id) and self._env(tool_id).mode == "venv"))
        out = []
        for row in self.result.table.rows:
            # 同じ環境の行だけを見る（専用環境・npm: そのツールの行 / 共用: 共用環境の行）
            if scoped and row.scoped_tool != tool_id:
                continue
            if not scoped and row.scoped_tool is not None:
                continue
            ev = row.evaluate(tool_id)
            if mode == FILTER_NEEDED and not ev.needed and ev.status != LibStatus.NOT_APPLICABLE:
                continue
            if mode == FILTER_ACTION and not (ev.needed and ev.status in ACTION_STATUSES):
                continue
            if query and query not in row.name.lower() and query not in row.key:
                continue
            out.append((row, ev))
        out.sort(key=lambda re_: (not re_[1].needed, re_[1].status not in ACTION_STATUSES, re_[0].name.lower()))
        return out

    def _refresh_table(self):
        if self.result is None or self._current_tool_id() is None:
            return
        table = self.result.table
        tool = self._tool(self._current_tool_id())
        show_all = self.filter_group.checkedId() == FILTER_ALL
        self.table.setColumnHidden(COL_STAR, not show_all)
        scoped = tool.language == "node" or (self._env(tool.id) and self._env(tool.id).mode == "venv")
        self.table.setColumnHidden(COL_USERS, bool(scoped))
        rows = self._visible_rows()
        self._rows_cache = rows
        self.table.clearContents()
        self.table.setRowCount(len(rows))
        bold = QFont()
        bold.setBold(True)
        for r, (row, ev) in enumerate(rows):
            bg, fg, status_label = STATUS_STYLE[ev.status]
            users = [table.tool_names[t] for t in row.reqs] + [f"{table.tool_names[t]}(対象外)" for t in row.excluded]
            values = {
                COL_STAR: "★" if ev.needed else "",
                COL_NAME: row.name,
                COL_SPEC: ev.specifier or ("指定なし" if ev.needed else ""),
                COL_INSTALLED: row.installed_version or "—",
                COL_STATUS: status_label,
                COL_ACTION: "",
                COL_USERS: ("⚠ 競合 " if row.conflicts else "") + ", ".join(users),
            }
            tooltip = self._row_tooltip(row)
            for c, value in values.items():
                cell = QTableWidgetItem(value)
                cell.setToolTip(tooltip)
                if not ev.needed:
                    cell.setForeground(QBrush(DIM_FG))
                elif show_all:
                    cell.setBackground(QBrush(NEEDED_ROW_BG))
                if c == COL_NAME and ev.needed:
                    cell.setFont(bold)
                if c == COL_STAR:
                    cell.setTextAlignment(Qt.AlignCenter)
                    cell.setForeground(QBrush(QColor("#d97706")))
                elif c == COL_STATUS:
                    cell.setBackground(QBrush(QColor(bg)))
                    cell.setForeground(QBrush(QColor(fg)))
                    cell.setFont(bold)
                    cell.setTextAlignment(Qt.AlignCenter)
                elif c == COL_USERS and row.conflicts:
                    cell.setForeground(QBrush(QColor(theme.CAUTION_COLORS[1])))
                self.table.setItem(r, c, cell)
            self._set_action_widget(r, row, ev)

    def _set_action_widget(self, r: int, row: LibraryRow, ev: RowEval):
        action = row_action(ev) if (ev.target is None or target_usable(ev.target)) else None
        holder = QWidget()
        holder.setStyleSheet("background:transparent;")
        lay = QHBoxLayout(holder)
        lay.setContentsMargins(6, 2, 6, 2)
        if action is not None:
            label, upgrade, tip = action
            btn = QPushButton(label)
            btn.setToolTip(tip)
            btn.setCursor(Qt.PointingHandCursor)
            if ev.status in OK_STATUSES:
                btn.setObjectName("link")        # 既に要件OKの行は控えめに
            else:
                btn.setObjectName("rowaction")
                fg = STATUS_STYLE[ev.status][1]
                btn.setStyleSheet(f"QPushButton {{ border-color:{fg}; color:{fg}; font-weight:bold; }}")
            btn.clicked.connect(lambda _=False, t=ev.target, u=upgrade, st=ev.status, n=row.name:
                                self._run_single(n, t, u, st))
            lay.addWidget(btn)
        lay.addStretch(1)
        self.table.setCellWidget(r, COL_ACTION, holder)

    def _row_tooltip(self, row: LibraryRow) -> str:
        names = self.result.table.tool_names
        lines = [f"{row.name}（この環境: {row.installed_version or '未インストール'}）"]
        for tid, req in row.reqs.items():
            lines.append(f"  {names[tid]}: {req.raw_spec or req.specifier or '指定なし'}  [{req.source}]")
        for tid, req in row.excluded.items():
            lines.append(f"  {names[tid]}: 環境マーカーによりこのPCでは対象外（{req.marker}）")
        if row.conflicts:
            lines.append("⚠ 競合:")
            lines += [f"  {m}" for m in row.conflicts]
        return "\n".join(lines)

    # ---- 構成タブ（ソース解析）
    def _on_tab_changed(self, index: int):
        if index == TAB_ANALYSIS:
            tool = self._tool(self._current_tool_id())
            if tool is not None:
                self._show_analysis(tool)

    def _show_analysis(self, tool):
        from packaging.utils import canonicalize_name

        from ..requirements_file import RequirementsFileError, parse_dependency_file
        from .analysis_dialog import AnalysisPanel

        panel = self._analysis_panels.get(tool.id)
        if panel is None:
            folder = self._tool_folder(tool)
            if not tool.tool_dir and (self.paths.root / "config" / "tools") in folder.parents:
                panel = QLabel("このツールは requirements.txt だけを共有フォルダにコピーして登録したため、ソースの場所がわかりません。\n"
                               "「フォルダから一括登録」で登録し直すと、処理の流れを解析できます。")
                panel.setObjectName("muted")
                panel.setAlignment(Qt.AlignCenter)
                panel.setWordWrap(True)
            else:
                try:
                    declared = {canonicalize_name(r.name) for r in
                                parse_dependency_file(tools_registry.resolve_requirements_path(self.paths, tool)).requirements}
                except RequirementsFileError:
                    declared = None
                panel = AnalysisPanel(folder, self._target_python_getter(), declared=declared, embedded=True)
                panel.saved.connect(lambda _p: self.rescan())
                panel.start()
            self._analysis_panels[tool.id] = panel
            self.analysis_holder.addWidget(panel)
        self.analysis_holder.setCurrentWidget(panel)

    # ================================================================== 右クリックメニュー
    def _selected_rows(self) -> list[tuple[LibraryRow, RowEval]]:
        idx = sorted({i.row() for i in self.table.selectedIndexes()})
        return [self._rows_cache[i] for i in idx if i < len(self._rows_cache)]

    def _show_context_menu(self, pos):
        clicked = self.table.indexAt(pos)
        if clicked.isValid() and not self.table.selectionModel().isRowSelected(clicked.row(), clicked.parent()):
            self.table.selectRow(clicked.row())
        selected = self._selected_rows()
        if not selected:
            return
        menu = QMenu(self)
        n = len(selected)
        menu.addAction(f"要件どおり導入（{n}件）", lambda: self.install_rows(selected, upgrade=False))
        menu.addAction(f"要件の範囲内で最新へ更新（{n}件）", lambda: self.install_rows(selected, upgrade=True))
        menu.addSeparator()
        names = [row.name for row, _ in selected]
        menu.addAction("ライブラリ名をコピー", lambda: QGuiApplication.clipboard().setText("\n".join(names)))
        if n == 1 and selected[0][0].ecosystem == "pip":
            menu.addAction("PyPIのページを開く",
                           lambda: QDesktopServices.openUrl(QUrl(f"https://pypi.org/project/{selected[0][0].name}/")))
        menu.exec(self.table.viewport().mapToGlobal(pos))

    # ================================================================== 導入・更新
    def _allow_online(self) -> bool:
        try:
            return tools_registry.load_registry(self.paths).allow_online
        except ToolsRegistryError:
            return False

    def _target_for(self, row: LibraryRow, ev: RowEval) -> InstallTarget | None:
        if ev.target:
            return ev.target
        # 表示中のツールでは不要な行を選んだ場合は、全ツール合算の要件で導入する
        return row.evaluate(None).target

    def _run_single(self, name: str, target: InstallTarget, upgrade: bool, status: LibStatus):
        """行ボタン: ダウングレードだけ確認し、それ以外は即実行する。"""
        if status == LibStatus.NEWER and QMessageBox.question(
            self, "ダウングレードの確認",
            f"{name} は要件より新しいバージョンが入っています。\n"
            f"{target.spec} の範囲へ戻します。ほかのツールが新しいバージョンを必要としていないか確認してください。\n\n実行しますか？",
        ) != QMessageBox.Yes:
            return
        self._start_install([target], upgrade, confirm=False)

    def install_rows(self, rows: list[tuple[LibraryRow, RowEval]], upgrade: bool):
        targets, skipped = [], []
        for row, ev in rows:
            t = self._target_for(row, ev)
            (targets.append(t) if t else skipped.append(row.name))
        if skipped:
            self._append_log(f"[スキップ] 要件が競合／対象外のため導入できません: {', '.join(skipped)}")
        self._start_install(targets, upgrade)

    def install_all_actions(self):
        if self.result is None:
            return
        self._start_install([ev.target for _, ev in self.result.table.action_specs(self._current_tool_id())], upgrade=False)

    def _merged_targets(self, tool_ids: list[str]) -> tuple[list[InstallTarget], list[str]]:
        """ライブラリ単位で「対象ツールの要件を同時に満たす」指定にまとめる。(導入対象, 競合でスキップした名前)。"""
        targets: list[InstallTarget] = []
        skipped: list[str] = []
        for row in self.result.table.rows:
            evs = [row.evaluate(tid) for tid in tool_ids]
            if not any(ev.needed and ev.status in ACTION_STATUSES for ev in evs):
                if any(ev.needed for ev in evs) and row.conflicts and row.scoped_tool is None:
                    skipped.append(row.name)
                continue
            combined = row.evaluate(None)
            if combined.status == LibStatus.CONFLICT:
                skipped.append(row.name)
            elif combined.target and combined.status in ACTION_STATUSES and target_usable(combined.target):
                targets.append(combined.target)
        return targets, sorted(set(skipped))

    def install_for_tools(self, tool_ids: list[str]):
        """登録したツール・すべてのツールの要対応分をまとめて導入する（同じライブラリは1回だけ）。"""
        if self.result is None:
            return
        targets, skipped = self._merged_targets(tool_ids)
        if skipped:
            self._append_log(f"[スキップ] ツール同士の要件が競合するため、ツールを選んで個別に導入してください: {', '.join(skipped)}")
        if targets:
            self._start_install(targets, upgrade=False)
        else:
            self._append_log("対象のツールは、すべて要件を満たしています。")

    def _start_install(self, targets: list[InstallTarget], upgrade: bool, confirm: bool = True):
        unusable = [t.label() for t in targets if t and not target_usable(t)]
        if unusable:
            self._append_log(f"[スキップ] 専用環境が未作成のため導入できません: {', '.join(unusable)}")
        targets = [t for t in targets if target_usable(t)]
        if not targets:
            QMessageBox.information(self, "対象なし", "導入・更新が必要なライブラリはありません。")
            return
        online = self._allow_online()
        sources = []
        if any(t.ecosystem == "pip" for t in targets):
            sources.append("Python: " + ("共有フォルダの .whl＋PyPI" if online else "共有フォルダの .whl のみ（オフライン）"))
        if any(t.ecosystem == "npm" for t in targets):
            sources.append("Node.js: npm（package.json は変更しません）")
        source = " ／ ".join(sources)
        if confirm:
            downgrades = [row.name for row, ev in self._rows_cache if ev.status == LibStatus.NEWER and ev.target in targets]
            msg = (f"次の {len(targets)} 件を{'要件の範囲内で最新へ更新' if upgrade else '要件どおりに導入'}します。\n\n"
                   + "\n".join(f"  ・{t.label()}" for t in targets) + f"\n\n取得元: {source}（「設定」で変更できます）")
            if downgrades:
                msg += f"\n\n※ 要件より新しいため、要件のバージョンへ戻します（ダウングレード）: {', '.join(downgrades)}"
            if QMessageBox.question(self, "導入の確認", msg) != QMessageBox.Yes:
                return
        n_steps = sum(1 for t in targets if t.ecosystem == "pip") + len({t.cwd for t in targets if t.ecosystem == "npm"})
        self._set_busy(True, n_steps)
        self._append_log(f"{'更新' if upgrade else '導入'}を開始します（{source}）…")
        self._worker = ToolInstallWorker(self.paths, self._target_python_getter(), targets, online, upgrade)
        self._worker.progress.connect(self._on_progress)
        self._worker.finished_ok.connect(self._on_install_finished)
        self._worker.failed.connect(self._on_install_failed)
        self._worker.start()

    def _on_progress(self, text: str):
        self._append_log(text)
        self._progress_done = min(self._progress_done + 1, self.progress.maximum())
        self.progress.setValue(self._progress_done - 1)
        self.progress_label.setText(f"{theme.elide_middle(text, 60)}（{self._progress_done}/{self.progress.maximum()}）")

    def _on_install_finished(self, results):
        ng = [r for r in results if not r.success]
        for r in results:
            self._append_log(f"  [{'OK' if r.success else 'NG'}] {r.name}: {r.message}")
        self._set_busy(False)
        self.rescan()
        if ng:
            self._set_log_visible(True)
            hint = "" if self._allow_online() else \
                "\n\n共有フォルダに該当の .whl が無い場合は、「設定」で PyPI からの取得をONにして再実行してください。"
            QMessageBox.warning(self, "一部失敗", f"{len(ng)} 件の導入に失敗しました（詳細は下のログ）。{hint}")
        else:
            self.progress_label.setText(f"✔ {len(results)} 件完了")

    def _on_install_failed(self, message: str):
        self._set_busy(False)
        self._append_log(f"[エラー] 導入に失敗しました: {message}")
        self._set_log_visible(True)
        QMessageBox.warning(self, "導入失敗", message)

    def _set_busy(self, busy: bool, total: int = 0):
        self._busy = busy
        for w in (self.rescan_btn, self.discover_btn, self.add_tool_btn, self.tool_list, self.right_stack):
            w.setEnabled(not busy)
        self.progress.setVisible(busy)
        if busy:
            self._progress_done = 0
            self.progress.setRange(0, max(total, 1))
            self.progress.setValue(0)
            self.progress_label.setText("準備中…")
            QApplication.setOverrideCursor(Qt.BusyCursor)
        else:
            self.progress_label.setText("")
            QApplication.restoreOverrideCursor()

    # ================================================================== 専用の仮想環境・実行
    def _on_env_apply(self, opts: dict):
        tool = self._tool(self._current_tool_id())
        if tool is None:
            return
        if not opts["use_venv"]:
            tools_registry.update_tool(self.paths, tool.id, env_mode="shared", entry=opts["entry"])
            self._append_log(f"{tool.name}: 共用の環境を使います（作成済みの専用環境は削除していません）")
            self.rescan()
            return
        self.start_env_jobs([(tool.id, str(opts["venv_dir"]), opts["entry"], opts["make_launcher"], opts["rebuild"])],
                            install_ids=[tool.id] if opts["install_after"] else [])

    def create_missing_envs(self):
        """「すべてのツール」から: 専用環境が未作成・壊れているツールの環境をまとめて作る。"""
        jobs = []
        for t in self.result.registry.tools:
            env = self._env(t.id)
            if env is None or env.mode != "venv" or env.status == "ok":
                continue
            entry = t.entry or next(iter(venv_manager.entry_candidates(self._tool_folder(t))), "")
            jobs.append((t.id, str(env.venv_dir), entry, True, env.status == "broken"))
        if jobs:
            self.start_env_jobs(jobs, install_ids=[j[0] for j in jobs])

    def start_env_jobs(self, jobs: list, install_ids: list[str]):
        self._pending_install_ids = install_ids
        self._set_busy(True, len(jobs))
        self._append_log(f"専用環境の作成を開始します（{len(jobs)}件）…")
        self._env_worker = EnvWorker(self.paths, self._target_python_getter(), jobs)
        self._env_worker.progress.connect(self._on_progress)
        self._env_worker.finished_ok.connect(self._on_env_finished)
        self._env_worker.start()

    def _on_env_finished(self, results):
        failed = []
        for tool_id, ok, msgs in results:
            for m in msgs:
                self._append_log(f"  {'[OK]' if ok else '[NG]'} {tool_id}: {m}")
            if not ok:
                failed.append(tool_id)
        self._set_busy(False)
        self.rescan()
        if failed:
            self._set_log_visible(True)
            QMessageBox.warning(self, "専用環境を作成できませんでした", f"{', '.join(failed)} の作成に失敗しました（詳細は下のログ）。")
        ids = [t for t in self._pending_install_ids if t not in failed]
        self._pending_install_ids = []
        if ids:
            self.install_for_tools(ids)

    def run_tool(self, tool_id: str | None):
        tool = self._tool(tool_id)
        env = self._env(tool_id)
        if tool is None or env is None or not self._runnable(tool):
            return
        if self._usable_actions(tool_id) and QMessageBox.question(
            self, "確認", "まだ導入していないライブラリがあります。このまま起動しますか？",
        ) != QMessageBox.Yes:
            return
        try:
            proc = venv_manager.run_tool(self._tool_folder(tool), env.python, tool.entry)
        except OSError as e:
            QMessageBox.warning(self, "起動できませんでした", str(e))
            return
        self._append_log(f"{tool.name} を起動しました（PID {proc.pid}）: {tool.entry}")
        self.progress_label.setText(f"▶ {tool.name} を起動しました")

    # ================================================================== ツール登録
    def add_tool(self, initial_path: str = ""):
        dlg = RegisterToolDialog(self, initial_path=initial_path)
        if dlg.exec() != QDialog.Accepted:
            return
        try:
            entry = tools_registry.register_tool(
                self.paths, dlg.name_edit.text(), Path(dlg.path_edit.text().strip()),
                description=dlg.desc_edit.text(), copy_to_runtime=dlg.copy_check.isChecked(),
            )
        except ToolsRegistryError as e:
            QMessageBox.warning(self, "追加できませんでした", str(e))
            return
        self._append_log(f"ツールを追加しました: {entry.name}（{entry.requirements}）")
        self._selected = entry.id
        self.rescan()

    def remove_tool(self):
        tool_id = self._current_tool_id()
        if tool_id is None:
            return
        name = self.result.table.tool_names.get(tool_id, tool_id)
        if QMessageBox.question(
            self, "登録解除の確認",
            f"「{name}」を一覧から外します（ツールのフォルダ・依存ファイル・専用環境は削除しません）。よろしいですか？",
        ) != QMessageBox.Yes:
            return
        try:
            tools_registry.unregister_tool(self.paths, tool_id)
        except ToolsRegistryError as e:
            QMessageBox.warning(self, "登録解除できませんでした", str(e))
            return
        self._append_log(f"登録を解除しました: {name}")
        self._selected = None
        self.rescan()

    def open_requirements(self, folder: bool = False):
        tool = self._tool(self._current_tool_id())
        if tool is None:
            return
        path = self._tool_folder(tool) if folder else tools_registry.resolve_requirements_path(self.paths, tool)
        if not path.exists():
            QMessageBox.warning(self, "ファイルがありません", f"見つかりません: {path}")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _tool_folder(self, tool) -> Path:
        return tools_registry.tool_folder(self.paths, tool)

    def discover_tools(self):
        from .discovery_dialog import DiscoveryDialog

        initial = self.result.registry.scan_root if self.result else ""
        dlg = DiscoveryDialog(self.paths, self._target_python_getter(), initial_root=initial, parent=self)
        if dlg.exec() != QDialog.Accepted or not dlg.registered_ids:
            return
        self._append_log(f"フォルダから {len(dlg.registered_ids)} 件のツールを登録しました")
        self._selected = ALL_TOOLS
        self.rescan()
        if dlg.env_jobs:
            # 専用環境を作ってから導入する（共用の環境のツールも同じ流れの最後にまとめて導入）
            self.start_env_jobs(dlg.env_jobs, install_ids=dlg.registered_ids if dlg.install_after else [])
        elif dlg.install_after:
            self.install_for_tools(dlg.registered_ids)
