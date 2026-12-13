"""MangaScript main window."""

from __future__ import annotations

import copy
import re
import sys
import traceback
from pathlib import Path
from typing import Optional

from PySide6 import QtCore as Qc
from PySide6 import QtGui as Qg
from PySide6 import QtWidgets as Qw

from . import __version__
from .engine import Cancelled, OcrEngine
from .export import save_csv, save_xlsx, typeset_lines
from .model import COLUMN_KEYS, Line, Page, Project
from .pageview import MODE_DRAW, MODE_ORDER, MODE_PAN, PageView
from .table import LinesModel, ScriptTable

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".psd"}


def natural_key(p) -> list:
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", Path(p).name)]


def app_data_dir() -> Path:
    import os

    env = os.environ.get("MANGASCRIPT_HOME")
    if env:
        return Path(env)
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent / "data"
    return Path.cwd() / "mangascript_data"


_ORIG_STYLE: Optional[str] = None


def apply_theme(mode: str) -> None:
    """mode: 'system' (leave Qt/Windows alone), 'light' or 'dark'."""
    global _ORIG_STYLE
    app = Qw.QApplication.instance()
    if app is None:
        return
    if _ORIG_STYLE is None:
        _ORIG_STYLE = app.style().objectName()
    if mode == "system":
        app.setStyle(_ORIG_STYLE)
        app.setPalette(app.style().standardPalette())
        return
    app.setStyle("Fusion")
    if mode == "light":
        app.setPalette(app.style().standardPalette())
        return
    P, C, G = Qg.QPalette, Qg.QColor, Qg.QPalette.ColorGroup
    pal = Qg.QPalette()
    role = {
        P.ColorRole.Window: C(45, 45, 48), P.ColorRole.WindowText: C(230, 230, 230),
        P.ColorRole.Base: C(30, 30, 32), P.ColorRole.AlternateBase: C(40, 40, 44),
        P.ColorRole.Text: C(230, 230, 230), P.ColorRole.Button: C(58, 58, 62),
        P.ColorRole.ButtonText: C(230, 230, 230), P.ColorRole.ToolTipBase: C(60, 60, 64),
        P.ColorRole.ToolTipText: C(235, 235, 235), P.ColorRole.Highlight: C(42, 130, 218),
        P.ColorRole.HighlightedText: C(255, 255, 255), P.ColorRole.Link: C(90, 160, 255),
        P.ColorRole.BrightText: C(255, 90, 90), P.ColorRole.PlaceholderText: C(140, 140, 145),
        P.ColorRole.Light: C(80, 80, 85), P.ColorRole.Midlight: C(65, 65, 70),
        P.ColorRole.Mid: C(50, 50, 54), P.ColorRole.Dark: C(25, 25, 27), P.ColorRole.Shadow: C(0, 0, 0),
    }
    for r, c in role.items():
        pal.setColor(r, c)
    for r in (P.ColorRole.WindowText, P.ColorRole.Text, P.ColorRole.ButtonText):
        pal.setColor(G.Disabled, r, C(120, 120, 125))
    app.setPalette(pal)


class OcrWorker(Qc.QThread):
    progress = Qc.Signal(str, int, int)
    finished_ok = Qc.Signal(object)
    failed = Qc.Signal(str)

    def __init__(self, engine: OcrEngine, paths: list[str], order: str):
        super().__init__()
        self.engine, self.paths, self.order = engine, paths, order
        self._cancel = False

    def cancel(self) -> None:
        self._cancel = True

    def run(self) -> None:
        try:
            res = self.engine.process(
                [Path(p) for p in self.paths],
                self.order,
                progress=lambda m, i, n: self.progress.emit(m, i, n),
                should_cancel=lambda: self._cancel,
            )
            self.finished_ok.emit(res)
        except Cancelled:
            self.failed.emit("")
        except Exception:
            self.failed.emit(traceback.format_exc())


