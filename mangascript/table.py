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


class SpeakerDelegate(Qw.QStyledItemDelegate):
    """Speaker cell editor with autocomplete from the shorthand list."""

    def __init__(self, keys: Callable[[], list[str]], parent=None):
        super().__init__(parent)
        self._keys = keys

    def createEditor(self, parent, option, index):
        ed = Qw.QLineEdit(parent)
        comp = Qw.QCompleter(self._keys(), ed)
        comp.setCaseSensitivity(Qc.Qt.CaseSensitivity.CaseInsensitive)
        comp.setFilterMode(Qc.Qt.MatchFlag.MatchStartsWith)
        ed.setCompleter(comp)
        return ed


class TextDelegate(Qw.QStyledItemDelegate):
    """Multi-line-capable editor (Ctrl+Enter inserts a newline, Enter commits)."""

    def createEditor(self, parent, option, index):
        ed = Qw.QPlainTextEdit(parent)
        ed.setFrameShape(Qw.QFrame.Shape.NoFrame)
        ed.installEventFilter(self)
        return ed

    def setEditorData(self, editor, index):
        editor.setPlainText(str(index.data(Qc.Qt.ItemDataRole.EditRole) or ""))
        editor.moveCursor(Qg.QTextCursor.MoveOperation.End)

    def setModelData(self, editor, model, index):
        model.setData(index, editor.toPlainText())

    def eventFilter(self, obj, ev):
        if ev.type() == Qc.QEvent.Type.KeyPress and isinstance(obj, Qw.QPlainTextEdit):
            if ev.key() in (Qc.Qt.Key.Key_Return, Qc.Qt.Key.Key_Enter):
                if ev.modifiers() & Qc.Qt.KeyboardModifier.ControlModifier:
                    obj.insertPlainText("\n")
                else:
                    self.commitData.emit(obj)
                    self.closeEditor.emit(obj, Qw.QAbstractItemDelegate.EndEditHint.NoHint)
                return True
        return super().eventFilter(obj, ev)

    def updateEditorGeometry(self, editor, option, index):
        editor.setGeometry(option.rect)


class ScriptTable(Qw.QTableView):
    row_activated = Qc.Signal(int)  # current row changed
    delete_requested = Qc.Signal()
    add_requested = Qc.Signal()

    def __init__(self, model: LinesModel, shorthand_keys: Callable[[], list[str]], parent=None):
        super().__init__(parent)
        self.lines_model = model
        self.setModel(model)
        self.setSelectionBehavior(Qw.QAbstractItemView.SelectionBehavior.SelectItems)
        self.setSelectionMode(Qw.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setWordWrap(True)
        self.setAlternatingRowColors(True)
        self.setDragDropMode(Qw.QAbstractItemView.DragDropMode.InternalMove)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDefaultDropAction(Qc.Qt.DropAction.MoveAction)
        self.setEditTriggers(
            Qw.QAbstractItemView.EditTrigger.DoubleClicked
            | Qw.QAbstractItemView.EditTrigger.EditKeyPressed
            | Qw.QAbstractItemView.EditTrigger.AnyKeyPressed
        )
        self.setItemDelegate(TextDelegate(self))
        self.setItemDelegateForColumn(COLUMN_KEYS.index("character"), SpeakerDelegate(shorthand_keys, self))

        h = self.horizontalHeader()
        h.setSectionsMovable(True)
        h.setSectionResizeMode(Qw.QHeaderView.ResizeMode.Interactive)
        h.setStretchLastSection(False)
        h.setContextMenuPolicy(Qc.Qt.ContextMenuPolicy.CustomContextMenu)
        h.customContextMenuRequested.connect(self._header_menu)
        for i, (_k, _t, w) in enumerate(COLUMNS):
            self.setColumnWidth(i, w)
        # Row height follows wrapped text; the user can also drag row borders.
        self.verticalHeader().setSectionResizeMode(Qw.QHeaderView.ResizeMode.ResizeToContents)
        self.horizontalHeader().sectionResized.connect(lambda *_: self.resizeRowsToContents())

        self.setContextMenuPolicy(Qc.Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._row_menu)

    def currentChanged(self, current, previous):
        super().currentChanged(current, previous)
        if current.isValid():
            self.row_activated.emit(current.row())

    # -- appearance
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

    # -- row operations
    def selected_rows(self) -> list[int]:
        return sorted({i.row() for i in self.selectionModel().selectedIndexes()})

    def _row_menu(self, pos) -> None:
        menu = Qw.QMenu(self)
        menu.addAction("Insert blank row above", lambda: self.insert_blank(above=True))
        menu.addAction("Insert blank row below", lambda: self.insert_blank(above=False))
        menu.addSeparator()
        menu.addAction("Move up (Alt+↑)", lambda: self.move_selected(-1))
        menu.addAction("Move down (Alt+↓)", lambda: self.move_selected(1))
        menu.addSeparator()
        menu.addAction("Delete row(s) (Del on row header)", self.delete_requested.emit)
        menu.exec(self.viewport().mapToGlobal(pos))

    def insert_blank(self, above: bool = False) -> None:
        rows = self.selected_rows()
        if rows:
            at = rows[0] if above else rows[-1] + 1
        else:
            at = self.lines_model.rowCount()
        new = self.lines_model.insert_line(at)
        if new >= 0:
            self.setCurrentIndex(self.lines_model.index(new, COLUMN_KEYS.index("text")))
            self.edit(self.currentIndex())

    def move_selected(self, delta: int) -> None:
        rows = self.selected_rows()
        if len(rows) != 1:
            return
        col = self.currentIndex().column()
        new = self.lines_model.move_row(rows[0], rows[0] + delta)
        self.setCurrentIndex(self.lines_model.index(new, max(col, 0)))

    def keyPressEvent(self, e: Qg.QKeyEvent) -> None:
        mods = e.modifiers()
        if mods & Qc.Qt.KeyboardModifier.AltModifier:
            if e.key() == Qc.Qt.Key.Key_Up:
                self.move_selected(-1)
                return
            if e.key() == Qc.Qt.Key.Key_Down:
                self.move_selected(1)
                return
        if e.key() == Qc.Qt.Key.Key_Delete and not self.state() == Qw.QAbstractItemView.State.EditingState:
            idx = self.selectionModel().selectedIndexes()
            # Del clears the selected cells' text; whole rows are deleted via the context menu / toolbar.
            if idx and all(COLUMN_KEYS[i.column()] in EDITABLE_KEYS for i in idx):
                for i in idx:
                    self.lines_model.setData(i, "")
                return
        if e.key() == Qc.Qt.Key.Key_Insert:
            self.insert_blank(above=False)
            return
        super().keyPressEvent(e)
