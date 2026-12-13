"""MusicSync window."""

from __future__ import annotations

import shutil
import sys
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from PySide6 import QtCore as Qc
from PySide6 import QtGui as Qg
from PySide6 import QtWidgets as Qw

from . import __version__
from . import core
from .core import AdbPhone, Pendrive, Rule, Series, Settings

(COL_FOLDER, COL_NAME, COL_GROUP, COL_CAR, COL_PHONE, COL_KEEP, COL_FILES, COL_MOD, COL_CREATED,
 COL_DONE, COL_STATUS) = range(11)
HEADERS = ["Folder in library", "Series name (on devices)", "Car folder", "Car", "Phone", "Keep subfolders",
           "Files", "Modified", "Created", "Done (hide)", "Status"]
SORT_ROLE = Qc.Qt.ItemDataRole.UserRole + 5
CHECK = Qc.Qt.CheckState


def fmt_time(ts: float) -> str:
    import datetime

    return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M") if ts else ""


class SortItem(Qw.QTreeWidgetItem):
    """Tree item that sorts by a hidden key (numbers, dates) instead of by its text."""

    def __lt__(self, other) -> bool:
        col = self.treeWidget().sortColumn() if self.treeWidget() else 0
        a, b = self.data(col, SORT_ROLE), other.data(col, SORT_ROLE)
        if a is not None and b is not None:
            return a < b
        return self.text(col).lower() < other.text(col).lower()


class TreeDelegate(Qw.QStyledItemDelegate):
    """Only the Series name and Car folder cells of a series row open an editor."""

    def __init__(self, win: "MainWindow"):
        super().__init__(win.table)
        self.win = win

    def createEditor(self, parent, option, index):
        it = self.win.table.itemFromIndex(index)
        node = self.win.nodes.get(it) if it is not None else None
        if node and node.kind == "top" and index.column() in (COL_NAME, COL_GROUP):
            return super().createEditor(parent, option, index)
        return None


@dataclass
class Node:
    kind: str  # "top" | "dir" | "file"
    row: int  # index into MainWindow.rows
    rel: str = ""  # path inside the series (posix); "" for the series itself
    files: Optional[list] = None  # files below this node


def data_dir() -> Path:
    import os

    env = os.environ.get("MUSICSYNC_HOME")
    if env:
        return Path(env)
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent / "data"
    return Path.cwd() / "musicsync_data"


class FuncWorker(Qc.QThread):
    """Runs fn(worker) in a thread. fn may call worker.report(msg, i, n) and check worker.cancelled."""

    progress = Qc.Signal(str, int, int)
    done = Qc.Signal(object)
    failed = Qc.Signal(str)

    def __init__(self, fn: Callable):
        super().__init__()
        self.fn = fn
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True

    def report(self, msg: str, i: int = 0, n: int = 0) -> None:
        self.progress.emit(msg, i, n)

    def run(self) -> None:
        try:
            self.done.emit(self.fn(self))
        except Exception:
            self.failed.emit(traceback.format_exc())


@dataclass
class RowData:
    series: Series
    rule: Rule
    is_new: bool


