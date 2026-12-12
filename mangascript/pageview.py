"""Page viewer: wheel zoom (no Ctrl needed), drag-to-pan, boxes with line numbers, box drawing and
click-to-order modes."""

from __future__ import annotations

from typing import Optional

from PySide6 import QtCore as Qc
from PySide6 import QtGui as Qg
from PySide6 import QtWidgets as Qw

Box = tuple[int, int, int, int]

MODE_PAN = 0
MODE_DRAW = 1
MODE_ORDER = 2


class PageView(Qw.QGraphicsView):
    box_clicked = Qc.Signal(int)  # index of the line whose box was clicked (pan mode)
    box_drawn = Qc.Signal(int, int, int, int)  # x1, y1, x2, y2 in image pixels
    order_clicked = Qc.Signal(int)
    order_finish = Qc.Signal()
    order_cancel = Qc.Signal()
    order_back = Qc.Signal()

    MIN_SCALE = 0.03
    MAX_SCALE = 24.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self._scene = Qw.QGraphicsScene(self)
        self.setScene(self._scene)
        self.setBackgroundBrush(Qg.QBrush(Qg.QColor(38, 40, 44)))
        self.setRenderHints(
            Qg.QPainter.RenderHint.Antialiasing | Qg.QPainter.RenderHint.SmoothPixmapTransform
        )
        self.setTransformationAnchor(Qw.QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(Qw.QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setDragMode(Qw.QGraphicsView.DragMode.NoDrag)
        self.setFocusPolicy(Qc.Qt.FocusPolicy.StrongFocus)
        self.setHorizontalScrollBarPolicy(Qc.Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qc.Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        self._pixmap_item: Optional[Qw.QGraphicsPixmapItem] = None
        self._image_size = (0, 0)
        self._overlay: list = []  # box + label items
        self._boxes: list[Optional[Box]] = []
        self._numbers: list[int] = []
        self._selected = -1
        self._marks: dict[int, int] = {}  # line index -> click-order number
        self._mode = MODE_PAN
        self._fit_mode = True

        self._press_pos: Optional[Qc.QPoint] = None
        self._press_scroll = (0, 0)
        self._press_button = Qc.Qt.MouseButton.NoButton
        self._moved = False
        self._draw_start: Optional[Qc.QPointF] = None
        self._draw_item: Optional[Qw.QGraphicsRectItem] = None

    # ------------------------------------------------------------------ image
    def set_image(self, path: str) -> bool:
        self._scene.clear()
        self._overlay = []
        self._pixmap_item = None
        pm = Qg.QPixmap(path)
        if pm.isNull():
            self._image_size = (0, 0)
            self._scene.setSceneRect(Qc.QRectF(0, 0, 10, 10))
            return False
        self._pixmap_item = self._scene.addPixmap(pm)
        self._pixmap_item.setTransformationMode(Qc.Qt.TransformationMode.SmoothTransformation)
        self._image_size = (pm.width(), pm.height())
        self._scene.setSceneRect(Qc.QRectF(-30, -60, pm.width() + 60, pm.height() + 90))
        self.resetTransform()
        self._fit_mode = True
        Qc.QTimer.singleShot(0, self.fit)
        self._rebuild_overlay()
        return True

    def image_size(self) -> tuple[int, int]:
        return self._image_size

    # ------------------------------------------------------------------ boxes
    def set_boxes(self, boxes: list[Optional[Box]], numbers: list[int], selected: int) -> None:
        self._boxes = list(boxes)
        self._numbers = list(numbers)
        self._selected = selected
        self._rebuild_overlay()

    def set_selected(self, index: int, ensure_visible: bool = True) -> None:
        self._selected = index
        self._rebuild_overlay()
        if ensure_visible and 0 <= index < len(self._boxes) and self._boxes[index]:
            x1, y1, x2, y2 = self._boxes[index]
            self.ensureVisible(Qc.QRectF(x1, y1, x2 - x1, y2 - y1), 80, 80)

    def set_marks(self, marks: dict[int, int]) -> None:
        self._marks = dict(marks)
        self._rebuild_overlay()

    def _rebuild_overlay(self) -> None:
        for it in self._overlay:
            self._scene.removeItem(it)
        self._overlay = []
        if self._pixmap_item is None:
            return
        for i, box in enumerate(self._boxes):
            if not box:
                continue
            x1, y1, x2, y2 = box
            selected = i == self._selected
            marked = i in self._marks
            if self._mode == MODE_ORDER:
                color = Qg.QColor(40, 120, 255) if marked else Qg.QColor(150, 150, 150)
            else:
                color = Qg.QColor(255, 150, 0) if selected else Qg.QColor(0, 190, 90)
            pen = Qg.QPen(color)
            pen.setCosmetic(True)
            pen.setWidth(3 if (selected or marked) else 2)
            rect = self._scene.addRect(Qc.QRectF(x1, y1, x2 - x1, y2 - y1), pen)
            if selected and self._mode != MODE_ORDER:
                fill = Qg.QColor(255, 150, 0, 40)
                rect.setBrush(Qg.QBrush(fill))
            self._overlay.append(rect)

            text = str(self._marks[i]) if marked else (
                str(self._numbers[i]) if i < len(self._numbers) else str(i + 1)
            )
            # Number tag sitting OUTSIDE the box (above its top-left corner), bold on a solid background.
            tf = Qg.QFont()
            tf.setBold(True)
            tf.setPointSize(13 if marked else 11)
            tag = Qw.QGraphicsSimpleTextItem(text)
            tag.setFont(tf)
            if marked:
                bg, fg = Qg.QColor(40, 120, 255), Qg.QColor(255, 255, 255)
            elif selected:
                bg, fg = Qg.QColor(255, 150, 0), Qg.QColor(0, 0, 0)
            else:
                bg, fg = Qg.QColor(255, 255, 255, 235), Qg.QColor(0, 0, 0)
            tag.setBrush(Qg.QBrush(fg))
            tag.setPen(Qg.QPen(Qc.Qt.PenStyle.NoPen))
            br = tag.boundingRect()
            plate = Qw.QGraphicsRectItem(0, 0, br.width() + 8, br.height() + 2)
            plate.setBrush(Qg.QBrush(bg))
            plate.setPen(Qg.QPen(Qg.QColor(0, 0, 0, 120)))
            tag.setParentItem(plate)
            tag.setPos(4, 1)
            plate.setFlag(Qw.QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations, True)
            plate.setPos(x1, y1)
            plate.setTransform(Qg.QTransform().translate(0, -(br.height() + 3)))
            plate.setZValue(10)
            self._scene.addItem(plate)
            self._overlay.append(plate)

    def _box_at(self, p: Qc.QPointF) -> int:
        best, best_area = -1, None
        for i, box in enumerate(self._boxes):
            if not box:
                continue
            x1, y1, x2, y2 = box
            if x1 <= p.x() <= x2 and y1 <= p.y() <= y2:
                area = (x2 - x1) * (y2 - y1)
                if best_area is None or area < best_area:
                    best, best_area = i, area
        return best

    # ------------------------------------------------------------------ modes
    def set_mode(self, mode: int) -> None:
        self._mode = mode
        if mode != MODE_ORDER:
            self._marks = {}
        self._rebuild_overlay()
        cursors = {
            MODE_PAN: Qc.Qt.CursorShape.ArrowCursor,
            MODE_DRAW: Qc.Qt.CursorShape.CrossCursor,
            MODE_ORDER: Qc.Qt.CursorShape.PointingHandCursor,
        }
        self.viewport().setCursor(cursors[mode])
        if mode != MODE_PAN:
            self.setFocus()

    def mode(self) -> int:
        return self._mode

    # ------------------------------------------------------------------ zoom
    def fit(self) -> None:
        if self._pixmap_item is None:
            return
        self._fit_mode = True
        self.fitInView(self._scene.sceneRect(), Qc.Qt.AspectRatioMode.KeepAspectRatio)

    def actual_size(self) -> None:
        self._fit_mode = False
        self.resetTransform()

    def zoom(self, factor: float) -> None:
        if self._pixmap_item is None:
            return
        current = self.transform().m11()
        target = min(self.MAX_SCALE, max(self.MIN_SCALE, current * factor))
        f = target / current if current else 1.0
        self.scale(f, f)
        self._fit_mode = False

    def wheelEvent(self, e: Qg.QWheelEvent) -> None:  # plain wheel zooms, no Ctrl needed
        delta = e.angleDelta().y()
        if delta == 0:
            e.ignore()
            return
        self.zoom(1.15 ** (delta / 120.0))
        e.accept()

    def resizeEvent(self, e: Qg.QResizeEvent) -> None:
        super().resizeEvent(e)
        if self._fit_mode:
            self.fit()

    # ------------------------------------------------------------------ mouse / keys
    def mousePressEvent(self, e: Qg.QMouseEvent) -> None:
        self.setFocus()
        btn = e.button()
        if btn == Qc.Qt.MouseButton.MiddleButton or (
            btn == Qc.Qt.MouseButton.LeftButton and self._mode != MODE_DRAW
        ):
            self._press_button = btn
            self._press_pos = e.position().toPoint()
            self._press_scroll = (self.horizontalScrollBar().value(), self.verticalScrollBar().value())
            self._moved = False
            e.accept()
            return
        if btn == Qc.Qt.MouseButton.LeftButton and self._mode == MODE_DRAW and self._pixmap_item:
            self._draw_start = self.mapToScene(e.position().toPoint())
            pen = Qg.QPen(Qg.QColor(255, 60, 60))
            pen.setCosmetic(True)
            pen.setWidth(2)
            self._draw_item = self._scene.addRect(Qc.QRectF(self._draw_start, self._draw_start), pen)
            self._draw_item.setZValue(20)
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e: Qg.QMouseEvent) -> None:
        if self._press_pos is not None:
            d = e.position().toPoint() - self._press_pos
            if self._moved or abs(d.x()) > 3 or abs(d.y()) > 3:
                self._moved = True
                self.viewport().setCursor(Qc.Qt.CursorShape.ClosedHandCursor)
                self.horizontalScrollBar().setValue(self._press_scroll[0] - d.x())
                self.verticalScrollBar().setValue(self._press_scroll[1] - d.y())
            e.accept()
            return
        if self._draw_item is not None and self._draw_start is not None:
            cur = self.mapToScene(e.position().toPoint())
            self._draw_item.setRect(Qc.QRectF(self._draw_start, cur).normalized())
            e.accept()
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e: Qg.QMouseEvent) -> None:
        if self._press_pos is not None:
            was_click = not self._moved and self._press_button == Qc.Qt.MouseButton.LeftButton
            self._press_pos = None
            self._press_button = Qc.Qt.MouseButton.NoButton
            self.set_mode(self._mode) if self._moved else None  # restore the cursor
            if was_click:
                idx = self._box_at(self.mapToScene(e.position().toPoint()))
                if idx >= 0:
                    if self._mode == MODE_ORDER:
                        self.order_clicked.emit(idx)
                    else:
                        self.box_clicked.emit(idx)
                elif self._mode == MODE_ORDER:
                    self.order_finish.emit()  # click on empty space = apply
            e.accept()
            return
        if self._draw_item is not None:
            r = self._draw_item.rect().normalized()
            self._scene.removeItem(self._draw_item)
            self._draw_item = None
            self._draw_start = None
            w, h = self._image_size
            x1, y1 = max(0, int(r.left())), max(0, int(r.top()))
            x2, y2 = min(w, int(r.right())), min(h, int(r.bottom()))
            if x2 - x1 >= 8 and y2 - y1 >= 8:
                self.box_drawn.emit(x1, y1, x2, y2)
            e.accept()
            return
        super().mouseReleaseEvent(e)

    def mouseDoubleClickEvent(self, e: Qg.QMouseEvent) -> None:
        if e.button() == Qc.Qt.MouseButton.MiddleButton:
            self.fit()
            e.accept()
            return
        super().mouseDoubleClickEvent(e)

    def keyPressEvent(self, e: Qg.QKeyEvent) -> None:
        key = e.key()
        if self._mode == MODE_ORDER:
            if key in (Qc.Qt.Key.Key_Return, Qc.Qt.Key.Key_Enter):
                self.order_finish.emit()
                return
            if key == Qc.Qt.Key.Key_Escape:
                self.order_cancel.emit()
                return
            if key == Qc.Qt.Key.Key_Backspace:
                self.order_back.emit()
                return
        elif self._mode == MODE_DRAW and key == Qc.Qt.Key.Key_Escape:
            self.set_mode(MODE_PAN)
            return
        if key == Qc.Qt.Key.Key_F:
            self.fit()
            return
        if key in (Qc.Qt.Key.Key_Plus, Qc.Qt.Key.Key_Equal):
            self.zoom(1.25)
            return
        if key == Qc.Qt.Key.Key_Minus:
            self.zoom(0.8)
            return
        if key == Qc.Qt.Key.Key_1:
            self.actual_size()
            return
        super().keyPressEvent(e)
