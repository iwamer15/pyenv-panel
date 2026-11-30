"""フローチャートの描画（Qt標準のQGraphicsViewで描くので、ネットにつながらない社用PCでも表示できる）。

  - FlowChartView.show_flow(): 処理の流れ。起動 → 呼び出す関数を上から順に並べ、
    自作関数の中身（さらに呼んでいる関数）は右側に段を下げて展開する
  - FlowChartView.show_modules(): モジュール構成。左: 起動ファイル / 中: 自作モジュール / 右: 外部ライブラリ
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QGraphicsScene, QGraphicsSimpleTextItem, QGraphicsView

from ..py_analyzer import Analysis, FlowStep

NODE_W, NODE_H = 230, 44
V_GAP, H_INDENT = 22, 260

STYLE = {  # (塗り, 枠, 文字)
    "start": ("#1e293b", "#1e293b", "#ffffff"),
    "local": ("#eff6ff", "#2563eb", "#0f172a"),
    "lib": ("#fff7ed", "#ea580c", "#0f172a"),
    "lib_missing": ("#fee2e2", "#dc2626", "#0f172a"),
    "other": ("#f8fafc", "#cbd5e1", "#475569"),
    "module": ("#ffffff", "#64748b", "#0f172a"),
    "entry": ("#dbeafe", "#1d4ed8", "#0f172a"),
}


class FlowChartView(QGraphicsView):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self.setRenderHint(QPainter.Antialiasing)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setBackgroundBrush(QBrush(QColor("#f8fafc")))
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self._font = QFont()
        self._font.setPointSize(10)

    # ------------------------------------------------------------------ 拡大縮小
    def wheelEvent(self, event):
        if event.modifiers() & Qt.ControlModifier:
            factor = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
            self.scale(factor, factor)
        else:
            super().wheelEvent(event)

    def zoom(self, factor: float):
        self.scale(factor, factor)

    def fit(self, min_scale: float = 0.8):
        """全体が収まるように縮小する。ただし文字が読めなくなるほどは縮めず、はみ出す分はスクロールで見る。"""
        self.resetTransform()
        rect = self.scene().itemsBoundingRect()
        vw, vh = max(self.viewport().width(), 1), max(self.viewport().height(), 1)
        scale = min(vw / max(rect.width(), 1), vh / max(rect.height(), 1), 1.0)
        scale = max(scale, min_scale)
        self.scale(scale, scale)
        self.ensureVisible(QRectF(rect.left(), rect.top(), 1, 1))

    # ------------------------------------------------------------------ 部品
    def _box(self, x: float, y: float, text: str, style: str, sub: str = "", w: float = NODE_W, tip: str = "",
             rounded: float = 8) -> QRectF:
        fill, border, fg = STYLE[style]
        rect = QRectF(x, y, w, NODE_H)
        path = QPainterPath()
        path.addRoundedRect(rect, NODE_H / 2 if style == "start" else rounded, NODE_H / 2 if style == "start" else rounded)
        item = self.scene().addPath(path, QPen(QColor(border), 1.6), QBrush(QColor(fill)))
        item.setToolTip(tip or text)
        label = QGraphicsSimpleTextItem(self._elide(text, w - 16))
        label.setFont(self._font)
        label.setBrush(QBrush(QColor(fg)))
        lh = label.boundingRect().height()
        if sub:
            small = QFont(self._font)
            small.setPointSize(8)
            sub_item = QGraphicsSimpleTextItem(self._elide(sub, w - 16))
            sub_item.setFont(small)
            sub_item.setBrush(QBrush(QColor(border)))
            sh = sub_item.boundingRect().height()
            top = y + (NODE_H - lh - sh) / 2
            label.setPos(x + 8, top)
            sub_item.setPos(x + 8, top + lh)
            self.scene().addItem(sub_item)
        else:
            label.setPos(x + 8, y + (NODE_H - lh) / 2)
        self.scene().addItem(label)
        return rect

    def _elide(self, text: str, width: float) -> str:
        from PySide6.QtGui import QFontMetrics

        return QFontMetrics(self._font).elidedText(text, Qt.ElideRight, int(width))

    def _arrow(self, p1: QPointF, p2: QPointF, color: str = "#94a3b8", dashed: bool = False, elbow: bool = False):
        pen = QPen(QColor(color), 1.4)
        if dashed:
            pen.setStyle(Qt.DashLine)
        path = QPainterPath(p1)
        if elbow:   # 縦に下りてから横へ（展開の線）
            path.lineTo(p1.x(), p2.y())
        path.lineTo(p2)
        self.scene().addPath(path, pen)
        # 矢じり
        end = p2
        prev = QPointF(p1.x(), p2.y()) if elbow else p1
        dx, dy = end.x() - prev.x(), end.y() - prev.y()
        length = max((dx * dx + dy * dy) ** 0.5, 1)
        ux, uy = dx / length, dy / length
        size = 7
        left = QPointF(end.x() - ux * size - uy * size * 0.5, end.y() - uy * size + ux * size * 0.5)
        right = QPointF(end.x() - ux * size + uy * size * 0.5, end.y() - uy * size - ux * size * 0.5)
        self.scene().addPolygon(QPolygonF([end, left, right]), QPen(QColor(color)), QBrush(QColor(color)))

    def _message(self, text: str):
        self.scene().clear()
        item = self.scene().addText(text)
        item.setDefaultTextColor(QColor("#64748b"))

    # ------------------------------------------------------------------ 処理の流れ
    def show_flow(self, flow: FlowStep | None, missing_libs: set[str] | None = None):
        self.scene().clear()
        self.resetTransform()
        if flow is None:
            self._message("起点になるファイル（if __name__ == \"__main__\" を持つファイル等）が見つかりませんでした")
            return
        missing = {m.lower() for m in (missing_libs or set())}

        def style_of(step: FlowStep) -> str:
            if step.kind == "lib":
                return "lib_missing" if step.lib.lower() in missing else "lib"
            return step.kind

        def sub_of(step: FlowStep) -> str:
            if step.kind == "lib":
                return f"外部ライブラリ: {step.lib}" + ("（未インストール）" if step.lib.lower() in missing else "")
            if step.kind == "local":
                return step.file
            return ""

        def place(steps: list[FlowStep], x: float, y: float) -> float:
            """steps を縦に並べ、使った高さの下端を返す。"""
            prev_rect: QRectF | None = None
            for step in steps:
                rect = self._box(x, y, step.label, style_of(step), sub_of(step),
                                 tip=f"{step.label}\n{sub_of(step)}".strip())
                if prev_rect is not None:
                    self._arrow(QPointF(prev_rect.center().x(), prev_rect.bottom()), QPointF(rect.center().x(), rect.top()))
                bottom = y + NODE_H
                if step.children:
                    child_bottom = place(step.children, x + H_INDENT, y + NODE_H + V_GAP)
                    # 親の下から子の先頭へ点線で展開
                    first_child_y = y + NODE_H + V_GAP + NODE_H / 2
                    self._arrow(QPointF(x + 24, rect.bottom()), QPointF(x + H_INDENT, first_child_y),
                                color="#2563eb", dashed=True, elbow=True)
                    bottom = child_bottom
                prev_rect = QRectF(rect.x(), rect.y(), rect.width(), bottom - rect.y()) if step.children else rect
                if step.children:
                    # 次の兄弟への矢印は、展開した子の下端から出す
                    prev_rect = QRectF(rect.x(), bottom - NODE_H, rect.width(), NODE_H)
                y = bottom + V_GAP
            return y - V_GAP

        start_rect = self._box(0, 0, flow.label, "start")
        if flow.children:
            place(flow.children, 0, NODE_H + V_GAP)
            self._arrow(QPointF(start_rect.center().x(), start_rect.bottom()),
                        QPointF(start_rect.center().x(), NODE_H + V_GAP))
        else:
            self._box(0, NODE_H + V_GAP, "起動時に実行される処理が見つかりませんでした", "other", w=NODE_W + 80)
        self._legend(missing_libs is not None)
        self.setSceneRect(self.scene().itemsBoundingRect().adjusted(-20, -20, 20, 20))

    def _legend(self, with_missing: bool):
        rect = self.scene().itemsBoundingRect()
        x, y = rect.right() + 40, rect.top()
        items = [("start", "起動"), ("local", "自作の関数（右に中身を展開）"), ("lib", "外部ライブラリの呼び出し"),
                 ("other", "その他の呼び出し")]
        if with_missing:
            items.insert(3, ("lib_missing", "未インストールのライブラリ"))
        for style, text in items:
            fill, border, _ = STYLE[style]
            self.scene().addRect(QRectF(x, y, 14, 14), QPen(QColor(border)), QBrush(QColor(fill)))
            t = self.scene().addSimpleText(text)
            t.setFont(self._font)
            t.setPos(x + 20, y - 2)
            y += 22

    # ------------------------------------------------------------------ モジュール構成
    def show_modules(self, analysis: Analysis, missing_libs: set[str] | None = None):
        self.scene().clear()
        self.resetTransform()
        if not analysis.files:
            self._message("Pythonのソースファイルがありません")
            return
        missing = {m.lower() for m in (missing_libs or set())}
        entries = [f for f in analysis.files if f in analysis.entry_files]
        others = [f for f in analysis.files if f not in entries]
        libs = [c for c in analysis.libs]

        col_x = [0, NODE_W + 120, 2 * (NODE_W + 120)]
        positions: dict[str, QRectF] = {}
        headers = ["起動ファイル", "自作モジュール", "外部ライブラリ"]
        for i, h in enumerate(headers):
            t = self.scene().addSimpleText(h)
            bold = QFont(self._font)
            bold.setBold(True)
            t.setFont(bold)
            t.setBrush(QBrush(QColor("#475569")))
            t.setPos(col_x[i], -30)

        for i, f in enumerate(entries):
            positions[f.module] = self._box(col_x[0], i * (NODE_H + 14), f.rel, "entry", tip=f.rel)
        for i, f in enumerate(others):
            positions[f.module] = self._box(col_x[1], i * (NODE_H + 14), f.rel, "module", tip=f.rel)
        for i, c in enumerate(libs):
            style = "lib_missing" if (c.dist.lower() in missing or not c.installable) else "lib"
            sub = "pipで導入不可" if not c.installable else (c.version or "未インストール")
            positions["lib:" + c.dist] = self._box(col_x[2], i * (NODE_H + 14), c.dist, style, sub,
                                                    tip=f"{c.dist}（import {c.import_name}）\n使用: {', '.join(c.files)}")

        for f in analysis.files:
            src = positions.get(f.module)
            if src is None:
                continue
            for mod in sorted(f.local_imports):
                target = analysis.file_by_module(mod)
                dst = positions.get(target.module) if target else None
                if dst is not None and dst is not src:
                    self._edge(src, dst, "#64748b")
            for c in libs:
                if f.rel in c.files:
                    self._edge(src, positions["lib:" + c.dist], "#ea580c", dashed=True)
        self.setSceneRect(self.scene().itemsBoundingRect().adjusted(-20, -40, 20, 20))

    def _edge(self, a: QRectF, b: QRectF, color: str, dashed: bool = False):
        if b.left() > a.right():
            p1, p2 = QPointF(a.right(), a.center().y()), QPointF(b.left(), b.center().y())
        elif b.right() < a.left():
            p1, p2 = QPointF(a.left(), a.center().y()), QPointF(b.right(), b.center().y())
        else:   # 同じ列の中: 右側に回り込む
            p1, p2 = QPointF(a.right(), a.center().y()), QPointF(b.right(), b.center().y())
            pen = QPen(QColor(color), 1.2)
            if dashed:
                pen.setStyle(Qt.DashLine)
            path = QPainterPath(p1)
            bulge = 40 + abs(b.center().y() - a.center().y()) * 0.15
            path.cubicTo(p1 + QPointF(bulge, 0), p2 + QPointF(bulge, 0), p2)
            self.scene().addPath(path, pen)
            return
        pen = QPen(QColor(color), 1.2)
        if dashed:
            pen.setStyle(Qt.DashLine)
        path = QPainterPath(p1)
        mid = (p1.x() + p2.x()) / 2
        path.cubicTo(QPointF(mid, p1.y()), QPointF(mid, p2.y()), p2)
        self.scene().addPath(path, pen)