class SettingsDialog(Qw.QDialog):
    def __init__(self, s: Settings, parent=None, detect: Optional[Callable[[str], str]] = None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        form = Qw.QFormLayout(self)
        self.quality = Qw.QComboBox()
        for key, label in (("320k", "MP3 320 kbps (constant, like your old .bat)"),
                           ("V0", "MP3 V0 (variable, ~245 kbps, usually smaller)"),
                           ("V2", "MP3 V2 (variable, ~190 kbps, smaller still)")):
            self.quality.addItem(label, key)
        self.quality.setCurrentIndex(max(0, self.quality.findData(s.quality)))
        form.addRow("Quality for converted files:", self.quality)
        self.art = Qw.QCheckBox("Keep cover art inside the MP3")
        self.art.setChecked(s.keep_art)
        form.addRow("", self.art)
        self.drive = Qw.QLineEdit(s.pendrive)
        self.drive.setMaximumWidth(80)
        form.addRow("Pendrive drive letter:", self.drive)
        row = Qw.QHBoxLayout()
        self.phone = Qw.QLineEdit(s.phone_music)
        self.phone.setPlaceholderText("/storage/XXXX-XXXX/Music")
        row.addWidget(self.phone)
        btn = Qw.QPushButton("Detect")
        btn.setToolTip("Needs the phone connected with USB debugging on")
        if detect:
            def go():
                found = detect(self.adb.text().strip())
                if found:
                    self.phone.setText(found)
                else:
                    Qw.QMessageBox.information(self, "Detect", "Could not find a Music folder on the phone's SD card.")
            btn.clicked.connect(go)
        row.addWidget(btn)
        form.addRow("Phone Music folder:", row)
        self.adb = Qw.QLineEdit(s.adb_path)
        self.adb.setPlaceholderText("blank = the adb that comes with this program")
        form.addRow("adb.exe (optional):", self.adb)
        self.loose = Qw.QComboBox()
        for key, label in (("album", "Album"), ("albumartist", "Album artist"), ("artist", "Artist"),
                           ("grouping", "Grouping")):
            self.loose.addItem(label, key)
        self.loose.setCurrentIndex(max(0, self.loose.findData(s.loose_tag)))
        form.addRow("Tag for loose files in the root:", self.loose)
        self.exts = Qw.QLineEdit(s.extensions)
        form.addRow("Audio file types:", self.exts)
        bb = Qw.QDialogButtonBox(Qw.QDialogButtonBox.StandardButton.Ok | Qw.QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        form.addRow(bb)
        self.resize(640, 10)

    def apply(self, s: Settings) -> None:
        s.quality = self.quality.currentData()
        s.keep_art = self.art.isChecked()
        s.pendrive = self.drive.text().strip() or "E:"
        s.phone_music = self.phone.text().strip().rstrip("/")
        s.adb_path = self.adb.text().strip()
        s.loose_tag = self.loose.currentData()
        s.extensions = self.exts.text().strip() or core.AUDIO_EXTS_DEFAULT


class MainWindow(Qw.QMainWindow):
    def __init__(self, home: Optional[Path] = None):
        super().__init__()
        self.setWindowTitle(f"MusicSync {__version__}")
        self.resize(1200, 760)
        self.home = Path(home) if home else data_dir()
        self.home.mkdir(parents=True, exist_ok=True)
        self.settings_path = self.home / "settings.json"
        self.rules_path = self.home / "rules.json"
        self.settings = Settings.load(self.settings_path)
        self.rules = core.load_rules(self.rules_path)
        self.status_path = self.home / "status.json"
        self.records: dict = self._load_records()
        self.rows: list[RowData] = []
        self._loading = False
        self.worker: Optional[FuncWorker] = None
        self.dev_worker: Optional[FuncWorker] = None
        self.dlg: Optional[Qw.QProgressDialog] = None
        self.qs = Qc.QSettings("MusicSync", "MusicSync")

        # ---- top bar
        top = Qw.QHBoxLayout()
        self.root_label = Qw.QLabel()
        self.root_label.setTextInteractionFlags(Qc.Qt.TextInteractionFlag.TextSelectableByMouse)
        b_root = Qw.QPushButton("Choose music folder…")
        b_root.clicked.connect(self.choose_root)
        b_scan = Qw.QPushButton("Rescan")
        b_scan.clicked.connect(self.rescan)
        self.filter = Qw.QLineEdit()
        self.filter.setPlaceholderText("Filter…")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self.apply_filter)
        self.show_combo = Qw.QComboBox()
        for key, label in (("all", "All folders"), ("hide_synced", "Hide up to date"),
                           ("only_synced", "Only up to date"), ("only_pending", "Only needing a copy"),
                           ("only_new", "Only new / not set up")):
            self.show_combo.addItem(label, key)
        self.show_combo.setToolTip("Up to date = everything ticked is already on the devices (use Check contents)")
        self.show_combo.currentIndexChanged.connect(self.apply_filter)
        self.show_hidden = Qw.QCheckBox("Show hidden")
        self.show_hidden.setToolTip("Folders you marked as done are hidden; tick to see them again")
        self.show_hidden.toggled.connect(self.apply_filter)
        for w in (b_root, self.root_label):
            top.addWidget(w, 1 if w is self.root_label else 0)
        top.addWidget(b_scan)
        top.addWidget(self.filter)
        top.addWidget(self.show_combo)
        top.addWidget(self.show_hidden)

        # ---- tree (series -> folders -> files)
        self.table = Qw.QTreeWidget()
        self.table.setHeaderLabels(HEADERS)
        self.table.setAlternatingRowColors(True)
        self.table.setUniformRowHeights(True)
        self.table.setSelectionMode(Qw.QAbstractItemView.SelectionMode.ExtendedSelection)
        h = self.table.header()
        h.setSectionResizeMode(Qw.QHeaderView.ResizeMode.Interactive)
        h.setSectionsMovable(True)
        for c, w in zip(range(11), (330, 260, 110, 55, 55, 110, 130, 130, 130, 85, 190)):
            self.table.setColumnWidth(c, w)
        h.setStretchLastSection(True)
        self.table.setColumnHidden(COL_KEEP, True)  # subfolders are ignored by default; column is optional
        h.setContextMenuPolicy(Qc.Qt.ContextMenuPolicy.CustomContextMenu)
        h.customContextMenuRequested.connect(self._header_menu)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(COL_FOLDER, Qc.Qt.SortOrder.AscendingOrder)
        self.table.itemChanged.connect(self._item_changed)
        self.table.itemExpanded.connect(self._expanded)
        self.table.setExpandsOnDoubleClick(False)
        self.table.setItemDelegate(TreeDelegate(self))
        self.table.itemClicked.connect(self._clicked)
        self.table.setContextMenuPolicy(Qc.Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._tree_menu)
        self.nodes: dict = {}
        newest = Qw.QPushButton("Newest first")
        newest.setToolTip("Sort by last modified, newest at the top (or click any column header)")
        newest.clicked.connect(lambda: self.table.sortByColumn(COL_MOD, Qc.Qt.SortOrder.DescendingOrder))
        top.addWidget(newest)

        # ---- bottom
        bottom = Qw.QHBoxLayout()
        self.dev_label = Qw.QLabel("Devices: …")
        b_dev = Qw.QPushButton("Check devices")
        b_dev.clicked.connect(self.check_devices)
        b_check = Qw.QPushButton("Check contents")
        b_check.setToolTip("Looks at what is already on the devices (copies nothing) and marks finished series")
        b_check.clicked.connect(self.check_contents)
        b_set = Qw.QPushButton("Settings…")
        b_set.clicked.connect(self.open_settings)
        self.b_sync = Qw.QPushButton("Sync…")
        self.b_sync.setDefault(True)
        self.b_sync.clicked.connect(self.sync)
        bottom.addWidget(self.dev_label, 1)
        bottom.addWidget(b_dev)
        bottom.addWidget(b_check)
        bottom.addWidget(b_set)
        bottom.addWidget(self.b_sync)

        self.log = Qw.QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(110)

        central = Qw.QWidget()
        lay = Qw.QVBoxLayout(central)
        lay.addLayout(top)
        lay.addWidget(self.table, 1)
        lay.addLayout(bottom)
        lay.addWidget(self.log)
        self.setCentralWidget(central)
        self.statusBar().showMessage(
            "Tick Car and/or Phone for each series, then Sync. Nothing is ever deleted; existing files are never overwritten.")

        geo = self.qs.value("geometry")
        if geo:
            self.restoreGeometry(geo)
        self._show_root()
        if self.settings.root and Path(self.settings.root).is_dir():
            Qc.QTimer.singleShot(200, self.rescan)  # the device check follows the scan
        else:
            Qc.QTimer.singleShot(300, self.check_devices)

    # ------------------------------------------------------------------ remembered "what is on the devices"
    def _load_records(self) -> dict:
        import json

        try:
            return json.loads(self.status_path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _save_records(self) -> None:
        import json

        try:
            self.status_path.write_text(json.dumps(self.records, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    def _sync_state(self, r: "RowData") -> tuple[str, int]:
        """('uptodate'|'pending'|'unchecked', files still to copy) from the last check of the devices.
        A record only counts while the series is unchanged (same newest file time and file count)."""
        rec = self.records.get(r.series.key)
        wanted = [d for d in ("Car", "Phone") if r.rule.any_wanted(d)]
        if (not rec or rec.get("mtime") != r.series.mtime or rec.get("n") != len(r.series.files)
                or any(rec.get(d) is None for d in wanted)):
            return "unchecked", 0
        left = sum(rec[d] for d in wanted)
        return ("pending" if left else "uptodate"), left

    @staticmethod
    def _is_hidden(r: "RowData") -> bool:
        """Marked done by hand - and unchanged since (a new file makes the folder show up again)."""
        return r.rule.hidden and r.rule.hidden_mtime == r.series.mtime and r.rule.hidden_n == len(r.series.files)

    def _category(self, r: "RowData") -> str:
        wanted = r.rule.any_wanted("Car") or r.rule.any_wanted("Phone")
        if r.rule.any_wanted("Car") and not r.rule.group.strip():
            return "new"
        if not wanted:
            return "new" if r.is_new else "off"
        return {"uptodate": "synced"}.get(self._sync_state(r)[0], "pending")

    def _store_checked(self, per: dict) -> None:
        by_key = {r.series.key: r for r in self.rows}
        for key, counts in per.items():
            r = by_key.get(key)
            if r:
                self.records[key] = {"mtime": r.series.mtime, "n": len(r.series.files), **counts}
        self._save_records()
        self._refresh_all_status()

    def _refresh_all_status(self) -> None:
        for k in range(self.table.topLevelItemCount()):
            self._update_status(self.table.topLevelItem(k))
        self.apply_filter()

    # ------------------------------------------------------------------ helpers
    def _show_root(self) -> None:
        self.root_label.setText(self.settings.root or "(no music folder chosen)")

    def logline(self, text: str) -> None:
        self.log.appendPlainText(text)

    def run_worker(self, title: str, fn, on_done, cancellable=True, determinate=False) -> None:
        if self.worker is not None:
            return
        self.dlg = Qw.QProgressDialog(title, "Cancel" if cancellable else "", 0, 0 if not determinate else 1, self)
        self.dlg.setWindowTitle("MusicSync")
        self.dlg.setWindowModality(Qc.Qt.WindowModality.WindowModal)
        self.dlg.setMinimumDuration(0)
        self.dlg.setAutoClose(False)
        self.dlg.setAutoReset(False)
        if not cancellable:
            self.dlg.setCancelButton(None)
        self.worker = FuncWorker(fn)

        def prog(msg, i, n):
            if self.dlg:
                self.dlg.setLabelText(msg)
                if n:
                    self.dlg.setMaximum(n)
                    self.dlg.setValue(min(i, n))

        def finish():
            w, self.worker = self.worker, None
            if w:
                w.wait(3000)
            if self.dlg:
                try:
                    self.dlg.canceled.disconnect()
                except (RuntimeError, TypeError):
                    pass
                # reset() also stops the dialog's pending "show me after the minimum duration" timer, which
                # otherwise re-opens a finished dialog forever when the work was quick
                self.dlg.reset()
                self.dlg.hide()
                self.dlg.deleteLater()
                self.dlg = None

        def ok(res):
            finish()
            on_done(res)

        def bad(err):
            finish()
            self.show_error("Something went wrong", err)

        self.worker.progress.connect(prog)
        self.worker.done.connect(ok)
        self.worker.failed.connect(bad)
        self.dlg.canceled.connect(self.worker.cancel)
        self.worker.start()

    def show_error(self, title: str, text: str) -> None:
        d = Qw.QDialog(self)
        d.setWindowTitle(title)
        lay = Qw.QVBoxLayout(d)
        box = Qw.QPlainTextEdit(text)
        box.setReadOnly(True)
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
        d.resize(800, 420)
        d.exec()

    # ------------------------------------------------------------------ library
    def choose_root(self) -> None:
        d = Qw.QFileDialog.getExistingDirectory(self, "Music folder", self.settings.root or "")
        if d:
            self.settings.root = d
            self.settings.save(self.settings_path)
            self._show_root()
            self.rescan()

    def rescan(self) -> None:
        root = Path(self.settings.root) if self.settings.root else None
        if not root or not root.is_dir():
            self.statusBar().showMessage("Choose the music folder first.", 5000)
            return
        self.run_worker("Scanning the music folder…", lambda w: core.scan_library(root, self.settings),
                        self._scanned, cancellable=False)

    def _scanned(self, series: list[Series]) -> None:
        self.rows = []
        for s in series:
            rule = self.rules.get(s.key)
            is_new = rule is None
            if rule is None:
                name = s.key.replace("(loose) ", "", 1) if s.path is None else s.key
                rule = Rule(name=name, group=core.auto_group(name))
            self.rows.append(RowData(s, rule, is_new))
        self.fill_table()
        new = sum(1 for r in self.rows if r.is_new)
        self.logline(f"Scan: {len(self.rows)} series, {new} not set up yet.")
        Qc.QTimer.singleShot(0, self.check_devices)

    def _device_state(self, row: int, device: str, files: list) -> "Qc.Qt.CheckState":
        rd = self.rows[row]
        n = sum(1 for f in files if core.file_wanted(rd.rule, device, rd.series, f))
        if n == 0:
            return CHECK.Unchecked
        return CHECK.Checked if n == len(files) else CHECK.PartiallyChecked

    def _make_item(self, texts: dict, keys: dict, checks=True) -> SortItem:
        it = SortItem()
        for c, t in texts.items():
            it.setText(c, t)
        for c, k in keys.items():
            it.setData(c, SORT_ROLE, k)
        fl = Qc.Qt.ItemFlag.ItemIsEnabled | Qc.Qt.ItemFlag.ItemIsSelectable
        if checks:
            fl |= Qc.Qt.ItemFlag.ItemIsUserCheckable
        it.setFlags(fl)
        return it

    def fill_table(self) -> None:
        self._loading = True
        self.table.setSortingEnabled(False)
        self.table.clear()
        self.nodes = {}
        for i, r in enumerate(self.rows):
            s = r.series
            conv = sum(1 for f in s.files if f.suffix.lower() != ".mp3")
            it = self._make_item(
                {COL_FOLDER: s.key, COL_NAME: r.rule.name, COL_GROUP: r.rule.group,
                 COL_FILES: f"{len(s.files)}" + (f"  ({conv} to convert)" if conv else ""),
                 COL_MOD: fmt_time(s.mtime), COL_CREATED: fmt_time(s.ctime)},
                {COL_FOLDER: s.key.lower(), COL_NAME: r.rule.name.lower(), COL_GROUP: r.rule.group.lower(),
                 COL_FILES: len(s.files), COL_MOD: s.mtime, COL_CREATED: s.ctime})
            it.setFlags(it.flags() | Qc.Qt.ItemFlag.ItemIsEditable)
            self.nodes[it] = Node("top", i, "", list(s.files))
            self.table.addTopLevelItem(it)
            it.addChild(Qw.QTreeWidgetItem(["…"]))  # placeholder so the arrow shows; real children on expand
            self._refresh_checks(it)
        self._loading = False
        self.table.setSortingEnabled(True)
        self.apply_filter()

    def _expanded(self, it: Qw.QTreeWidgetItem) -> None:
        node = self.nodes.get(it)
        if not node or node.kind != "top":
            return
        if it.childCount() == 1 and it.child(0) not in self.nodes and it.child(0).text(0) == "…":
            self._loading = True
            it.takeChild(0)
            self._build_children(it, node.row)
            self._refresh_checks(it)
            self._loading = False

    def _build_children(self, top: Qw.QTreeWidgetItem, row: int) -> None:
        s = self.rows[row].series
        tree: dict = {}
        for f in s.files:
            parts = f.relative_to(s.path).parts if s.path else (f.name,)
            d = tree
            for p in parts[:-1]:
                d = d.setdefault(p, {})
            d[parts[-1]] = f

        def collect(m: dict) -> list:
            out = []
            for v in m.values():
                out += collect(v) if isinstance(v, dict) else [v]
            return out

        def stat(p: Path):
            try:
                st = p.stat()
                return st.st_mtime, st.st_ctime, st.st_size
            except OSError:
                return 0.0, 0.0, 0

        def add(parent: Qw.QTreeWidgetItem, m: dict, prefix: str) -> None:
            for name in sorted((k for k, v in m.items() if isinstance(v, dict)), key=str.lower):
                files = collect(m[name])
                rel = f"{prefix}{name}"
                mt = max((stat(f)[0] for f in files), default=0.0)
                it = self._make_item({0: "📁 " + name, COL_FILES: str(len(files)), COL_MOD: fmt_time(mt)},
                                     {0: "0" + name.lower(), COL_FILES: len(files), COL_MOD: mt})
                self.nodes[it] = Node("dir", row, rel, files)
                parent.addChild(it)
                add(it, m[name], rel + "/")
            for name in sorted((k for k, v in m.items() if not isinstance(v, dict)), key=str.lower):
                f = m[name]
                mt, ct, size = stat(f)
                it = self._make_item(
                    {0: name, COL_FILES: f"{f.suffix.lstrip('.').lower()}  {size / 1e6:.1f} MB",
                     COL_MOD: fmt_time(mt), COL_CREATED: fmt_time(ct)},
                    {0: "1" + name.lower(), COL_FILES: size, COL_MOD: mt, COL_CREATED: ct})
                self.nodes[it] = Node("file", row, f"{prefix}{name}", [f])
                parent.addChild(it)

        add(top, tree, "")

    def _refresh_checks(self, top: Qw.QTreeWidgetItem) -> None:
        """Recompute the Car/Phone tick of a series row and of every opened folder/file below it."""
        was = self._loading
        self._loading = True

        def walk(it):
            node = self.nodes.get(it)
            if node:
                it.setCheckState(COL_CAR, self._device_state(node.row, "Car", node.files))
                it.setCheckState(COL_PHONE, self._device_state(node.row, "Phone", node.files))
                rd = self.rows[node.row]
                if node.kind == "top":
                    it.setCheckState(COL_KEEP, CHECK.Checked if rd.rule.keep_subs else CHECK.Unchecked)
                    it.setCheckState(COL_DONE, CHECK.Checked if self._is_hidden(rd) else CHECK.Unchecked)
                elif node.kind == "dir":
                    it.setCheckState(COL_KEEP, CHECK.Checked if core.keep_dir(rd.rule, node.rel) else CHECK.Unchecked)
            for k in range(it.childCount()):
                walk(it.child(k))

        walk(top)
        node = self.nodes.get(top)
        if node:
            self._update_status(top)
        self._loading = was

    def _header_menu(self, pos) -> None:
        h = self.table.header()
        menu = Qw.QMenu(self)
        for c, title in enumerate(HEADERS):
            act = menu.addAction(title)
            act.setCheckable(True)
            act.setChecked(not self.table.isColumnHidden(c))
            act.setData(c)
        chosen = menu.exec(h.mapToGlobal(pos))
        if chosen is not None:
            c = chosen.data()
            self.table.setColumnHidden(c, not self.table.isColumnHidden(c))

    def _clicked(self, it: Qw.QTreeWidgetItem, col: int) -> None:
        """Click on a folder name: open it with all its subfolders (click again to close)."""
        if col != COL_FOLDER:
            return
        node = self.nodes.get(it)
        if not node or node.kind == "file":
            return
        if Qw.QApplication.keyboardModifiers() & (Qc.Qt.KeyboardModifier.ControlModifier
                                                    | Qc.Qt.KeyboardModifier.ShiftModifier):
            return  # keep Ctrl/Shift for selecting several rows
        if it.isExpanded():
            self.table.collapseItem(it)
        else:
            self.table.expandItem(it)  # builds the children the first time
            self.table.expandRecursively(self.table.indexFromItem(it))

    def _set_done(self, tops: list, done: bool) -> None:
        for it in tops:
            node = self.nodes.get(it)
            if not node or node.kind != "top":
                continue
            r = self.rows[node.row]
            r.rule.hidden = done
            r.rule.hidden_mtime = r.series.mtime if done else 0.0
            r.rule.hidden_n = len(r.series.files) if done else 0
            r.is_new = False
            self.rules[r.series.key] = r.rule
        core.save_rules(self.rules_path, self.rules)
        for it in tops:
            if it in self.nodes:
                self._refresh_checks(it)
        self.apply_filter()

    def _visible_tops(self) -> list:
        """Top-level rows in the order currently on screen (respects the sorting)."""
        return [self.table.topLevelItem(k) for k in range(self.table.topLevelItemCount())
                if not self.table.topLevelItem(k).isHidden()]

    def _mark_range(self, it: Qw.QTreeWidgetItem, below: bool) -> None:
        """Mark this folder and everything below (or above) it, in the current sort order, as done."""
        order = self._visible_tops()
        if it not in order:
            return
        i = order.index(it)
        self._set_done(order[i:] if below else order[: i + 1], True)

    def _tree_menu(self, pos) -> None:
        it = self.table.itemAt(pos)
        if it is None:
            return
        top = self._top_of(it)
        sel = [x for x in self.table.selectedItems() if x.parent() is None] or [top]
        menu = Qw.QMenu(self)
        menu.addAction("Mark as done (hide)" + (f" - {len(sel)} folders" if len(sel) > 1 else ""),
                       lambda: self._set_done(sel, True))
        menu.addAction("Show again (unmark)", lambda: self._set_done(sel, False))
        menu.addSeparator()
        menu.addAction("Mark this one and everything BELOW it as done", lambda: self._mark_range(top, True))
        menu.addAction("Mark this one and everything ABOVE it as done", lambda: self._mark_range(top, False))
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _top_of(self, it: Qw.QTreeWidgetItem) -> Qw.QTreeWidgetItem:
        while it.parent() is not None:
            it = it.parent()
        return it

    def _update_status(self, top: Qw.QTreeWidgetItem) -> None:
        node = self.nodes[top]
        r = self.rows[node.row]
        car = r.rule.any_wanted("Car")
        phone = r.rule.any_wanted("Phone")
        if car and not r.rule.group.strip():
            msg, color = "Needs a car folder (A-Z, #, !, …)", Qg.QColor(220, 60, 60)
        elif r.is_new and not (car or phone):
            msg, color = "NEW - tick where it goes", Qg.QColor(230, 150, 0)
        elif car or phone:
            state, left = self._sync_state(r)
            partial = " (some files picked)" if (r.rule.car_over or r.rule.phone_over) else ""
            if state == "uptodate":
                msg, color = "✓ up to date" + partial, Qg.QColor(40, 160, 70)
            elif state == "pending":
                msg, color = f"{left} to copy" + partial, Qg.QColor(230, 150, 0)
            else:
                msg, color = "not checked" + partial, Qg.QColor(140, 140, 140)
        else:
            msg, color = "not synced", Qg.QColor(140, 140, 140)
        if self._is_hidden(r):
            msg, color = "hidden (marked done)" + (f" · {msg}" if msg else ""), Qg.QColor(140, 140, 140)
        elif r.rule.hidden:
            msg = "changed since you marked it done" + (f" · {msg}" if msg else "")
            color = Qg.QColor(230, 150, 0)
        top.setText(COL_STATUS, msg)
        top.setForeground(COL_STATUS, Qg.QBrush(color) if color else Qg.QBrush())

    def apply_filter(self, *_):
        text = self.filter.text().strip().lower()
        mode = self.show_combo.currentData()
        for k in range(self.table.topLevelItemCount()):
            it = self.table.topLevelItem(k)
            r = self.rows[self.nodes[it].row]
            cat = self._category(r)
            hide = bool(text) and text not in r.series.key.lower() and text not in r.rule.name.lower()
            if self._is_hidden(r) and not self.show_hidden.isChecked():
                hide = True
            if (mode == "hide_synced" and cat == "synced") or (mode == "only_synced" and cat != "synced") \
                    or (mode == "only_pending" and cat != "pending") or (mode == "only_new" and cat != "new"):
                hide = True
            it.setHidden(hide)

    def _item_changed(self, it: Qw.QTreeWidgetItem, col: int) -> None:
        if self._loading:
            return
        node = self.nodes.get(it)
        if node is None:
            return
        r = self.rows[node.row]
        top = self._top_of(it)
        if col in (COL_NAME, COL_GROUP):
            if node.kind != "top":
                return
            text = it.text(col).strip()
            if col == COL_NAME:
                r.rule.name = text
            else:
                norm = core.normalize_group(text)
                r.rule.group = norm
                if norm != it.text(col):
                    self._loading = True
                    it.setText(COL_GROUP, norm)
                    self._loading = False
            it.setData(col, SORT_ROLE, it.text(col).lower())
        elif col in (COL_CAR, COL_PHONE):
            device = "Car" if col == COL_CAR else "Phone"
            val = it.checkState(col) == CHECK.Checked
            if node.kind == "top":
                setattr(r.rule, "car" if device == "Car" else "phone", val)
                r.rule.over(device).clear()
            else:
                over = r.rule.over(device)
                for k in [k for k in over if k == node.rel or k.startswith(node.rel + "/")]:
                    del over[k]
                over[node.rel] = val
        elif col == COL_KEEP:
            if node.kind == "file":
                return
            val = it.checkState(col) == CHECK.Checked
            if node.kind == "top":
                r.rule.keep_subs = val
                r.rule.keep_over.clear()
            else:
                for k in [k for k in r.rule.keep_over if k == node.rel or k.startswith(node.rel + "/")]:
                    del r.rule.keep_over[k]
                r.rule.keep_over[node.rel] = val
        elif col == COL_DONE:
            if node.kind != "top":
                return
            self._set_done([it], it.checkState(col) == CHECK.Checked)
            return
        else:
            return
        r.is_new = False
        self.rules[r.series.key] = r.rule
        core.save_rules(self.rules_path, self.rules)
        if self.records.pop(r.series.key, None) is not None:
            self._save_records()
        self._refresh_checks(top)
        self.apply_filter()

    # ------------------------------------------------------------------ settings / devices
    def _adb(self) -> str:
        return core.find_tool("adb", self.settings.adb_path)

    def open_settings(self) -> None:
        def detect(adb_override: str) -> str:
            adb = core.find_tool("adb", adb_override)
            return AdbPhone("", adb).detect_music_dir()

        dlg = SettingsDialog(self.settings, self, detect)
        if dlg.exec():
            dlg.apply(self.settings)
            self.settings.save(self.settings_path)
            self.check_devices()

    def make_devices(self) -> dict[str, core.Device]:
        return {"Car": Pendrive(self.settings.pendrive),
                "Phone": AdbPhone(self.settings.phone_music, self._adb())}

    def check_devices(self) -> None:
        """Background check of pendrive and phone. Has its own thread slot so it never blocks Sync."""
        if self.dev_worker is not None:
            return
        self.dev_label.setText("Devices: checking…")
        devs = self.make_devices()
        w = FuncWorker(lambda _w: {k: d.available() for k, d in devs.items()})

        def done(res):
            self.dev_label.setText("Car: " + res["Car"][1] + "   |   Phone: " + res["Phone"][1])

        self.dev_worker = w
        w.done.connect(done)
        w.failed.connect(lambda e: self.dev_label.setText("Devices: check failed"))
        w.finished.connect(lambda: setattr(self, "dev_worker", None))  # only after the thread has really ended
        w.start()

    # ------------------------------------------------------------------ sync
    def _validated(self):
        """(chosen rows, devices to use) or None after telling the user what is missing."""
        if self.worker is not None:
            self.statusBar().showMessage("Still busy with the previous step, try again in a moment.", 4000)
            return None
        chosen = [(r.series, r.rule) for r in self.rows if r.rule.any_wanted("Car") or r.rule.any_wanted("Phone")]
        if not chosen:
            Qw.QMessageBox.information(self, "MusicSync", "Nothing is ticked yet. Tick Car and/or Phone on a series, or open it and tick single files.")
            return None
        bad = [r.series.key for r in self.rows if r.rule.any_wanted("Car") and not r.rule.group.strip()]
        if bad:
            Qw.QMessageBox.warning(self, "MusicSync",
                                   "These need a car folder (a letter, #, or e.g. !Current Season):\n\n" + "\n".join(bad[:20]))
            return None
        if any(not r.name.strip() for _s, r in chosen):
            Qw.QMessageBox.warning(self, "MusicSync", "A ticked series has an empty name.")
            return None
        devs = self.make_devices()
        need = {"Car": any(r.any_wanted("Car") for _s, r in chosen), "Phone": any(r.any_wanted("Phone") for _s, r in chosen)}
        if need["Phone"] and not self.settings.phone_music:
            Qw.QMessageBox.warning(self, "MusicSync", "Set the phone's Music folder in Settings first.")
            return None
        return chosen, {k: devs[k] for k, v in need.items() if v}

    def _start_plan(self, chosen, used, then) -> None:
        def plan(w: FuncWorker):
            problems = []
            for k, d in used.items():
                ok, msg = d.available()
                if not ok:
                    problems.append(f"{k}: {msg}")
            if problems:
                return ("problem", problems)
            jobs: list = []
            skipped: list = []
            present = {"Car": 0, "Phone": 0}
            per: dict = {}
            for i, (series, rule) in enumerate(chosen):
                if w.cancelled:
                    break
                w.report(f"Checking: {series.key}", i, len(chosen))
                j, p = core.make_plan([(series, rule)], used, skipped=skipped)
                jobs += j
                for k in present:
                    present[k] += p[k]
                cnt = {"Car": 0, "Phone": 0}
                for x in j:
                    cnt[x.device] += 1
                per[series.key] = {d: (cnt[d] if d in used and rule.any_wanted(d) else None)
                                   for d in ("Car", "Phone")}
            return ("plan", jobs, present, per, skipped)

        self.run_worker("Checking what is already on the devices…", plan, lambda res: then(res, used),
                        determinate=True)

    def sync(self) -> None:
        v = self._validated()
        if v:
            self._start_plan(v[0], v[1], self._planned)

    def check_contents(self) -> None:
        """Look at what is on the devices (copies nothing) so finished series can be marked / hidden."""
        v = self._validated()
        if v:
            self._start_plan(v[0], v[1], self._checked_only)

    def _checked_only(self, res, used) -> None:
        if res[0] == "problem":
            Qw.QMessageBox.warning(self, "MusicSync", "Cannot check yet:\n\n" + "\n".join(res[1]))
            return
        _k, jobs, present, per, skipped = res
        self._store_checked(per)
        for line in skipped[:50]:
            self.logline("skipped (same name already used): " + line)
        done = sum(1 for c in per.values() if not any(v for v in c.values() if v))
        self.logline(f"Checked {len(per)} series: {done} up to date, {len(per) - done} with files still to copy "
                     f"({len(jobs)} files).")

    def _planned(self, res, used) -> None:
        if res[0] == "problem":
            Qw.QMessageBox.warning(self, "MusicSync", "Cannot sync yet:\n\n" + "\n".join(res[1]))
            return
        _kind, jobs, present, per, skipped = res
        self._store_checked(per)
        if not jobs:
            Qw.QMessageBox.information(self, "MusicSync",
                                       "Everything is already on the devices. Nothing to copy.")
            return
        n_dev = {"Car": 0, "Phone": 0}
        for j in jobs:
            n_dev[j.device] += 1
        conv = len({j.src for j in jobs if j.convert})
        d = Qw.QDialog(self)
        d.setWindowTitle("Ready to copy")
        lay = Qw.QVBoxLayout(d)
        lay.addWidget(Qw.QLabel(
            f"<b>{n_dev['Car']}</b> files to the car pendrive, <b>{n_dev['Phone']}</b> files to the phone.<br>"
            f"{conv} files will be converted to MP3 ({self.settings.quality}).<br>"
            f"Already there and left alone: car {present['Car']}, phone {present['Phone']}."
            + (f"<br><span style='color:#d08000'><b>{len(skipped)} files will be skipped</b>: another file already "
               f"has the same name once subfolders are ignored (listed at the end). Tick \"Keep subfolders\" on "
               f"that series to keep them apart.</span>" if skipped else "")))
        box = Qw.QPlainTextEdit("\n".join([f"[{j.device}] {j.rel}" for j in jobs[:2000]]
                                           + (["", "SKIPPED (name already used):"] + skipped[:500] if skipped else [])))
        box.setReadOnly(True)
        lay.addWidget(box)
        bb = Qw.QDialogButtonBox(Qw.QDialogButtonBox.StandardButton.Ok | Qw.QDialogButtonBox.StandardButton.Cancel)
        bb.button(Qw.QDialogButtonBox.StandardButton.Ok).setText("Copy")
        bb.accepted.connect(d.accept)
        bb.rejected.connect(d.reject)
        lay.addWidget(bb)
        d.resize(760, 520)
        if not d.exec():
            return
        tmp = self.home / "tmp"

        fails: list[str] = []

        def wrapped(w: FuncWorker):
            res = core.execute(jobs, used, self.settings, tmp,
                               progress=lambda m, i, n: w.report(m, i, n),
                               log=lambda s: fails.append(s),
                               should_cancel=lambda: w.cancelled)
            return res

        def finished(res):
            for f in fails:
                self.logline(f)
            if res["failed"] == 0 and res["ok"] == len(jobs):  # everything planned really got copied
                self._store_checked({k: {d: (0 if v is not None else None) for d, v in c.items()}
                                     for k, c in per.items()})
            else:
                for k in per:
                    self.records.pop(k, None)
                self._save_records()
                self._refresh_all_status()
            msg = (f"Done: {res['ok']} copied, {res['converted']} converted, {res['failed']} failed.")
            self.logline(msg)
            Qw.QMessageBox.information(self, "MusicSync", msg + ("\n\nSee the log at the bottom for the failures." if res["failed"] else ""))

        self.run_worker("Copying…", wrapped, finished, determinate=True)

    def closeEvent(self, e) -> None:
        if self.worker is not None:
            self.worker.cancel()
            self.worker.wait(3000)
        core.save_rules(self.rules_path, self.rules)
        self.settings.save(self.settings_path)
        self.qs.setValue("geometry", self.saveGeometry())
        e.accept()


def main(argv: Optional[list[str]] = None) -> int:
    app = Qw.QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName("MusicSync")
    win = MainWindow()
    win.show()
    return app.exec()
