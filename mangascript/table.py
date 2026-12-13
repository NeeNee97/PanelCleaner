"""Script table: model + view. Columns are movable/resizable/hideable; rows can be dragged, moved with
Alt+Up/Down, deleted, and added blank."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6 import QtCore as Qc
from PySide6 import QtGui as Qg
from PySide6 import QtWidgets as Qw

from .model import COLUMNS, COLUMN_KEYS, EDITABLE_KEYS, Line, Page

ROW_MIME = "application/x-mangascript-row"


class LinesModel(Qc.QAbstractTableModel):
    """Shows the lines of one page. `before_change` is called before every edit (used for undo)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.page: Optional[Page] = None
        self.start_number = 1
        self.before_change: Callable[[], None] = lambda: None
        self.changed: Callable[[], None] = lambda: None

    # -- data
    def set_page(self, page: Optional[Page], start_number: int = 1) -> None:
        self.beginResetModel()
        self.page = page
        self.start_number = start_number
        self.endResetModel()

    def set_start_number(self, n: int) -> None:
        if n != self.start_number:
            self.start_number = n
            if self.rowCount():
                self.dataChanged.emit(self.index(0, 0), self.index(self.rowCount() - 1, 0))

    def rowCount(self, parent=Qc.QModelIndex()) -> int:
        return 0 if parent.isValid() or self.page is None else len(self.page.lines)

    def columnCount(self, parent=Qc.QModelIndex()) -> int:
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=Qc.Qt.ItemDataRole.DisplayRole):
        if role == Qc.Qt.ItemDataRole.DisplayRole:
            if orientation == Qc.Qt.Orientation.Horizontal:
                return COLUMNS[section][1]
            return str(section + 1)
        return None

    def numbers(self) -> list[int]:
        """Line numbers shown for this page. Rows without a speaker still count (exported as "?")."""
        return [self.start_number + i for i in range(self.rowCount())]

    def data(self, index, role=Qc.Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or self.page is None:
            return None
        line = self.page.lines[index.row()]
        key = COLUMN_KEYS[index.column()]
        if role in (Qc.Qt.ItemDataRole.DisplayRole, Qc.Qt.ItemDataRole.EditRole):
            if key == "number":
                return self.start_number + index.row()
            return getattr(line, key)
        if role == Qc.Qt.ItemDataRole.TextAlignmentRole and key in ("number", "font"):
            return int(Qc.Qt.AlignmentFlag.AlignCenter)
        if role == Qc.Qt.ItemDataRole.ForegroundRole and key == "number":
            return Qg.QBrush(Qg.QColor(130, 130, 130))
        return None

    def flags(self, index):
        f = Qc.Qt.ItemFlag.ItemIsEnabled | Qc.Qt.ItemFlag.ItemIsSelectable
        if not index.isValid():
            return f | Qc.Qt.ItemFlag.ItemIsDropEnabled
        f |= Qc.Qt.ItemFlag.ItemIsDragEnabled | Qc.Qt.ItemFlag.ItemIsDropEnabled
        if COLUMN_KEYS[index.column()] in EDITABLE_KEYS:
            f |= Qc.Qt.ItemFlag.ItemIsEditable
        return f

    def setData(self, index, value, role=Qc.Qt.ItemDataRole.EditRole) -> bool:
        if role != Qc.Qt.ItemDataRole.EditRole or not index.isValid() or self.page is None:
            return False
        key = COLUMN_KEYS[index.column()]
        if key not in EDITABLE_KEYS:
            return False
        text = "" if value is None else str(value)
        line = self.page.lines[index.row()]
        if getattr(line, key) == text:
            return False
        self.before_change()
        setattr(line, key, text)
        self.dataChanged.emit(index, index)
        self.changed()
        return True

    # -- structure edits
    def insert_line(self, row: int, line: Optional[Line] = None) -> int:
        if self.page is None:
            return -1
        row = max(0, min(row, len(self.page.lines)))
        self.before_change()
        self.beginInsertRows(Qc.QModelIndex(), row, row)
        self.page.lines.insert(row, line or Line())
        self.endInsertRows()
        self._renumber()
        self.changed()
        return row

    def remove_rows(self, rows: list[int]) -> None:
        if self.page is None or not rows:
            return
        self.before_change()
        for r in sorted(set(rows), reverse=True):
            if 0 <= r < len(self.page.lines):
                self.beginRemoveRows(Qc.QModelIndex(), r, r)
                del self.page.lines[r]
                self.endRemoveRows()
        self._renumber()
        self.changed()

    def move_row(self, src: int, dst: int) -> int:
        """Move row `src` so it ends up at index `dst`. Returns the new index."""
        if self.page is None:
            return src
        n = len(self.page.lines)
        dst = max(0, min(dst, n - 1))
        if src == dst or not (0 <= src < n):
            return src
        self.before_change()
        self.beginResetModel()
        line = self.page.lines.pop(src)
        self.page.lines.insert(dst, line)
        self.endResetModel()
        self.changed()
        return dst

    def reorder(self, order: list[int]) -> None:
        """Put the lines in `order` (indices of current lines) first, the rest after, in old order."""
        if self.page is None:
            return
        seen = []
        for i in order:
            if 0 <= i < len(self.page.lines) and i not in seen:
                seen.append(i)
        rest = [i for i in range(len(self.page.lines)) if i not in seen]
        self.before_change()
        self.beginResetModel()
        self.page.lines = [self.page.lines[i] for i in seen + rest]
        self.endResetModel()
        self.changed()

    def _renumber(self) -> None:
        if self.rowCount():
            self.dataChanged.emit(self.index(0, 0), self.index(self.rowCount() - 1, 0))

    # -- drag and drop (rows)
    def supportedDropActions(self):
        return Qc.Qt.DropAction.MoveAction

    def mimeTypes(self):
        return [ROW_MIME]

    def mimeData(self, indexes):
        md = Qc.QMimeData()
        rows = sorted({i.row() for i in indexes})
        md.setData(ROW_MIME, ",".join(map(str, rows)).encode())
        return md

    def dropMimeData(self, data, action, row, column, parent) -> bool:
        if self.page is None or not data.hasFormat(ROW_MIME):
            return False
        rows = [int(x) for x in bytes(data.data(ROW_MIME)).decode().split(",") if x]
        if not rows:
            return False
        target = parent.row() if parent.isValid() else (row if row >= 0 else len(self.page.lines))
        moving = [self.page.lines[r] for r in rows]
        self.before_change()
        self.beginResetModel()
        # insert position counted after removing the moved rows
        shift = sum(1 for r in rows if r < target)
        for r in sorted(rows, reverse=True):
            del self.page.lines[r]
        at = max(0, min(target - shift, len(self.page.lines)))
        self.page.lines[at:at] = moving
        self.endResetModel()
        self.changed()
        return False  # we did the move ourselves; Qt must not delete the source rows


class CellDelegate(Qw.QStyledItemDelegate):
    """One editor for every column: a multi-line editor (Ctrl+Enter = newline), or a one-line editor for
    Speaker/Font. All keyboard handling is routed to the table (Excel-like flow)."""

    def __init__(self, table: "ScriptTable"):
        super().__init__(table)
        self.table = table

    def createEditor(self, parent, option, index):
        key = COLUMN_KEYS[index.column()]
        if key in ("character", "font"):
            ed = Qw.QLineEdit(parent)
            ed.setFrame(False)
            ed.textEdited.connect(lambda _t, e=ed: self.table.speaker_typed(e))
            return ed
        ed = Qw.QPlainTextEdit(parent)
        ed.setFrameShape(Qw.QFrame.Shape.NoFrame)
        return ed

    def setEditorData(self, editor, index):
        text = str(index.data(Qc.Qt.ItemDataRole.EditRole) or "")
        hint = self.table.take_cursor_hint()
        if isinstance(editor, Qw.QLineEdit):
            editor.setText(text)
            editor._prev_len = len(text)
        else:
            editor.setPlainText(text)
        # place the caret after the editor has its final geometry
        Qc.QTimer.singleShot(0, lambda e=editor, h=hint: self.table.place_cursor(e, h))

    def setModelData(self, editor, model, index):
        text = editor.text() if isinstance(editor, Qw.QLineEdit) else editor.toPlainText()
        model.setData(index, text)

    def updateEditorGeometry(self, editor, option, index):
        editor.setGeometry(option.rect)

    def eventFilter(self, obj, ev):
        if ev.type() == Qc.QEvent.Type.KeyPress and self.table.handle_editor_key(obj, ev):
            return True
        return super().eventFilter(obj, ev)


class ScriptTable(Qw.QTableView):
    row_activated = Qc.Signal(int)  # current row changed
    delete_requested = Qc.Signal()
    add_requested = Qc.Signal()

    def __init__(
        self,
        model: LinesModel,
        shorthand_keys: Callable[[], list[str]],
        symbol_map: Callable[[], dict[str, str]] = lambda: {},
        font_keys: Callable[[], list[str]] = lambda: [],
        parent=None,
    ):
        super().__init__(parent)
        self.lines_model = model
        self._shorthand_keys = shorthand_keys
        self._symbol_map = symbol_map
        self._font_keys = font_keys
        self._hint = None  # ("click", QPoint) | "start" | "end" | None
        self.setModel(model)
        self.setSelectionBehavior(Qw.QAbstractItemView.SelectionBehavior.SelectItems)
        self.setSelectionMode(Qw.QAbstractItemView.SelectionMode.SingleSelection)
        self.setWordWrap(True)
        self.setAlternatingRowColors(True)
        self.setDragDropMode(Qw.QAbstractItemView.DragDropMode.NoDragDrop)
        # One click starts typing in the cell; arrow keys move and start typing in the next one.
        self.setEditTriggers(
            Qw.QAbstractItemView.EditTrigger.CurrentChanged
            | Qw.QAbstractItemView.EditTrigger.SelectedClicked
            | Qw.QAbstractItemView.EditTrigger.EditKeyPressed
            | Qw.QAbstractItemView.EditTrigger.AnyKeyPressed
        )
        self.setItemDelegate(CellDelegate(self))

        h = self.horizontalHeader()
        h.setSectionsMovable(True)
        h.setSectionResizeMode(Qw.QHeaderView.ResizeMode.Interactive)
        h.setStretchLastSection(False)
        h.setContextMenuPolicy(Qc.Qt.ContextMenuPolicy.CustomContextMenu)
        h.customContextMenuRequested.connect(self._header_menu)
        for i, (_k, _t, w) in enumerate(COLUMNS):
            self.setColumnWidth(i, w)

        # Rows: drag the row number (left header) to reorder.
        vh = self.verticalHeader()
        vh.setSectionsMovable(True)
        vh.setToolTip("Drag a row number up or down to move the row")
        vh.setSectionResizeMode(Qw.QHeaderView.ResizeMode.ResizeToContents)
        vh.sectionMoved.connect(self._row_header_moved)
        h.sectionResized.connect(lambda *_: self.resizeRowsToContents())
        model.dataChanged.connect(lambda a, b, *_: [self.resizeRowToContents(r) for r in range(a.row(), b.row() + 1)])

        self.setContextMenuPolicy(Qc.Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._row_menu)

    # ------------------------------------------------------------------ caret placement
    def take_cursor_hint(self):
        return self._hint

    def mousePressEvent(self, e: Qg.QMouseEvent) -> None:
        self._hint = ("click", e.globalPosition().toPoint())
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e: Qg.QMouseEvent) -> None:
        super().mouseReleaseEvent(e)
        Qc.QTimer.singleShot(0, self._clear_hint)

    def _clear_hint(self) -> None:
        self._hint = None

    def place_cursor(self, editor, hint) -> None:
        """Caret where the user clicked (end of the text if the click was past it); else start/end."""
        try:
            if isinstance(editor, Qw.QLineEdit):
                if isinstance(hint, tuple):
                    pt = editor.mapFromGlobal(hint[1])
                    width = editor.fontMetrics().horizontalAdvance(editor.text()) + 10
                    if pt.x() > width or not editor.rect().contains(pt):
                        editor.setCursorPosition(len(editor.text()))
                    else:
                        editor.setCursorPosition(editor.cursorPositionAt(pt))
                elif hint == "start":
                    editor.setCursorPosition(0)
                else:
                    editor.setCursorPosition(len(editor.text()))
                editor.deselect()
                return
            cur = editor.textCursor()
            if isinstance(hint, tuple):
                pt = editor.viewport().mapFromGlobal(hint[1])
                c = editor.cursorForPosition(pt)
                rect = editor.cursorRect(c)
                past_text = pt.y() > rect.bottom() + 2 or (pt.x() > rect.right() + 6 and
                                                              (c.atBlockEnd() or c.atEnd()))
                if past_text or not editor.viewport().rect().contains(pt):
                    cur.movePosition(Qg.QTextCursor.MoveOperation.End)
                else:
                    cur = c
            elif hint == "start":
                cur.movePosition(Qg.QTextCursor.MoveOperation.Start)
            else:
                cur.movePosition(Qg.QTextCursor.MoveOperation.End)
            editor.setTextCursor(cur)
        except RuntimeError:
            pass  # editor already closed

    # ------------------------------------------------------------------ Speaker completion
    def speaker_typed(self, ed: Qw.QLineEdit) -> None:
        """Only multi-character shorthands are offered. If exactly one matches what was typed, it is filled
        in (selected), so a single Enter accepts it; Backspace/Delete removes the suggestion."""
        text = ed.text()
        prev = getattr(ed, "_prev_len", 0)
        ed._prev_len = len(text)
        if len(text) <= prev or not text.strip() or ed.hasSelectedText():
            Qw.QToolTip.hideText()
            return
        keys = self._keys_for_column()
        low = text.lower()
        if any(k.lower() == low for k in keys):
            Qw.QToolTip.hideText()
            return
        matches = [k for k in keys if len(k) > 1 and k.lower().startswith(low)]
        if len(matches) == 1:
            m = matches[0]
            ed.setText(text + m[len(text):])
            ed.setSelection(len(m), -(len(m) - len(text)))
            ed._prev_len = len(m)
            Qw.QToolTip.showText(ed.mapToGlobal(Qc.QPoint(0, ed.height())), m, ed)
        elif matches:
            Qw.QToolTip.showText(ed.mapToGlobal(Qc.QPoint(0, ed.height())), "   ·   ".join(matches), ed)
        else:
            Qw.QToolTip.hideText()

    def _keys_for_column(self) -> list[str]:
        col = COLUMN_KEYS[self.currentIndex().column()] if self.currentIndex().isValid() else ""
        if col == "font":
            return self._font_keys()
        if col == "character":
            return self._shorthand_keys()
        return []

    def _finalize_speaker(self, ed: Qw.QLineEdit) -> None:
        """On Enter/Tab: normalise typed code case, or complete a unique longer one (Speaker and Font)."""
        txt = ed.text().strip()
        keys = self._keys_for_column()
        if txt in keys:
            ed.setText(txt)
            return
        same = [k for k in keys if k.lower() == txt.lower()]
        if len(same) == 1:
            ed.setText(same[0])
            return
        matches = [k for k in keys if len(k) > 1 and k.lower().startswith(txt.lower())]
        if txt and len(matches) == 1:
            ed.setText(matches[0])
        else:
            ed.setText(txt)

    # ------------------------------------------------------------------ keyboard flow
    def _editable_visual_cols(self) -> list[int]:
        h = self.horizontalHeader()
        cols = []
        for v in range(h.count()):
            logical = h.logicalIndex(v)
            if not h.isSectionHidden(logical) and COLUMN_KEYS[logical] in EDITABLE_KEYS:
                cols.append(logical)
        return cols

    def navigate(self, editor, dx: int, dy: int, wrap: bool = False) -> None:
        idx = self.currentIndex()
        if not idx.isValid():
            return
        self.commitData(editor)
        self.closeEditor(editor, Qw.QAbstractItemDelegate.EndEditHint.NoHint)
        row, col = idx.row(), idx.column()
        new_row, new_col = row, col
        hint = "end"
        if dy:
            new_row = row + dy
        elif dx:
            cols = self._editable_visual_cols()
            if col in cols:
                i = cols.index(col) + dx
                if 0 <= i < len(cols):
                    new_col = cols[i]
                elif wrap and cols:
                    new_col = cols[0] if dx > 0 else cols[-1]
                    new_row = row + (1 if dx > 0 else -1)
                else:
                    new_col = col
            hint = "start" if dx > 0 else "end"
        if not (0 <= new_row < self.lines_model.rowCount()):
            new_row = row
        self._hint = hint
        new = self.lines_model.index(new_row, new_col)
        if new == idx:
            self.edit(idx)
        else:
            self.setCurrentIndex(new)
            if self.state() != Qw.QAbstractItemView.State.EditingState:
                self.edit(new)

    def handle_editor_key(self, editor, ev: Qg.QKeyEvent) -> bool:
        key, mods = ev.key(), ev.modifiers()
        alt = bool(mods & Qc.Qt.KeyboardModifier.AltModifier)
        ctrl = bool(mods & Qc.Qt.KeyboardModifier.ControlModifier)
        shift = bool(mods & Qc.Qt.KeyboardModifier.ShiftModifier)
        single = isinstance(editor, Qw.QLineEdit)
        K = Qc.Qt.Key

        # Alt+Up/Down moves the row
        if alt and key in (K.Key_Up, K.Key_Down):
            Qc.QTimer.singleShot(0, lambda d=(-1 if key == K.Key_Up else 1): self.move_selected(d))
            return True

        # Symbol shortcuts: Ctrl+<digit>
        ch = chr(ord("0") + key - K.Key_0) if K.Key_0 <= key <= K.Key_9 else None
        if ch and ctrl and not alt:
            sym = self._symbol_map().get(ch)
            if sym:
                editor.insert(sym) if single else editor.insertPlainText(sym)
                return True

        if key in (K.Key_Return, K.Key_Enter):
            if not single and (ctrl or shift or alt):
                editor.insertPlainText("\n")
                return True
            if single and self.currentIndex().column() in (COLUMN_KEYS.index("character"), COLUMN_KEYS.index("font")):
                self._finalize_speaker(editor)
            self.navigate(editor, 0, 1)
            return True
        if key in (K.Key_Tab, K.Key_Backtab):
            if single and self.currentIndex().column() in (COLUMN_KEYS.index("character"), COLUMN_KEYS.index("font")):
                self._finalize_speaker(editor)
            self.navigate(editor, -1 if (key == K.Key_Backtab or shift) else 1, 0, wrap=True)
            return True
        if ctrl or alt or shift:
            return False
        if key in (K.Key_Up, K.Key_Down):
            if not single:
                c = editor.textCursor()
                if not c.movePosition(Qg.QTextCursor.MoveOperation.Up if key == K.Key_Up
                                      else Qg.QTextCursor.MoveOperation.Down):
                    self.navigate(editor, 0, -1 if key == K.Key_Up else 1)
                    return True
                return False  # let the editor move inside its own lines
            self.navigate(editor, 0, -1 if key == K.Key_Up else 1)
            return True
        if key == K.Key_Left:
            at_start = (editor.cursorPosition() == 0 and not editor.hasSelectedText()) if single \
                else (editor.textCursor().atStart() and not editor.textCursor().hasSelection())
            if at_start:
                self.navigate(editor, -1, 0)
                return True
        if key == K.Key_Right:
            at_end = (editor.cursorPosition() == len(editor.text()) and not editor.hasSelectedText()) if single \
                else (editor.textCursor().atEnd() and not editor.textCursor().hasSelection())
            if at_end:
                self.navigate(editor, 1, 0)
                return True
        return False

    def keyPressEvent(self, e: Qg.QKeyEvent) -> None:
        """Keys while no cell editor is open (e.g. right after clicking a box on the page)."""
        K = Qc.Qt.Key
        mods = e.modifiers()
        if mods & Qc.Qt.KeyboardModifier.AltModifier and e.key() in (K.Key_Up, K.Key_Down):
            self.move_selected(-1 if e.key() == K.Key_Up else 1)
            return
        idx = self.currentIndex()
        if idx.isValid() and e.key() in (K.Key_Up, K.Key_Down, K.Key_Left, K.Key_Right) and \
                not (mods & (Qc.Qt.KeyboardModifier.ControlModifier | Qc.Qt.KeyboardModifier.ShiftModifier)):
            self._hint = "end"
            dr = {K.Key_Up: -1, K.Key_Down: 1}.get(e.key(), 0)
            dc = {K.Key_Left: -1, K.Key_Right: 1}.get(e.key(), 0)
            row = max(0, min(self.lines_model.rowCount() - 1, idx.row() + dr))
            col = idx.column()
            if dc:
                cols = self._editable_visual_cols()
                if col in cols and 0 <= cols.index(col) + dc < len(cols):
                    col = cols[cols.index(col) + dc]
            self.setCurrentIndex(self.lines_model.index(row, col))
            return
        if e.key() == Qc.Qt.Key.Key_Insert:
            self.insert_blank(above=False)
            return
        super().keyPressEvent(e)

    def currentChanged(self, current, previous):
        super().currentChanged(current, previous)
        if current.isValid():
            self.row_activated.emit(current.row())

    # ------------------------------------------------------------------ appearance
    def set_text_font(self, font: Qg.QFont) -> None:
        self.setFont(font)
        self.horizontalHeader().setFont(Qg.QFont(font.family(), max(8, font.pointSize() - 1)))
        self.resizeRowsToContents()

    # -- header state (saved by the main window in QSettings)
    def header_state(self) -> bytes:
        return bytes(self.horizontalHeader().saveState())

    def restore_header_state(self, state: bytes) -> None:
        if state:
            self.horizontalHeader().restoreState(Qc.QByteArray(state))

    def _header_menu(self, pos) -> None:
        h = self.horizontalHeader()
        menu = Qw.QMenu(self)
        for logical, (_k, title, _w) in enumerate(COLUMNS):
            act = menu.addAction(title)
            act.setCheckable(True)
            act.setChecked(not h.isSectionHidden(logical))
            act.setData(logical)
        chosen = menu.exec(h.mapToGlobal(pos))
        if chosen is not None:
            logical = chosen.data()
            visible = sum(1 for i in range(len(COLUMNS)) if not h.isSectionHidden(i))
            if h.isSectionHidden(logical):
                h.setSectionHidden(logical, False)
                if h.sectionSize(logical) < 20:
                    h.resizeSection(logical, COLUMNS[logical][2])
            elif visible > 1:
                h.setSectionHidden(logical, True)

    def commit_open_editor(self) -> None:
        """Save whatever is being typed and close the cell editor (so a value set from elsewhere sticks)."""
        idx = self.currentIndex()
        if idx.isValid():
            ed = self.indexWidget(idx)
            if ed is not None:
                self.commitData(ed)
                self.closeEditor(ed, Qw.QAbstractItemDelegate.EndEditHint.NoHint)

    # ------------------------------------------------------------------ rows
    def _row_header_moved(self, logical: int, old_visual: int, new_visual: int) -> None:
        vh = self.verticalHeader()
        vh.blockSignals(True)
        vh.moveSection(new_visual, old_visual)  # undo the visual move; the model does the real one
        vh.blockSignals(False)
        col = max(self.currentIndex().column(), 0)
        new = self.lines_model.move_row(old_visual, new_visual)
        self.setCurrentIndex(self.lines_model.index(new, col))

    def selected_rows(self) -> list[int]:
        rows = sorted({i.row() for i in self.selectionModel().selectedIndexes()})
        if not rows and self.currentIndex().isValid():
            rows = [self.currentIndex().row()]
        return rows

    def _row_menu(self, pos) -> None:
        menu = Qw.QMenu(self)
        menu.addAction("Insert blank row above", lambda: self.insert_blank(above=True))
        menu.addAction("Insert blank row below", lambda: self.insert_blank(above=False))
        menu.addSeparator()
        menu.addAction("Move up (Alt+↑)", lambda: self.move_selected(-1))
        menu.addAction("Move down (Alt+↓)", lambda: self.move_selected(1))
        menu.addSeparator()
        menu.addAction("Delete this row", self.delete_requested.emit)
        menu.exec(self.viewport().mapToGlobal(pos))

    def insert_blank(self, above: bool = False) -> None:
        rows = self.selected_rows()
        if rows:
            at = rows[0] if above else rows[-1] + 1
        else:
            at = self.lines_model.rowCount()
        new = self.lines_model.insert_line(at)
        if new >= 0:
            self._hint = "end"
            self.setCurrentIndex(self.lines_model.index(new, COLUMN_KEYS.index("text")))
            if self.state() != Qw.QAbstractItemView.State.EditingState:
                self.edit(self.currentIndex())

    def move_selected(self, delta: int) -> None:
        rows = self.selected_rows()
        if len(rows) != 1:
            return
        col = max(self.currentIndex().column(), 0)
        new = self.lines_model.move_row(rows[0], rows[0] + delta)
        self._hint = "end"
        self.setCurrentIndex(self.lines_model.index(new, col))