class SettingsDialog(Qw.QDialog):
    def __init__(self, project: Project, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Project settings")
        form = Qw.QFormLayout(self)
        self.prefix = Qw.QLineEdit(project.prefix)
        self.prefix.setMaximumWidth(80)
        form.addRow("Typeset prefix (before font code):", self.prefix)
        self.order = Qw.QComboBox()
        self.order.addItem("Manga (right to left)", "manga")
        self.order.addItem("Comic (left to right)", "comic")
        self.order.addItem("Auto", "auto")
        self.order.setCurrentIndex(max(0, self.order.findData(project.reading_order)))
        form.addRow("OCR reading order:", self.order)
        bb = Qw.QDialogButtonBox(Qw.QDialogButtonBox.StandardButton.Ok | Qw.QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        form.addRow(bb)


SHORTHAND_HELP = (
    "One per line, e.g.  S: Kusagakure Satoko = Kunoichi\n"
    "Text before the first ':' is what goes in the Speaker column. One-letter codes are just typed;\n"
    "longer ones (e.g.  4-koma title: ...) are completed as you type, and Enter accepts.\n"
    "These lines are written to the top of the exported sheet.")
SYMBOL_HELP = (
    "One per line:  key: text   e.g.  1: ♥\n"
    "While editing a cell, Ctrl+key inserts the text at the cursor.\n"
    "Keys are the digits 0-9.")
FONT_HELP = (
    "Typesetting font codes, one per line, e.g.  o: Wild Words  or  b: Bold shout\n"
    "Text before the first ':' is what goes in the Font column (and in the Typeset column).\n"
    "One-letter codes are just typed; longer ones are completed as you type and Enter accepts.\n"
    "They are also listed in the Quick set window.")


class ShorthandDialog(Qw.QDialog):
    def __init__(self, text: str, font: Qg.QFont, parent=None, title="Character shorthands",
                 help_text: str = SHORTHAND_HELP):
        super().__init__(parent)
        self.setWindowTitle(title)
        lay = Qw.QVBoxLayout(self)
        lay.addWidget(Qw.QLabel(help_text))
        self.edit = Qw.QPlainTextEdit(text)
        self.edit.setFont(font)
        lay.addWidget(self.edit)
        bb = Qw.QDialogButtonBox(Qw.QDialogButtonBox.StandardButton.Ok | Qw.QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.resize(560, 360)


class QuickSetPanel(Qw.QDialog):
    """Floating panel: speakers on the left, fonts on the right. Clicking a line sets that value."""

    picked = Qc.Signal(str, str)  # column key, value
    skip = Qc.Signal()  # "next row" without filling both
    closed = Qc.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Quick set")
        self.setWindowFlags(Qc.Qt.WindowType.Tool | Qc.Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qc.Qt.WidgetAttribute.WA_ShowWithoutActivating)
        lay = Qw.QVBoxLayout(self)
        cols = Qw.QHBoxLayout()
        self.speakers = Qw.QListWidget()
        self.fonts = Qw.QListWidget()
        for title, lst, key in (("Speaker", self.speakers, "character"), ("Font", self.fonts, "font")):
            box = Qw.QVBoxLayout()
            lab = Qw.QLabel(f"<b>{title}</b>")
            box.addWidget(lab)
            box.addWidget(lst)
            cols.addLayout(box)
            lst.itemClicked.connect(lambda it, k=key: self.picked.emit(k, it.data(Qc.Qt.ItemDataRole.UserRole)))
            lst.setFocusPolicy(Qc.Qt.FocusPolicy.NoFocus)
        lay.addLayout(cols)
        self.skip_btn = Qw.QPushButton("Next row ↓  (skip, fill the rest by hand later)")
        self.skip_btn.setFocusPolicy(Qc.Qt.FocusPolicy.NoFocus)
        self.skip_btn.clicked.connect(self.skip.emit)
        lay.addWidget(self.skip_btn)
        hint = Qw.QLabel("Moves down by itself once both Speaker and Font of the row are filled.")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.resize(520, 380)

    @staticmethod
    def _fill(lst: Qw.QListWidget, text: str) -> None:
        lst.clear()
        for raw in text.splitlines():
            raw = raw.strip()
            if not raw:
                continue
            key = raw.split(":", 1)[0].strip()
            rest = raw.split(":", 1)[1].strip() if ":" in raw else ""
            if not key:
                continue
            item = Qw.QListWidgetItem(f"{key}   {rest}" if rest else key)
            item.setData(Qc.Qt.ItemDataRole.UserRole, key)
            lst.addItem(item)

    def fill(self, shorthands: str, fonts: str) -> None:
        self._fill(self.speakers, shorthands)
        self._fill(self.fonts, fonts)

    def hideEvent(self, e) -> None:
        super().hideEvent(e)
        self.closed.emit()


class MainWindow(Qw.QMainWindow):
    def __init__(self, data_dir: Optional[Path] = None):
        super().__init__()
        self.setWindowTitle(f"MangaScript {__version__}")
        self.resize(1500, 900)
        self.data_dir = Path(data_dir) if data_dir else app_data_dir()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.engine = OcrEngine(self.data_dir)
        self.settings = Qc.QSettings("MangaScript", "MangaScript")

        self.project = Project()
        self.page_index = -1
        self.dirty = False
        self.undo_stack: list[list] = []
        self.redo_stack: list[list] = []
        self.worker: Optional[OcrWorker] = None
        self._order_list: list[int] = []
        self.quick: Optional[QuickSetPanel] = None

        # ---- widgets
        self.model = LinesModel(self)
        self.model.before_change = self._push_undo
        self.model.changed = self._on_changed
        self.table = ScriptTable(self.model, lambda: self.project.shorthand_keys(),
                                 lambda: self.project.symbol_map(),
                                 lambda: self.project.font_keys())
        self.view = PageView()
        self.page_list = Qw.QListWidget()
        self.page_list.setMinimumWidth(110)
        self.page_list.currentRowChanged.connect(self.select_page)

        right = Qw.QSplitter(Qc.Qt.Orientation.Vertical)
        right.addWidget(self.view)
        right.addWidget(self.table)
        right.setSizes([480, 380])
        self.splitter = Qw.QSplitter()
        self.splitter.addWidget(self.page_list)
        self.splitter.addWidget(right)
        self.splitter.setSizes([160, 1300])
        self.setCentralWidget(self.splitter)
        self.right_split = right

        self.status = self.statusBar()
        self.count_label = Qw.QLabel()
        self.status.addPermanentWidget(self.count_label)

        self._build_actions()
        self._restore_settings()

        self.table.row_activated.connect(self._row_selected)
        self.table.delete_requested.connect(self.delete_rows)
        self.view.box_clicked.connect(self._box_clicked)
        self.view.box_drawn.connect(self._box_drawn)
        self.view.order_clicked.connect(self._order_clicked)
        self.view.order_finish.connect(self.finish_order)
        self.view.order_cancel.connect(self.cancel_order)
        self.view.order_back.connect(self._order_back)

        self.autosave = Qc.QTimer(self)
        self.autosave.timeout.connect(self._autosave)
        self.autosave.start(30000)
        self.refresh_all()

    # ------------------------------------------------------------------ actions
    def _act(self, text, slot, shortcut=None, tip=None, checkable=False) -> Qg.QAction:
        a = Qg.QAction(text, self)
        a.triggered.connect(slot)
        if shortcut:
            a.setShortcut(Qg.QKeySequence(shortcut))
        if tip:
            a.setToolTip(tip)
            a.setStatusTip(tip)
        a.setCheckable(checkable)
        return a

    def _build_actions(self) -> None:
        self.a_open_imgs = self._act("Add pages…", self.add_pages, "Ctrl+O", "Add image files and run OCR on them")
        self.a_open_dir = self._act("Add folder…", self.add_folder, None, "Add every image of a folder and run OCR")
        self.a_load = self._act("Open project…", self.open_project, "Ctrl+Shift+O")
        self.a_save = self._act("Save", self.save_project, "Ctrl+S")
        self.a_save_as = self._act("Save as…", self.save_project_as, "Ctrl+Shift+S")
        self.a_xlsx = self._act("Export Excel…", self.export_xlsx, "Ctrl+E")
        self.a_csv = self._act("Export CSV…", self.export_csv)
        self.a_copy = self._act("Copy typeset text (this page)", self.copy_typeset, "Ctrl+Shift+C")
        self.a_undo = self._act("Undo", self.undo, "Ctrl+Z")
        self.a_redo = self._act("Redo", self.redo, "Ctrl+Y")
        self.a_add = self._act("Add blank row", lambda: self.table.insert_blank(False), "Ctrl+N",
                               "Insert an empty row below the selected one")
        self.a_del = self._act("Delete row(s)", self.delete_rows, None, "Delete the selected rows")
        self.a_draw = self._act("Draw box to OCR", self.toggle_draw, "Ctrl+B",
                                "Drag a rectangle on the page to OCR it and add a row", True)
        self.a_order = self._act("Click to order", self.toggle_order, "Ctrl+R",
                                 "Click bubbles in the order you want; Enter applies, Esc cancels", True)
        self.a_fit = self._act("Fit page", self.view.fit, "F")
        self.a_font = self._act("Text font…", self.choose_font)
        self.a_short = self._act("Character shorthands…", self.edit_shorthands)
        self.a_symbols = self._act("Symbol shortcuts (Ctrl+digit)…", self.edit_symbols)
        self.a_fonts = self._act("Typesetting fonts…", self.edit_fonts)
        self.a_quick = self._act("Quick set…", self.toggle_quick, "F2",
                                 "Floating list of speakers and fonts: click one to set it on the current row, then move down", True)
        self.a_set = self._act("Project settings…", self.edit_settings)
        self.a_rerun = self._act("Re-run OCR on this page", self.rerun_page, None,
                                 "Replace this page's rows with a fresh OCR result")
        self.a_del_page = self._act("Remove this page", self.remove_page)

        m = self.menuBar()
        f = m.addMenu("&File")
        for a in (self.a_open_imgs, self.a_open_dir, None, self.a_load, self.a_save, self.a_save_as, None,
                  self.a_xlsx, self.a_csv, self.a_copy):
            f.addSeparator() if a is None else f.addAction(a)
        e = m.addMenu("&Edit")
        for a in (self.a_undo, self.a_redo, None, self.a_add, self.a_del, None, self.a_draw, self.a_order, None,
                  self.a_rerun, self.a_del_page):
            e.addSeparator() if a is None else e.addAction(a)
        v = m.addMenu("&View")
        for a in (self.a_fit, self.a_font):
            v.addAction(a)
        theme = v.addMenu("Theme")
        group = Qg.QActionGroup(self)
        self.theme_actions = {}
        for key, label in (("system", "Follow Windows"), ("light", "Light"), ("dark", "Dark")):
            act = Qg.QAction(label, self, checkable=True)
            act.triggered.connect(lambda _c=False, k=key: self.set_theme(k))
            group.addAction(act)
            theme.addAction(act)
            self.theme_actions[key] = act
        s = m.addMenu("&Project")
        for a in (self.a_short, self.a_fonts, self.a_symbols, self.a_set):
            s.addAction(a)

        tb = self.addToolBar("Main")
        tb.setObjectName("main_toolbar")
        tb.setMovable(False)
        for a in (self.a_open_imgs, self.a_open_dir, None, self.a_save, self.a_xlsx, None, self.a_add,
                  self.a_del, self.a_draw, self.a_order, self.a_quick, None, self.a_undo, self.a_redo):
            tb.addSeparator() if a is None else tb.addAction(a)
        tb.addSeparator()
        tb.addWidget(Qw.QLabel(" Size "))
        self.size_spin = Qw.QSpinBox()
        self.size_spin.setRange(7, 48)
        self.size_spin.valueChanged.connect(self._font_size_changed)
        tb.addWidget(self.size_spin)

    # ------------------------------------------------------------------ settings / font
    def set_theme(self, mode: str) -> None:
        apply_theme(mode)
        self.theme_actions[mode].setChecked(True)
        self.settings.setValue("theme", mode)

    def _restore_settings(self) -> None:
        mode = str(self.settings.value("theme", "system"))
        self.set_theme(mode if mode in self.theme_actions else "system")
        fam = self.settings.value("font_family", "Yu Gothic UI")
        size = int(self.settings.value("font_size", 12))
        self.text_font = Qg.QFont(fam, size)
        self.table.set_text_font(self.text_font)
        self.size_spin.blockSignals(True)
        self.size_spin.setValue(size)
        self.size_spin.blockSignals(False)
        st = self.settings.value("header_state")
        if st:
            self.table.restore_header_state(bytes(st))
        geo = self.settings.value("geometry")
        if geo:
            self.restoreGeometry(geo)
        sp = self.settings.value("right_split")
        if sp:
            self.right_split.restoreState(sp)

    def _save_settings(self) -> None:
        self.settings.setValue("font_family", self.text_font.family())
        self.settings.setValue("font_size", self.text_font.pointSize())
        self.settings.setValue("header_state", self.table.header_state())
        self.settings.setValue("geometry", self.saveGeometry())
        self.settings.setValue("right_split", self.right_split.saveState())

    def choose_font(self) -> None:
        ok, font = Qw.QFontDialog.getFont(self.text_font, self, "Text font (pick one that shows kanji well)")
        if ok:
            self.text_font = font
            self.table.set_text_font(font)
            self.size_spin.blockSignals(True)
            self.size_spin.setValue(font.pointSize())
            self.size_spin.blockSignals(False)

    def _font_size_changed(self, v: int) -> None:
        self.text_font.setPointSize(v)
        self.table.set_text_font(self.text_font)

    # ------------------------------------------------------------------ undo
    def _snapshot(self) -> list:
        return [(p.path, p.snapshot()) for p in self.project.pages]

    def _restore(self, snap: list) -> None:
        by_path = {p.path: p for p in self.project.pages}
        pages = []
        for path, lines in snap:
            page = by_path.get(path) or Page(path)
            page.restore(lines)
            pages.append(page)
        self.project.pages = pages

    def _push_undo(self) -> None:
        self.undo_stack.append(self._snapshot())
        if len(self.undo_stack) > 200:
            self.undo_stack.pop(0)
        self.redo_stack.clear()

    def undo(self) -> None:
        if not self.undo_stack:
            return
        self.redo_stack.append(self._snapshot())
        self._restore(self.undo_stack.pop())
        self.dirty = True
        self.page_index = min(self.page_index, len(self.project.pages) - 1)
        self.refresh_all()

    def redo(self) -> None:
        if not self.redo_stack:
            return
        self.undo_stack.append(self._snapshot())
        self._restore(self.redo_stack.pop())
        self.dirty = True
        self.page_index = min(self.page_index, len(self.project.pages) - 1)
        self.refresh_all()

    def _on_changed(self) -> None:
        self.dirty = True
        self._update_numbers()
        self._refresh_boxes()

    # ------------------------------------------------------------------ refresh
    def refresh_all(self) -> None:
        cur = self.page_index
        self.page_list.blockSignals(True)
        self.page_list.clear()
        for p in self.project.pages:
            self.page_list.addItem(p.name)
        self.page_list.blockSignals(False)
        if self.project.pages:
            cur = max(0, min(cur, len(self.project.pages) - 1))
            self.page_list.setCurrentRow(cur)
            self.select_page(cur, force=True)
        else:
            self.page_index = -1
            self.model.set_page(None)
            self.view.set_image("")
            self._update_counts()

    def select_page(self, row: int, force: bool = False) -> None:
        if row < 0 or row >= len(self.project.pages):
            return
        if row == self.page_index and not force:
            return
        if self.view.mode() == MODE_ORDER:
            self.cancel_order()
        self.page_index = row
        page = self.project.pages[row]
        self.model.set_page(page, self.project.global_start_numbers()[row])
        self.table.resizeRowsToContents()
        if not self.view.set_image(page.path):
            self.status.showMessage(f"Could not open image: {page.path}", 8000)
        self._refresh_boxes()
        self._update_counts()

    def _update_numbers(self) -> None:
        if 0 <= self.page_index < len(self.project.pages):
            self.model.set_start_number(self.project.global_start_numbers()[self.page_index])
        self._update_counts()

    def _update_counts(self) -> None:
        total = sum(len(p.lines) for p in self.project.pages)
        self.count_label.setText(f"{len(self.project.pages)} pages · {total} lines ")

    def _refresh_boxes(self) -> None:
        page = self._page()
        if not page:
            self.view.set_boxes([], [], -1)
            return
        cur = self.table.currentIndex().row() if self.table.currentIndex().isValid() else -1
        self.view.set_boxes([ln.box for ln in page.lines], self.model.numbers(), cur)

    def _page(self) -> Optional[Page]:
        if 0 <= self.page_index < len(self.project.pages):
            return self.project.pages[self.page_index]
        return None

    # ------------------------------------------------------------------ selection sync
    def _row_selected(self, row: int) -> None:
        self.view.set_selected(row)

    def _box_clicked(self, idx: int) -> None:
        self.table.setCurrentIndex(self.model.index(idx, COLUMN_KEYS.index("translation")))
        self.table.setFocus()

    # ------------------------------------------------------------------ OCR
    def add_pages(self) -> None:
        files, _ = Qw.QFileDialog.getOpenFileNames(
            self, "Add pages", self.settings.value("last_dir", ""),
            "Images (*.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff);;All files (*)")
        if files:
            self.settings.setValue("last_dir", str(Path(files[0]).parent))
            self.start_ocr(sorted(files, key=natural_key))

    def add_folder(self) -> None:
        d = Qw.QFileDialog.getExistingDirectory(self, "Add folder", self.settings.value("last_dir", ""))
        if d:
            self.settings.setValue("last_dir", d)
            files = [str(p) for p in Path(d).iterdir() if p.suffix.lower() in IMAGE_EXTS and p.suffix.lower() != ".psd"]
            if not files:
                Qw.QMessageBox.information(self, "MangaScript", "No images found in that folder.")
                return
            self.start_ocr(sorted(files, key=natural_key))

    def start_ocr(self, paths: list[str], replace_page: Optional[Page] = None) -> None:
        if self.worker is not None:
            return
        have = {p.path for p in self.project.pages}
        if replace_page is None:
            paths = [str(Path(p).resolve()) for p in paths if str(Path(p).resolve()) not in have]
            if not paths:
                self.status.showMessage("Those pages are already in the project.", 5000)
                return
        self._replace_target = replace_page
        self.dlg = Qw.QProgressDialog("Starting…", "Cancel", 0, len(paths) or 1, self)
        self.dlg.setWindowTitle("OCR")
        self.dlg.setWindowModality(Qc.Qt.WindowModality.WindowModal)
        self.dlg.setMinimumDuration(0)
        self.dlg.setAutoClose(False)
        self.dlg.setAutoReset(False)
        self.worker = OcrWorker(self.engine, paths, self.project.reading_order)
        self.worker.progress.connect(self._ocr_progress)
        self.worker.finished_ok.connect(self._ocr_done)
        self.worker.failed.connect(self._ocr_failed)
        self.dlg.canceled.connect(self.worker.cancel)
        self._ocr_paths = paths
        self.worker.start()

    def _ocr_progress(self, msg: str, i: int, n: int) -> None:
        self.dlg.setLabelText(msg)
        self.dlg.setMaximum(max(n, 1))
        self.dlg.setValue(min(i, n))

    def _end_worker(self) -> None:
        if self.worker:
            self.worker.wait(5000)
        self.worker = None
        self.dlg.close()

    def _ocr_failed(self, err: str) -> None:
        self._end_worker()
        if err:
            self.show_error("OCR failed", err)
        else:
            self.status.showMessage("OCR cancelled.", 5000)

    def show_error(self, title: str, text: str) -> None:
        import logging

        logging.error("%s\n%s", title, text)
        d = Qw.QDialog(self)
        d.setWindowTitle(title)
        lay = Qw.QVBoxLayout(d)
        lay.addWidget(Qw.QLabel(f"{title}. The details below can be copied; they are also saved in "
                                f"{self.data_dir / 'mangascript.log'}"))
        box = Qw.QPlainTextEdit(text)
        box.setReadOnly(True)
        box.setFont(Qg.QFont("Consolas", 9))
        lay.addWidget(box)
        row = Qw.QHBoxLayout()
        cp = Qw.QPushButton("Copy all")
        cp.clicked.connect(lambda: Qw.QApplication.clipboard().setText(text))
        ok = Qw.QPushButton("Close")
        ok.clicked.connect(d.accept)
        row.addStretch()
        row.addWidget(cp)
        row.addWidget(ok)
        lay.addLayout(row)
        d.resize(900, 520)
        d.exec()

    def _ocr_done(self, results: dict) -> None:
        self._end_worker()
        self._push_undo()
        target = self._replace_target
        for path in self._ocr_paths:
            found = results.get(str(Path(path).resolve()), []) or results.get(path, [])
            lines = [Line(text=t, box=b) for t, b in found]
            if target is not None:
                target.lines = lines
            else:
                self.project.pages.append(Page(path, lines))
        if target is None:
            self.page_index = len(self.project.pages) - len(self._ocr_paths)
        self.dirty = True
        self.refresh_all()
        self.status.showMessage("OCR finished.", 5000)

    def rerun_page(self) -> None:
        page = self._page()
        if page and Qw.QMessageBox.question(
                self, "Re-run OCR", "Replace all rows of this page with a fresh OCR result?"
        ) == Qw.QMessageBox.StandardButton.Yes:
            self.start_ocr([page.path], replace_page=page)

    def remove_page(self) -> None:
        page = self._page()
        if page and Qw.QMessageBox.question(self, "Remove page", f"Remove {page.name} and its rows?") \
                == Qw.QMessageBox.StandardButton.Yes:
            self._push_undo()
            self.project.pages.remove(page)
            self.dirty = True
            self.refresh_all()

    # ------------------------------------------------------------------ rows
    def delete_rows(self) -> None:
        rows = self.table.selected_rows()
        if not rows:
            self.status.showMessage("Select a row (or a cell in it) first.", 4000)
            return
        self.model.remove_rows(rows)

    def toggle_draw(self) -> None:
        if self.a_draw.isChecked():
            if self.a_order.isChecked():
                self.cancel_order()
            self.view.set_mode(MODE_DRAW)
            self.status.showMessage("Drag a rectangle over the text to OCR it. Esc to stop.")
        else:
            self.view.set_mode(MODE_PAN)
            self.status.clearMessage()

    def _box_drawn(self, x1: int, y1: int, x2: int, y2: int) -> None:
        page = self._page()
        if not page:
            return
        text = ""
        try:
            from PIL import Image

            self.status.showMessage("Reading… (the first time loads the OCR model, this can take a while)")
            Qw.QApplication.setOverrideCursor(Qc.Qt.CursorShape.WaitCursor)
            Qw.QApplication.processEvents()
            with Image.open(page.path) as im:
                crop = im.convert("RGB").crop((x1, y1, x2, y2))
            text = self.engine.ocr_image(crop)
        except Exception as e:  # never crash on a failed OCR: still add the row
            self.status.showMessage(f"OCR failed for that box ({e}); empty row added.", 8000)
        finally:
            Qw.QApplication.restoreOverrideCursor()
        rows = self.table.selected_rows()
        at = rows[-1] + 1 if rows else len(page.lines)
        new = self.model.insert_line(at, Line(text=text, box=(x1, y1, x2, y2)))
        if new >= 0:
            self.table.setCurrentIndex(self.model.index(new, COLUMN_KEYS.index("translation")))
        self._refresh_boxes()

    # ------------------------------------------------------------------ click to order
    def toggle_order(self) -> None:
        if self.a_order.isChecked():
            if self.a_draw.isChecked():
                self.a_draw.setChecked(False)
            self._order_list = []
            self.view.set_mode(MODE_ORDER)
            self.status.showMessage("Click bubbles in the order you want. Enter or a click on empty space = apply, Backspace = undo last, Esc = cancel.")
        else:
            self.cancel_order()

    def _order_clicked(self, idx: int) -> None:
        if idx in self._order_list:
            self._order_list.remove(idx)
        else:
            self._order_list.append(idx)
        self.view.set_marks({i: n + 1 for n, i in enumerate(self._order_list)})

    def _order_back(self) -> None:
        if self._order_list:
            self._order_list.pop()
            self.view.set_marks({i: n + 1 for n, i in enumerate(self._order_list)})

    def finish_order(self) -> None:
        order = list(self._order_list)
        self._leave_order()
        if order:
            self.model.reorder(order)
            self.status.showMessage(f"Reordered: {len(order)} bubbles moved to the top in your order.", 6000)
        self._refresh_boxes()

    def cancel_order(self) -> None:
        self._leave_order()
        self._refresh_boxes()

    def _leave_order(self) -> None:
        self._order_list = []
        self.a_order.setChecked(False)
        self.view.set_mode(MODE_PAN)
        self.status.clearMessage()

    # ------------------------------------------------------------------ dialogs
    def edit_shorthands(self) -> None:
        dlg = ShorthandDialog(self.project.shorthands, self.text_font, self)
        if dlg.exec():
            self.project.shorthands = dlg.edit.toPlainText()
            self.dirty = True
            self._refresh_quick()

    def edit_fonts(self) -> None:
        dlg = ShorthandDialog(self.project.fonts, self.text_font, self, "Typesetting fonts", FONT_HELP)
        if dlg.exec():
            self.project.fonts = dlg.edit.toPlainText()
            self.dirty = True
            self._refresh_quick()

    def toggle_quick(self) -> None:
        if self.a_quick.isChecked():
            if self.quick is None:
                self.quick = QuickSetPanel(self)
                self.quick.picked.connect(self.quick_set)
                self.quick.skip.connect(self.quick_skip)
                self.quick.closed.connect(lambda: self.a_quick.setChecked(False))
            self._refresh_quick()
            self.quick.show()
            self.quick.raise_()
        elif self.quick is not None:
            self.quick.hide()

    def _refresh_quick(self) -> None:
        if self.quick is not None:
            self.quick.fill(self.project.shorthands, self.project.fonts)

    def _quick_col(self) -> int:
        """The leftmost visible of the Speaker / Font columns (where quick setting continues)."""
        h = self.table.horizontalHeader()
        cols = [COLUMN_KEYS.index("character"), COLUMN_KEYS.index("font")]
        vis = [c for c in cols if not h.isSectionHidden(c)] or cols
        return min(vis, key=lambda c: h.visualIndex(c))

    def _quick_go_next_row(self, row: int) -> None:
        nxt = min(row + 1, self.model.rowCount() - 1)
        self.table._hint = "end"
        self.table.setCurrentIndex(self.model.index(nxt, self._quick_col()))

    def quick_set(self, column: str, value: str) -> None:
        """Set Speaker or Font of the current row; move down once both are filled."""
        idx = self.table.currentIndex()
        page = self._page()
        if page is None or not idx.isValid():
            self.status.showMessage("Select a row first.", 3000)
            return
        col = COLUMN_KEYS.index(column)
        self.table.commit_open_editor()
        row = idx.row()
        self.model.setData(self.model.index(row, col), value)
        line = page.lines[row]
        if line.character.strip() and line.font.strip():
            self._quick_go_next_row(row)

    def quick_skip(self) -> None:
        idx = self.table.currentIndex()
        if self._page() is None or not idx.isValid():
            return
        self.table.commit_open_editor()
        self._quick_go_next_row(idx.row())

    def edit_symbols(self) -> None:
        dlg = ShorthandDialog(self.project.symbols, self.text_font, self, "Symbol shortcuts", SYMBOL_HELP)
        if dlg.exec():
            self.project.symbols = dlg.edit.toPlainText()
            self.dirty = True

    def edit_settings(self) -> None:
        dlg = SettingsDialog(self.project, self)
        if dlg.exec():
            self.project.prefix = dlg.prefix.text()
            self.project.reading_order = dlg.order.currentData()
            self.dirty = True

    # ------------------------------------------------------------------ files
    def _project_target(self) -> Optional[str]:
        return self.project.path

    def save_project(self) -> bool:
        if not self.project.path:
            return self.save_project_as()
        try:
            self.project.save()
            self.dirty = False
            self.status.showMessage(f"Saved {self.project.path}", 4000)
            return True
        except Exception as e:
            Qw.QMessageBox.critical(self, "Save failed", str(e))
            return False

    def save_project_as(self) -> bool:
        path, _ = Qw.QFileDialog.getSaveFileName(
            self, "Save project", self.settings.value("last_dir", ""), "MangaScript project (*.msproj)")
        if not path:
            return False
        if not path.lower().endswith(".msproj"):
            path += ".msproj"
        self.project.path = path
        return self.save_project()

    def open_project(self) -> None:
        if not self._maybe_save():
            return
        path, _ = Qw.QFileDialog.getOpenFileName(
            self, "Open project", self.settings.value("last_dir", ""), "MangaScript project (*.msproj)")
        if path:
            self.load_project(path)

    def load_project(self, path: str) -> None:
        try:
            self.project = Project.load(path)
        except Exception as e:
            Qw.QMessageBox.critical(self, "Open failed", str(e))
            return
        self.undo_stack.clear()
        self.redo_stack.clear()
        self.page_index = 0
        self.dirty = False
        self.refresh_all()
        self._refresh_quick()
        missing = [p.name for p in self.project.pages if not Path(p.path).exists()]
        if missing:
            Qw.QMessageBox.warning(self, "Missing images",
                                   "These page images were not found next to the project:\n" + "\n".join(missing[:15]))

    def _autosave(self) -> None:
        if not self.dirty or not self.project.pages:
            return
        try:
            if self.project.path:
                self.project.save()
                self.dirty = False
            else:
                tmp = Project(self.project.pages, self.project.shorthands, self.project.prefix,
                              self.project.reading_order, symbols=self.project.symbols, fonts=self.project.fonts)
                tmp.save(self.data_dir / "autosave.msproj")
        except Exception:
            pass

    def _maybe_save(self) -> bool:
        if not self.dirty or not self.project.pages:
            return True
        r = Qw.QMessageBox.question(
            self, "Unsaved changes", "Save the project first?",
            Qw.QMessageBox.StandardButton.Save | Qw.QMessageBox.StandardButton.Discard | Qw.QMessageBox.StandardButton.Cancel)
        if r == Qw.QMessageBox.StandardButton.Save:
            return self.save_project()
        return r == Qw.QMessageBox.StandardButton.Discard

    def _export(self, kind: str) -> None:
        if not self.project.pages:
            return
        base = Path(self.project.path).stem if self.project.path else "script"
        start = str(Path(self.settings.value("last_dir", "") or ".") / f"{base}.{kind}")
        filt = "Excel (*.xlsx)" if kind == "xlsx" else "CSV (*.csv)"
        path, _ = Qw.QFileDialog.getSaveFileName(self, "Export", start, filt)
        if not path:
            return
        try:
            (save_xlsx if kind == "xlsx" else save_csv)(self.project, path)
            self.status.showMessage(f"Exported {path}", 6000)
        except PermissionError:
            Qw.QMessageBox.critical(self, "Export failed", "Cannot write the file. Is it open in Excel?")
        except Exception as e:
            Qw.QMessageBox.critical(self, "Export failed", str(e))

    def export_xlsx(self) -> None:
        self._export("xlsx")

    def export_csv(self) -> None:
        self._export("csv")

    def copy_typeset(self) -> None:
        if self.page_index < 0:
            return
        text = "\n".join(typeset_lines(self.project, self.page_index))
        Qw.QApplication.clipboard().setText(text)
        self.status.showMessage("Typeset text of this page copied.", 4000)

    def closeEvent(self, e: Qg.QCloseEvent) -> None:
        if self.worker is not None:
            self.worker.cancel()
            self.worker.wait(3000)
        if not self._maybe_save():
            e.ignore()
            return
        self._save_settings()
        e.accept()


def main(argv: Optional[list[str]] = None) -> int:
    app = Qw.QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName("MangaScript")
    win = MainWindow()
    win.show()
    for a in (argv or sys.argv)[1:]:
        if a.lower().endswith(".msproj") and Path(a).exists():
            win.load_project(a)
    return app.exec()
