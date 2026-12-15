"""MusicSync window."""

from __future__ import annotations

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
from .core import DeviceCfg, Rule, Series, Settings

COL_FOLDER, COL_NAME, COL_GROUP = 0, 1, 2  # the columns after these depend on the profile's devices
SORT_ROLE = Qc.Qt.ItemDataRole.UserRole + 5
ID_ROLE = Qc.Qt.ItemDataRole.UserRole + 6
CHECK = Qc.Qt.CheckState
GREY = Qg.QColor(140, 140, 140)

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
    """Only the Series name and Folder letter cells of a series row open an editor."""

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
    """Per-profile settings: devices, file types and conversion, ignore list."""

    def __init__(self, s: Settings, parent=None, adb_tools: Optional[dict] = None):
        super().__init__(parent)
        self.setWindowTitle(f"Settings - {s.name}")
        self.adb_tools = adb_tools or {}
        lay = Qw.QVBoxLayout(self)
        tabs = Qw.QTabWidget()
        lay.addWidget(tabs, 1)

        # ---- devices
        dev = Qw.QWidget()
        dl = Qw.QVBoxLayout(dev)
        dl.addWidget(Qw.QLabel(
            "Each device is a place to copy to. <b>Folder / drive</b>: a drive or folder on this PC (a pendrive, a "
            "backup disk). <b>Android phone</b>: over USB with adb. The <b>path inside</b> says where the files go "
            "below its folder: <b>{group}</b> is the folder letter of the series, <b>{series}</b> its name. "
            "Examples: <code>{group}/{series}</code> (A/Akane...), <code>{series}</code>, "
            "<code>Music/{series}</code>, or empty = straight into the folder."))
        dl.itemAt(0).widget().setWordWrap(True)
        self.devs = Qw.QTableWidget(0, 5)
        self.devs.setHorizontalHeaderLabels(["Name (the tick column)", "Type", "Folder / drive on the device",
                                             "Path inside it", "adb serial (only if 2+ phones)"])
        self.devs.horizontalHeader().setStretchLastSection(True)
        self.devs.setSelectionBehavior(Qw.QAbstractItemView.SelectionBehavior.SelectRows)
        self.devs.setSelectionMode(Qw.QAbstractItemView.SelectionMode.SingleSelection)
        for c, w in enumerate((170, 190, 280, 170, 150)):
            self.devs.setColumnWidth(c, w)
        dl.addWidget(self.devs, 1)
        row = Qw.QHBoxLayout()
        for text, fn in (("Add device", self._add), ("Remove", self._remove), ("Up", lambda: self._move(-1)),
                         ("Down", lambda: self._move(1)), ("Browse…", self._browse), ("Detect phone…", self._detect)):
            b = Qw.QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch()
        dl.addLayout(row)
        for d in s.devices:
            self._add_row(d)
        tabs.addTab(dev, "Devices")

        # ---- files and conversion
        f = Qw.QWidget()
        fl = Qw.QFormLayout(f)
        self.exts = Qw.QLineEdit(s.extensions)
        fl.addRow("File types to look for:", self.exts)
        self.loose = Qw.QComboBox()
        for key, label in (("album", "Album"), ("albumartist", "Album artist"), ("artist", "Artist"),
                           ("grouping", "Grouping"), ("none", "Nothing: all loose files are one group")):
            self.loose.addItem(label, key)
        self.loose.setCurrentIndex(max(0, self.loose.findData(s.loose_tag)))
        fl.addRow("Group loose files in the root by:", self.loose)
        self.preset = Qw.QComboBox()
        self.preset.addItem("Music: everything but MP3 becomes MP3", "music")
        self.preset.addItem("Custom: my own ffmpeg command (video, etc.)", "custom")
        self.preset.setCurrentIndex(max(0, self.preset.findData(s.preset)))
        fl.addRow("Conversion:", self.preset)
        self.m_box = Qw.QGroupBox("Music")
        ml = Qw.QFormLayout(self.m_box)
        self.quality = Qw.QComboBox()
        for key, label in (("320k", "MP3 320 kbps (constant, like your old .bat)"),
                           ("V0", "MP3 V0 (variable, ~245 kbps, usually smaller)"),
                           ("V2", "MP3 V2 (variable, ~190 kbps, smaller still)")):
            self.quality.addItem(label, key)
        self.quality.setCurrentIndex(max(0, self.quality.findData(s.quality)))
        ml.addRow("Quality:", self.quality)
        self.art = Qw.QCheckBox("Keep cover art inside the MP3")
        self.art.setChecked(s.keep_art)
        ml.addRow("", self.art)
        fl.addRow(self.m_box)
        self.c_box = Qw.QGroupBox("Custom conversion")
        cl = Qw.QFormLayout(self.c_box)
        self.conv_exts = Qw.QLineEdit(s.convert_exts)
        self.conv_exts.setPlaceholderText(".mp4")
        cl.addRow("Convert these types:", self.conv_exts)
        self.out_ext = Qw.QLineEdit(s.out_ext)
        self.out_ext.setMaximumWidth(100)
        cl.addRow("... into:", self.out_ext)
        self.args = Qw.QLineEdit(s.ffmpeg_args)
        cl.addRow("ffmpeg options:", self.args)
        self.sidecar = Qw.QLineEdit(s.sidecar_ext)
        self.sidecar.setMaximumWidth(100)
        self.sidecar.setPlaceholderText(".srt")
        cl.addRow("Add a file of the same name:", self.sidecar)
        hint = Qw.QLabel("ffmpeg runs as: <code>ffmpeg -i video [-i same-name.srt] <i>options</i> output</code>. "
                         "Other types in the list above are copied as they are.")
        hint.setWordWrap(True)
        cl.addRow(hint)
        fl.addRow(self.c_box)
        self.preset.currentIndexChanged.connect(self._preset_changed)
        self._preset_changed()
        tabs.addTab(f, "Files and conversion")

        # ---- ignore
        ig = Qw.QWidget()
        il = Qw.QVBoxLayout(ig)
        lab = Qw.QLabel("Files whose <b>name contains</b> any of these are left out (capitals do not matter). "
                        "One per line, e.g. <code>(Instrumental)</code>. Left-out files show in grey in the "
                        "<b>Omitted</b> column, where a click on one puts it back in.")
        lab.setWordWrap(True)
        il.addWidget(lab)
        self.ignore = Qw.QPlainTextEdit("\n".join(s.ignore))
        il.addWidget(self.ignore, 1)
        tabs.addTab(ig, "Ignore")

        # ---- pull from phone
        pu = Qw.QWidget()
        pl = Qw.QFormLayout(pu)
        lab2 = Qw.QLabel("The <b>Pull from phone</b> button (shown for custom-conversion profiles) copies the files "
                         "of this phone folder that are not in the profile's folder yet. Windows does not let "
                         "programs read a phone like a drive, so this goes through adb (USB debugging on).")
        lab2.setWordWrap(True)
        pl.addRow(lab2)
        self.pull_dir = Qw.QLineEdit(s.pull_dir)
        self.pull_dir.setPlaceholderText(core.PHONE_PULL_DEFAULT)
        pl.addRow("Folder on the phone:", self.pull_dir)
        pr = Qw.QHBoxLayout()
        self.pull_serial = Qw.QLineEdit(s.pull_serial)
        self.pull_serial.setPlaceholderText("blank = the only phone connected")
        pr.addWidget(self.pull_serial)
        bs = Qw.QPushButton("Pick connected phone…")
        bs.clicked.connect(self._pick_pull_serial)
        pr.addWidget(bs)
        pl.addRow("adb serial:", pr)
        tabs.addTab(pu, "Pull from phone")

        # ---- general
        form = Qw.QFormLayout()
        self.adb = Qw.QLineEdit(s.adb_path)
        self.adb.setPlaceholderText("blank = the adb that comes with this program")
        form.addRow("adb.exe (optional):", self.adb)
        lay.addLayout(form)
        bb = Qw.QDialogButtonBox(Qw.QDialogButtonBox.StandardButton.Ok | Qw.QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.resize(940, 600)

    # -- device table
    def _add_row(self, d: DeviceCfg) -> None:
        r = self.devs.rowCount()
        self.devs.insertRow(r)
        name = Qw.QTableWidgetItem(d.name)
        name.setData(ID_ROLE, d.id)
        self.devs.setItem(r, 0, name)
        combo = Qw.QComboBox()
        combo.addItem("Folder / drive on this PC", "folder")
        combo.addItem("Android phone (adb)", "adb")
        combo.setCurrentIndex(max(0, combo.findData(d.kind)))
        self.devs.setCellWidget(r, 1, combo)
        self.devs.setItem(r, 2, Qw.QTableWidgetItem(d.root))
        self.devs.setItem(r, 3, Qw.QTableWidgetItem(d.pattern))
        self.devs.setItem(r, 4, Qw.QTableWidgetItem(d.serial))

    def _add(self) -> None:
        self._add_row(DeviceCfg("", "New device", "folder", "", "{series}"))
        self.devs.selectRow(self.devs.rowCount() - 1)

    def _remove(self) -> None:
        r = self.devs.currentRow()
        if r >= 0:
            self.devs.removeRow(r)

    def _row_cfg(self, r: int) -> DeviceCfg:
        def txt(c):
            it = self.devs.item(r, c)
            return it.text().strip() if it else ""

        return DeviceCfg(self.devs.item(r, 0).data(ID_ROLE) or "", txt(0) or "Device",
                         self.devs.cellWidget(r, 1).currentData(), txt(2), txt(3), txt(4))

    def _set_row(self, r: int, d: DeviceCfg) -> None:
        for c, v in ((0, d.name), (2, d.root), (3, d.pattern), (4, d.serial)):
            self.devs.item(r, c).setText(v)
        self.devs.item(r, 0).setData(ID_ROLE, d.id)
        self.devs.cellWidget(r, 1).setCurrentIndex(max(0, self.devs.cellWidget(r, 1).findData(d.kind)))

    def _move(self, delta: int) -> None:
        r = self.devs.currentRow()
        t = r + delta
        if r < 0 or not (0 <= t < self.devs.rowCount()):
            return
        a, b = self._row_cfg(r), self._row_cfg(t)
        self._set_row(r, b)
        self._set_row(t, a)
        self.devs.selectRow(t)

    def _browse(self) -> None:
        r = self.devs.currentRow()
        if r < 0:
            return
        d = Qw.QFileDialog.getExistingDirectory(self, "Folder or drive", self.devs.item(r, 2).text())
        if d:
            self.devs.item(r, 2).setText(d)

    def _detect(self) -> None:
        r = self.devs.currentRow()
        if r < 0 or self.devs.cellWidget(r, 1).currentData() != "adb":
            Qw.QMessageBox.information(self, "Detect", "Select a device of type Android phone first.")
            return
        lister, detect = self.adb_tools.get("list"), self.adb_tools.get("detect")
        if not lister:
            return
        try:
            found = [d for d in lister(self.adb.text().strip()) if d[1] == "device"]
        except Exception as e:
            Qw.QMessageBox.warning(self, "Detect", f"adb did not work: {e}")
            return
        if not found:
            Qw.QMessageBox.information(self, "Detect", "No phone found. USB debugging on? Cable in? "
                                                       "Accept the prompt on the phone.")
            return
        serial = found[0][0]
        if len(found) > 1:
            labels = [f"{m or '?'}  ({sn})" for sn, _st, m in found]
            choice, ok = Qw.QInputDialog.getItem(self, "Which phone?", "Several are connected:", labels, 0, False)
            if not ok:
                return
            serial = found[labels.index(choice)][0]
        self.devs.item(r, 4).setText(serial if len(found) > 1 else "")
        path = detect(self.adb.text().strip(), serial) if detect else ""
        if path:
            self.devs.item(r, 2).setText(path)
        else:
            Qw.QMessageBox.information(self, "Detect", "Phone found, but no Music folder: type its folder by hand.")

    def _pick_pull_serial(self) -> None:
        lister = self.adb_tools.get("list")
        if not lister:
            return
        try:
            found = [d for d in lister(self.adb.text().strip()) if d[1] == "device"]
        except Exception as e:
            Qw.QMessageBox.warning(self, "Phone", f"adb did not work: {e}")
            return
        if not found:
            Qw.QMessageBox.information(self, "Phone", "No phone found. USB debugging on? Cable in? "
                                                      "Accept the prompt on the phone.")
            return
        labels = [f"{m or '?'}  ({sn})" for sn, _st, m in found]
        choice, ok = Qw.QInputDialog.getItem(self, "Which phone?", "Connected:", labels, 0, False)
        if ok:
            self.pull_serial.setText(found[labels.index(choice)][0])

    def _preset_changed(self) -> None:
        music = self.preset.currentData() == "music"
        self.m_box.setEnabled(music)
        self.c_box.setEnabled(not music)

    def apply(self, s: Settings) -> None:
        devices: list[DeviceCfg] = []
        for r in range(self.devs.rowCount()):
            d = self._row_cfg(r)
            if not d.id:
                d.id = core.new_device_id(devices + [x for x in s.devices if x.id], d.name)
            devices.append(d)
        s.devices = devices
        s.extensions = self.exts.text().strip() or core.AUDIO_EXTS_DEFAULT
        s.loose_tag = self.loose.currentData()
        s.preset = self.preset.currentData()
        s.quality = self.quality.currentData()
        s.keep_art = self.art.isChecked()
        s.convert_exts = self.conv_exts.text().strip()
        s.out_ext = self.out_ext.text().strip() or ".mkv"
        s.ffmpeg_args = self.args.text().strip()
        s.sidecar_ext = self.sidecar.text().strip()
        s.ignore = [ln.strip() for ln in self.ignore.toPlainText().splitlines() if ln.strip()]
        s.adb_path = self.adb.text().strip()
        s.pull_dir = self.pull_dir.text().strip()
        s.pull_serial = self.pull_serial.text().strip()


class OmittedDialog(Qw.QDialog):
    """The files of one series that an ignore string left out. Tick the ones that should be copied anyway."""

    def __init__(self, title: str, entries: list, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        lay = Qw.QVBoxLayout(self)
        lay.addWidget(Qw.QLabel("Left out because of an ignore string. Tick a file to copy it anyway "
                                "(a false positive); untick to leave it out again."))
        self.list = Qw.QListWidget()
        for key, match, included in entries:
            it = Qw.QListWidgetItem(f"{key}    [{match}]")
            it.setFlags(it.flags() | Qc.Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(CHECK.Checked if included else CHECK.Unchecked)
            it.setData(ID_ROLE, key)
            self.list.addItem(it)
        lay.addWidget(self.list, 1)
        bb = Qw.QDialogButtonBox(Qw.QDialogButtonBox.StandardButton.Ok | Qw.QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.resize(640, 420)

    def included(self) -> dict[str, bool]:
        return {self.list.item(i).data(ID_ROLE): self.list.item(i).checkState() == CHECK.Checked
                for i in range(self.list.count())}


class MainWindow(Qw.QMainWindow):
    def __init__(self, home: Optional[Path] = None):
        super().__init__()
        self.setWindowTitle(f"MusicSync {__version__}")
        self.resize(1250, 760)
        for base in (Path(getattr(sys, "_MEIPASS", "")), Path(__file__).parent):
            icon = base / "assets" / "musicsync.png"
            if icon.is_file():
                self.setWindowIcon(Qg.QIcon(str(icon)))
                break
        self.home = Path(home) if home else data_dir()
        self.home.mkdir(parents=True, exist_ok=True)
        self.pid = ""
        self.settings = Settings()
        self.rules: dict[str, Rule] = {}
        self.records: dict = {}
        self.rows: list[RowData] = []
        self._loading = False
        self._switching = False
        self._col_sig: Optional[tuple] = None
        self.worker: Optional[FuncWorker] = None
        self.dev_worker: Optional[FuncWorker] = None
        self.dlg: Optional[Qw.QProgressDialog] = None
        self.qs = Qc.QSettings("MusicSync", "MusicSync")
        self.dev_ids: list[str] = []
        self.c_dev: dict[str, int] = {}
        self.col_dev: dict[int, str] = {}
        self.headers: list[str] = []

        # ---- menus
        mb = self.menuBar()
        pm = mb.addMenu("&Profile")
        pm.addAction("&New profile…", self.new_profile)
        pm.addAction("&Rename profile…", self.rename_profile)
        pm.addAction("&Delete profile…", self.delete_profile)
        vm = mb.addMenu("&View")
        tm = vm.addMenu("&Theme")
        self.theme_group = Qg.QActionGroup(self)
        self.theme_actions: dict[str, Qg.QAction] = {}
        for key, label in (("system", "Follow Windows"), ("light", "Light"), ("dark", "Dark")):
            act = tm.addAction(label)
            act.setCheckable(True)
            act.triggered.connect(lambda _c=False, k=key: self.set_theme(k))
            self.theme_group.addAction(act)
            self.theme_actions[key] = act
        mode = str(self.qs.value("theme", "system"))
        if mode not in self.theme_actions:
            mode = "system"
        self.theme_actions[mode].setChecked(True)
        apply_theme(mode)

        # ---- top bar
        top = Qw.QHBoxLayout()
        self.profile_combo = Qw.QComboBox()
        self.profile_combo.setToolTip("Profile: its own folder, devices, conversion and ignore list")
        self.profile_combo.setMinimumWidth(130)
        self.profile_combo.currentIndexChanged.connect(self._profile_picked)
        self.root_label = Qw.QLabel()
        self.root_label.setTextInteractionFlags(Qc.Qt.TextInteractionFlag.TextSelectableByMouse)
        b_root = Qw.QPushButton("Choose folder…")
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
        self.b_pull = Qw.QPushButton("Pull from phone")
        self.b_pull.setToolTip("Copies the new files of the phone's folder (Settings > Pull from phone) into this "
                               "profile's folder. Nothing is deleted anywhere.")
        self.b_pull.clicked.connect(self.pull_phone)
        top.addWidget(Qw.QLabel("Profile:"))
        top.addWidget(self.profile_combo)
        top.addWidget(b_root)
        top.addWidget(self.b_pull)
        top.addWidget(self.root_label, 1)
        top.addWidget(b_scan)
        top.addWidget(self.filter)
        top.addWidget(self.show_combo)
        top.addWidget(self.show_hidden)

        # ---- tree (series -> folders -> files)
        self.table = Qw.QTreeWidget()
        self.table.setAlternatingRowColors(True)
        self.table.setUniformRowHeights(True)
        self.table.setSelectionMode(Qw.QAbstractItemView.SelectionMode.ExtendedSelection)
        h = self.table.header()
        h.setSectionResizeMode(Qw.QHeaderView.ResizeMode.Interactive)
        h.setSectionsMovable(True)
        h.setStretchLastSection(True)
        h.setContextMenuPolicy(Qc.Qt.ContextMenuPolicy.CustomContextMenu)
        h.customContextMenuRequested.connect(self._header_menu)
        self.table.setSortingEnabled(True)
        self.table.itemChanged.connect(self._item_changed)
        self.table.itemExpanded.connect(self._expanded)
        self.table.setExpandsOnDoubleClick(False)
        self.table.setItemDelegate(TreeDelegate(self))
        self.table.itemClicked.connect(self._clicked)
        self.table.setContextMenuPolicy(Qc.Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._tree_menu)
        self.nodes: dict = {}
        self._press_sel: Optional[list] = None
        self._keep_sel: Optional[list] = None
        self.table.viewport().installEventFilter(self)
        newest = Qw.QPushButton("Newest first")
        newest.setToolTip("Sort by last modified, newest at the top (or click any column header)")
        newest.clicked.connect(lambda: self.table.sortByColumn(self.c_mod, Qc.Qt.SortOrder.DescendingOrder))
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
            "Tick the devices for each series, then Sync. Nothing is ever deleted; existing files are never overwritten.")

        geo = self.qs.value("geometry")
        if geo:
            self.restoreGeometry(geo)
        core.migrate_legacy(self.home)
        profs = core.list_profiles(self.home)
        if not profs:
            core.create_profile(self.home, "Music", Settings())
            profs = core.list_profiles(self.home)
        ids = [p[0] for p in profs]
        want = str(self.qs.value("profile", ""))
        self._fill_profile_combo(want if want in ids else ids[0])
        self.load_profile(want if want in ids else ids[0])

    # ------------------------------------------------------------------ theme
    def set_theme(self, mode: str) -> None:
        self.qs.setValue("theme", mode)
        self.theme_actions[mode].setChecked(True)
        apply_theme(mode)

    # ------------------------------------------------------------------ profiles
    @property
    def settings_path(self) -> Path:
        return core.profile_dir(self.home, self.pid) / "settings.json"

    @property
    def rules_path(self) -> Path:
        return core.profile_dir(self.home, self.pid) / "rules.json"

    @property
    def status_path(self) -> Path:
        return core.profile_dir(self.home, self.pid) / "status.json"

    def _fill_profile_combo(self, select: str) -> None:
        self._switching = True
        self.profile_combo.clear()
        for pid, name in core.list_profiles(self.home):
            self.profile_combo.addItem(name, pid)
        self.profile_combo.setCurrentIndex(max(0, self.profile_combo.findData(select)))
        self._switching = False

    def _profile_picked(self, _i: int) -> None:
        if self._switching or self.worker is not None:
            return
        pid = self.profile_combo.currentData()
        if pid and pid != self.pid:
            self.save_all()
            self.load_profile(pid)

    def save_all(self) -> None:
        if not self.pid:
            return
        core.save_rules(self.rules_path, self.rules)
        self.settings.save(self.settings_path)
        self._save_records()

    def load_profile(self, pid: str) -> None:
        self.pid = pid
        self.qs.setValue("profile", pid)
        self.settings = Settings.load(self.settings_path)
        self.rules = core.load_rules(self.rules_path)
        self.records = self._load_records()
        self.rows = []
        self._show_root()
        self.fill_table()
        self.setWindowTitle(f"MusicSync {__version__} - {self.settings.name}")
        self.b_pull.setHidden(self.settings.preset != "custom")  # for the video-style profiles
        if self.settings.root and Path(self.settings.root).is_dir():
            Qc.QTimer.singleShot(200, self.rescan)  # the device check follows the scan
        else:
            Qc.QTimer.singleShot(300, self.check_devices)

    def create_profile(self, name: str, kind: str) -> str:
        self.save_all()
        pid = core.create_profile(self.home, name, core.template_settings(kind, name, self.settings))
        self._fill_profile_combo(pid)
        self.load_profile(pid)
        return pid

    def new_profile(self) -> None:
        name, ok = Qw.QInputDialog.getText(self, "New profile", "Name of the new profile (e.g. Dashcam):")
        if not ok or not name.strip():
            return
        labels = ["Music: convert to MP3, like the first profile", "Video: convert big recordings with ffmpeg",
                  "Copy of the current profile's settings"]
        choice, ok = Qw.QInputDialog.getItem(self, "New profile", "Start from:", labels, 0, False)
        if ok:
            self.create_profile(name.strip(), ("music", "video", "copy")[labels.index(choice)])

    def rename_profile(self) -> None:
        name, ok = Qw.QInputDialog.getText(self, "Rename profile", "New name:", text=self.settings.name)
        if ok and name.strip():
            self.settings.name = name.strip()
            self.settings.save(self.settings_path)
            self._fill_profile_combo(self.pid)
            self.setWindowTitle(f"MusicSync {__version__} - {self.settings.name}")

    def delete_profile(self) -> None:
        if len(core.list_profiles(self.home)) <= 1:
            Qw.QMessageBox.information(self, "MusicSync", "This is the only profile; there must be one.")
            return
        if Qw.QMessageBox.question(
                self, "Delete profile",
                f"Remove the profile '{self.settings.name}' from the list?\n\nOnly its settings are put aside "
                f"(in the data folder, name starting with _). Your music or video files and the devices are not "
                f"touched.") != Qw.QMessageBox.StandardButton.Yes:
            return
        self.save_all()
        old = self.pid
        core.retire_profile(self.home, old)
        nxt = core.list_profiles(self.home)[0][0]
        self._fill_profile_combo(nxt)
        self.load_profile(nxt)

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

    def _wanted_devs(self, r: "RowData") -> list[str]:
        return [d for d in self.dev_ids if r.rule.any_wanted(d)]

    def _sync_state(self, r: "RowData") -> tuple[str, int]:
        """('uptodate'|'pending'|'unchecked', files still to copy) from the last check of the devices.
        A record only counts while the series is unchanged (same newest file time and file count)."""
        rec = self.records.get(r.series.key)
        wanted = self._wanted_devs(r)
        if (not rec or rec.get("mtime") != r.series.mtime or rec.get("n") != len(r.series.files)
                or any(rec.get(d) is None for d in wanted)):
            return "unchecked", 0
        left = sum(rec[d] for d in wanted)
        return ("pending" if left else "uptodate"), left

    @staticmethod
    def _is_hidden(r: "RowData") -> bool:
        """Marked done by hand - and unchanged since (a new file makes the folder show up again)."""
        return r.rule.hidden and r.rule.hidden_mtime == r.series.mtime and r.rule.hidden_n == len(r.series.files)

    def _needs_group(self, r: "RowData") -> bool:
        cfgs = self.settings.device_map()
        return (not r.rule.group.strip()) and any(cfgs[d].uses_group() for d in self._wanted_devs(r) if d in cfgs)

    def _category(self, r: "RowData") -> str:
        wanted = bool(self._wanted_devs(r))
        if self._needs_group(r):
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

    # ------------------------------------------------------------------ columns (they depend on the devices)
    def _ensure_columns(self) -> None:
        devs = self.settings.devices
        sig = tuple((d.id, d.name) for d in devs) + (any(d.uses_group() for d in devs),)
        if sig == self._col_sig:
            return
        self._col_sig = sig
        self.dev_ids = [d.id for d in devs]
        self.c_dev = {d.id: 3 + i for i, d in enumerate(devs)}
        self.col_dev = {c: d for d, c in self.c_dev.items()}
        b = 3 + len(devs)
        (self.c_keep, self.c_omit, self.c_files, self.c_mod, self.c_created, self.c_done,
         self.c_status) = range(b, b + 7)
        self.headers = (["Folder in library", "Series name (on devices)", "Folder letter"] + [d.name for d in devs]
                        + ["Keep subfolders", "Omitted", "Files", "Modified", "Created", "Done (hide)", "Status"])
        self.table.setColumnCount(len(self.headers))
        self.table.setHeaderLabels(self.headers)
        widths = [330, 260, 100] + [max(60, 9 * len(d.name) + 30) for d in devs] + [110, 150, 150, 130, 130, 85, 190]
        for c, w in enumerate(widths):
            self.table.setColumnWidth(c, w)
        for c in range(len(self.headers)):
            self.table.setColumnHidden(c, False)
        self.table.setColumnHidden(self.c_keep, True)  # subfolders are ignored by default; column is optional
        self.table.setColumnHidden(COL_GROUP, not any(d.uses_group() for d in devs))
        self.table.sortByColumn(self.c_mod, Qc.Qt.SortOrder.DescendingOrder)  # newest first when opened

    # ------------------------------------------------------------------ helpers
    def _show_root(self) -> None:
        self.root_label.setText(self.settings.root or "(no folder chosen)")

    def logline(self, text: str) -> None:
        self.log.appendPlainText(text)
        try:  # also kept in a file next to the profiles: data/musicsync.log
            import datetime
            self.home.mkdir(parents=True, exist_ok=True)
            with open(self.home / "musicsync.log", "a", encoding="utf-8") as f:
                f.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S}  [{getattr(getattr(self, 'settings', None), 'name', '')}] {text}\n")
        except Exception:
            pass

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
        d = Qw.QFileDialog.getExistingDirectory(self, "Folder to read from", self.settings.root or "")
        if d:
            self.settings.root = d
            self.settings.save(self.settings_path)
            self._show_root()
            self.rescan()

    def rescan(self) -> None:
        root = Path(self.settings.root) if self.settings.root else None
        if not root or not root.is_dir():
            self.statusBar().showMessage("Choose the folder first.", 5000)
            return
        st = self.settings
        self.run_worker("Scanning the folder…", lambda w: core.scan_library(root, st), self._scanned,
                        cancellable=False)

    def _scanned(self, series: list[Series]) -> None:
        self.rows = []
        for s in series:
            rule = self.rules.get(s.key)
            is_new = rule is None
            if rule is None:
                name = s.key.replace("(loose) ", "", 1) if s.path is None else s.key
                rule = Rule(name=name, group=core.DEFAULT_GROUP, group_manual=True)
            self.rows.append(RowData(s, rule, is_new))
        self.fill_table()
        new = sum(1 for r in self.rows if r.is_new)
        self.logline(f"Scan: {len(self.rows)} series, {new} not set up yet.")
        Qc.QTimer.singleShot(0, self.check_devices)

    # -- omitted (ignored) files
    def _omit(self, r: "RowData", f: Path) -> str:
        return core.omitted_by(self.settings, r.rule, r.series, f)

    def _active(self, r: "RowData", files: list) -> list:
        return [f for f in files if not self._omit(r, f)]

    def _device_state(self, row: int, dev: str, files: list) -> "Qc.Qt.CheckState":
        rd = self.rows[row]
        act = self._active(rd, files)
        n = sum(1 for f in act if core.file_wanted(rd.rule, dev, rd.series, f))
        if n == 0:
            return CHECK.Unchecked
        return CHECK.Checked if n == len(act) else CHECK.PartiallyChecked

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

    def _files_text(self, r: "RowData") -> str:
        s = r.series
        act = self._active(r, s.files)
        conv = sum(1 for f in act if self.settings.is_convert(f))
        om = len(s.files) - len(act)
        return f"{len(act)}" + (f"  ({conv} to convert)" if conv else "") + (f"  +{om} omitted" if om else "")

    def _omit_text(self, r: "RowData") -> tuple[str, str]:
        gone = [f for f in r.series.files if self._omit(r, f)]
        back = sum(1 for f in r.series.files if core.ignore_match(self.settings, f.name)) - len(gone)
        if not gone and not back:
            return "", ""
        text = (f"{len(gone)} omitted" if gone else "") + (f"  (+{back} put back)" if back else "")
        tip = "\n".join(core.rel_key(r.series, f) for f in gone[:40]) + ("\n…" if len(gone) > 40 else "")
        return text.strip(), tip + "\n\nClick to see them and put any back."

    def _update_top_text(self, top: Qw.QTreeWidgetItem) -> None:
        node = self.nodes[top]
        r = self.rows[node.row]
        was = self._loading
        self._loading = True
        top.setText(self.c_files, self._files_text(r))
        text, tip = self._omit_text(r)
        top.setText(self.c_omit, text)
        top.setToolTip(self.c_omit, tip if text else "")
        self._loading = was

    def fill_table(self) -> None:
        self._ensure_columns()
        self._loading = True
        self.table.setSortingEnabled(False)
        self.table.clear()
        self.nodes = {}
        for i, r in enumerate(self.rows):
            s = r.series
            it = self._make_item(
                {COL_FOLDER: s.key, COL_NAME: r.rule.name, COL_GROUP: r.rule.group,
                 self.c_mod: fmt_time(s.mtime), self.c_created: fmt_time(s.ctime)},
                {COL_FOLDER: s.key.lower(), COL_NAME: r.rule.name.lower(), COL_GROUP: r.rule.group.lower(),
                 self.c_files: len(s.files), self.c_mod: s.mtime, self.c_created: s.ctime})
            it.setFlags(it.flags() | Qc.Qt.ItemFlag.ItemIsEditable)
            self.nodes[it] = Node("top", i, "", list(s.files))
            self.table.addTopLevelItem(it)
            it.addChild(Qw.QTreeWidgetItem(["…"]))  # placeholder so the arrow shows; real children on expand
            self._update_top_text(it)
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

    def _reset_children(self, top: Qw.QTreeWidgetItem) -> None:
        """Back to the closed state with the placeholder child (rebuilt when the folder is opened again)."""
        was = self._loading
        self._loading = True
        for ch in top.takeChildren():
            self._forget(ch)
        top.addChild(Qw.QTreeWidgetItem(["…"]))
        top.setExpanded(False)
        self._loading = was

    def _forget(self, it: Qw.QTreeWidgetItem) -> None:
        self.nodes.pop(it, None)
        for k in range(it.childCount()):
            self._forget(it.child(k))

    def _style_file_item(self, it: Qw.QTreeWidgetItem, r: "RowData", f: Path) -> None:
        """Grey and not tickable when an ignore string left the file out; says why in the Omitted column."""
        m = core.ignore_match(self.settings, f.name)
        omitted = bool(self._omit(r, f))
        fl = it.flags()
        if omitted:
            fl &= ~Qc.Qt.ItemFlag.ItemIsUserCheckable
        else:
            fl |= Qc.Qt.ItemFlag.ItemIsUserCheckable
        it.setFlags(fl)
        for c in range(self.table.columnCount()):
            if omitted:
                it.setForeground(c, Qg.QBrush(GREY))
            else:
                it.setData(c, Qc.Qt.ItemDataRole.ForegroundRole, None)
        if not m:
            it.setText(self.c_omit, "")
            it.setToolTip(self.c_omit, "")
        elif omitted:
            it.setText(self.c_omit, f"omitted: {m}")
            it.setToolTip(self.c_omit, "Click to copy this one anyway (a false positive)")
        else:
            it.setText(self.c_omit, "put back by hand")
            it.setToolTip(self.c_omit, "Click to leave it out again")

    def _build_children(self, top: Qw.QTreeWidgetItem, row: int) -> None:
        r = self.rows[row]
        s = r.series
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
                it = self._make_item({0: "📁 " + name, self.c_files: str(len(files)), self.c_mod: fmt_time(mt)},
                                     {0: "0" + name.lower(), self.c_files: len(files), self.c_mod: mt})
                self.nodes[it] = Node("dir", row, rel, files)
                parent.addChild(it)
                add(it, m[name], rel + "/")
            for name in sorted((k for k, v in m.items() if not isinstance(v, dict)), key=str.lower):
                f = m[name]
                mt, ct, size = stat(f)
                it = self._make_item(
                    {0: name, self.c_files: f"{f.suffix.lstrip('.').lower()}  {size / 1e6:.1f} MB",
                     self.c_mod: fmt_time(mt), self.c_created: fmt_time(ct)},
                    {0: "1" + name.lower(), self.c_files: size, self.c_mod: mt, self.c_created: ct})
                self.nodes[it] = Node("file", row, f"{prefix}{name}", [f])
                parent.addChild(it)
                self._style_file_item(it, r, f)

        add(top, tree, "")

    def _refresh_checks(self, top: Qw.QTreeWidgetItem) -> None:
        """Recompute the device ticks of a series row and of every opened folder/file below it."""
        was = self._loading
        self._loading = True

        def walk(it):
            node = self.nodes.get(it)
            if node:
                rd = self.rows[node.row]
                omitted = node.kind == "file" and bool(self._omit(rd, node.files[0]))
                for dev, col in self.c_dev.items():
                    if omitted:
                        it.setData(col, Qc.Qt.ItemDataRole.CheckStateRole, None)  # no box at all
                    else:
                        it.setCheckState(col, self._device_state(node.row, dev, node.files))
                if node.kind == "top":
                    it.setCheckState(self.c_keep, CHECK.Checked if rd.rule.keep_subs else CHECK.Unchecked)
                    it.setCheckState(self.c_done, CHECK.Checked if self._is_hidden(rd) else CHECK.Unchecked)
                elif node.kind == "dir":
                    it.setCheckState(self.c_keep, CHECK.Checked if core.keep_dir(rd.rule, node.rel) else CHECK.Unchecked)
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
        for c, title in enumerate(self.headers):
            act = menu.addAction(title)
            act.setCheckable(True)
            act.setChecked(not self.table.isColumnHidden(c))
            act.setData(c)
        chosen = menu.exec(h.mapToGlobal(pos))
        if chosen is not None:
            c = chosen.data()
            self.table.setColumnHidden(c, not self.table.isColumnHidden(c))

    def _clicked(self, it: Qw.QTreeWidgetItem, col: int) -> None:
        """Click on a folder name: open it with all its subfolders (click again to close).
        Click in the Omitted column: put a left-out file back (or look at the list of a series)."""
        if col == self.c_omit:
            self._omit_clicked(it)
            return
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

    def _rules_changed(self, r: "RowData") -> None:
        r.is_new = False
        self.rules[r.series.key] = r.rule
        core.save_rules(self.rules_path, self.rules)
        if self.records.pop(r.series.key, None) is not None:
            self._save_records()

    def _omit_clicked(self, it: Qw.QTreeWidgetItem) -> None:
        node = self.nodes.get(it)
        if not node:
            return
        r = self.rows[node.row]
        top = self._top_of(it)
        if node.kind == "file":
            f = node.files[0]
            if not core.ignore_match(self.settings, f.name):
                return
            key = core.rel_key(r.series, f)
            if r.rule.include_over.get(key):
                del r.rule.include_over[key]
            else:
                r.rule.include_over[key] = True
            self._rules_changed(r)
            self._loading = True
            self._style_file_item(it, r, f)
            self._loading = False
            self._update_top_text(top)
            self._refresh_checks(top)
            self.apply_filter()
        elif node.kind == "top":
            entries = []
            for f in r.series.files:
                m = core.ignore_match(self.settings, f.name)
                if m:
                    key = core.rel_key(r.series, f)
                    entries.append((key, m, bool(r.rule.include_over.get(key))))
            if not entries:
                return
            dlg = OmittedDialog(f"Left out in {r.series.key}", entries, self)
            if dlg.exec():
                for key, inc in dlg.included().items():
                    if inc:
                        r.rule.include_over[key] = True
                    else:
                        r.rule.include_over.pop(key, None)
                self._rules_changed(r)
                self._reset_children(top)
                self._update_top_text(top)
                self._refresh_checks(top)
                self.apply_filter()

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
        wanted = self._wanted_devs(r)
        if self._needs_group(r):
            msg, color = "Needs a folder letter (A-Z, #, !, …)", Qg.QColor(220, 60, 60)
        elif r.is_new and not wanted:
            msg, color = "NEW - tick where it goes", Qg.QColor(230, 150, 0)
        elif wanted:
            state, left = self._sync_state(r)
            partial = " (some files picked)" if any(r.rule.overs.get(d) for d in wanted) else ""
            if state == "uptodate":
                msg, color = "✓ up to date" + partial, Qg.QColor(40, 160, 70)
            elif state == "pending":
                msg, color = f"{left} to copy" + partial, Qg.QColor(230, 150, 0)
            else:
                msg, color = "not checked" + partial, GREY
        else:
            msg, color = "not synced", GREY
        if self._is_hidden(r):
            msg, color = "hidden (marked done)" + (f" · {msg}" if msg else ""), GREY
        elif r.rule.hidden:
            msg = "changed since you marked it done" + (f" · {msg}" if msg else "")
            color = Qg.QColor(230, 150, 0)
        top.setText(self.c_status, msg)
        top.setForeground(self.c_status, Qg.QBrush(color) if color else Qg.QBrush())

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

    def eventFilter(self, obj, ev) -> bool:
        """Remember what was selected when the mouse went down: ticking a box of a selected row must tick the
        whole selection, whatever the view does with the selection when the click ends."""
        if obj is self.table.viewport():
            t = ev.type()
            if t == Qc.QEvent.Type.MouseButtonPress and ev.button() == Qc.Qt.MouseButton.LeftButton:
                item = self.table.itemAt(ev.position().toPoint())
                sel = self.table.selectedItems()
                self._press_sel = sel if (item is not None and item in sel and len(sel) > 1) else None
            elif t == Qc.QEvent.Type.MouseButtonRelease:
                Qc.QTimer.singleShot(0, self._after_press)
        return super().eventFilter(obj, ev)

    def _after_press(self) -> None:
        """The view collapses a multi-selection to the clicked row when the mouse is released; after a tick the
        whole selection is put back, so every device can be ticked for the same rows."""
        keep, self._keep_sel = self._keep_sel, None
        self._press_sel = None
        if keep:
            self.table.blockSignals(True)
            try:
                for o in keep:
                    if o.treeWidget() is self.table:
                        o.setSelected(True)
            finally:
                self.table.blockSignals(False)

    def _tickable(self, it: Qw.QTreeWidgetItem) -> bool:
        node = self.nodes.get(it)
        if node is None or it.isHidden():
            return False
        return not (node.kind == "file" and self._omit(self.rows[node.row], node.files[0]))

    def _apply_tick(self, it: Qw.QTreeWidgetItem, dev: str, val: bool) -> None:
        node = self.nodes[it]
        rule = self.rows[node.row].rule
        if node.kind == "top":
            rule.ticks[dev] = val
            rule.over(dev).clear()
        else:
            over = rule.over(dev)
            for k in [k for k in over if k == node.rel or k.startswith(node.rel + "/")]:
                del over[k]
            over[node.rel] = val

    def _tick_changed(self, it: Qw.QTreeWidgetItem, node: Node, col: int) -> None:
        """A device box was clicked: do it for every selected row that it belongs to, in the same column."""
        dev = self.col_dev[col]
        val = it.checkState(col) == CHECK.Checked
        sel = self._press_sel or self.table.selectedItems()
        targets = [it]
        if it in sel and len(sel) > 1:
            targets += [o for o in sel if o is not it and self._tickable(o)]
            if self._press_sel:  # a real mouse click: put the selection back after the release
                self._keep_sel = list(sel)
        order = {"top": 0, "dir": 1, "file": 2}  # a series first, then the folders and files below it
        for o in sorted(targets, key=lambda x: order[self.nodes[x].kind]):
            self._apply_tick(o, dev, val)
        done_rows, tops = set(), []
        for o in targets:
            n = self.nodes[o]
            if n.row not in done_rows:
                done_rows.add(n.row)
                self._rules_changed(self.rows[n.row])
            t = self._top_of(o)
            if t not in tops:
                tops.append(t)
        for t in tops:
            self._refresh_checks(t)
        self.apply_filter()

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
            self._loading = True
            if col == COL_NAME:
                r.rule.name = text  # the folder letter is NOT touched: it only changes when you type one
            else:
                norm = core.normalize_group(text) or core.DEFAULT_GROUP  # emptied: back to the default
                r.rule.group, r.rule.group_manual = norm, True
                it.setText(COL_GROUP, norm)
            it.setData(col, SORT_ROLE, it.text(col).lower())
            self._loading = False
        elif col in self.col_dev:
            self._tick_changed(it, node, col)
            return
        elif col == self.c_keep:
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
        elif col == self.c_done:
            if node.kind != "top":
                return
            self._set_done([it], it.checkState(col) == CHECK.Checked)
            return
        else:
            return
        self._rules_changed(r)
        self._refresh_checks(top)
        self.apply_filter()

    # ------------------------------------------------------------------ settings / devices
    def _adb(self) -> str:
        return core.find_tool("adb", self.settings.adb_path)

    def pull_phone(self) -> None:
        s = self.settings
        if not s.pull_dir.strip():
            Qw.QMessageBox.information(self, "MusicSync", "Set the phone's folder in Settings > Pull from phone first.")
            return
        if not s.root or not Path(s.root).is_dir():
            Qw.QMessageBox.information(self, "MusicSync", "Choose the folder first: it is where the files from the phone go.")
            return
        adb, serial, remote, local = self._adb(), s.pull_serial, s.pull_dir.strip(), Path(s.root)
        fails: list[str] = []

        def work(w: FuncWorker):
            return core.pull_from_phone(adb, serial, remote, local, progress=lambda m, i, n: w.report(m, i, n),
                                        log=fails.append, should_cancel=lambda: w.cancelled)

        def done(res):
            for f in fails:
                self.logline(f)
            msg = (f"Pulled {res['pulled']} new files ({res['bytes'] / 1e6:.0f} MB), {res['updated']} updated "
                   f"(the size had changed), {res['skipped']} already here, {res['failed']} failed.")
            self.logline(msg)
            Qw.QMessageBox.information(self, "MusicSync", msg)
            self.rescan()

        self.run_worker("Pulling from the phone…", work, done, determinate=True)

    def open_settings(self) -> None:
        def lister(adb_override: str):
            return core.list_adb_devices(core.find_tool("adb", adb_override))

        def detect(adb_override: str, serial: str) -> str:
            return core.AdbPhone("", core.find_tool("adb", adb_override), serial).detect_music_dir()

        dlg = SettingsDialog(self.settings, self, {"list": lister, "detect": detect})
        if dlg.exec():
            self.apply_settings(lambda s: dlg.apply(s))

    def apply_settings(self, change: Callable[[Settings], None]) -> None:
        """Change the settings, save them, and redo what depends on them (columns, omitted files, a rescan)."""
        import json
        from dataclasses import asdict

        s = self.settings
        before_scan = (s.extensions, s.loose_tag, s.preset, s.convert_exts)
        before_all = json.dumps([asdict(d) for d in s.devices]) + json.dumps(
            [s.ignore, s.preset, s.out_ext, s.convert_exts, s.extensions, s.quality, s.ffmpeg_args], ensure_ascii=False)
        change(s)
        s.save(self.settings_path)
        after_all = json.dumps([asdict(d) for d in s.devices]) + json.dumps(
            [s.ignore, s.preset, s.out_ext, s.convert_exts, s.extensions, s.quality, s.ffmpeg_args], ensure_ascii=False)
        if before_all != after_all:
            self.records = {}  # what was counted on the devices may not be true any more
            self._save_records()
        self.b_pull.setHidden(s.preset != "custom")
        if before_scan != (s.extensions, s.loose_tag, s.preset, s.convert_exts) and s.root:
            self.rescan()
        else:
            self.fill_table()
        self.check_devices()

    def make_devices(self) -> dict[str, core.Device]:
        return {d.id: core.make_device(d, self._adb()) for d in self.settings.devices}

    def check_devices(self) -> None:
        """Background check of the devices. Has its own thread slot so it never blocks Sync."""
        if self.dev_worker is not None:
            return
        if not self.settings.devices:
            self.dev_label.setText("Devices: none yet - add them in Settings")
            return
        self.dev_label.setText("Devices: checking…")
        devs = self.make_devices()
        names = {d.id: d.name for d in self.settings.devices}
        w = FuncWorker(lambda _w: {k: d.available() for k, d in devs.items()})

        def done(res):
            self.dev_label.setText("   |   ".join(f"{names[k]}: {v[1]}" for k, v in res.items()))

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
        cfgs = self.settings.device_map()
        chosen = [(r.series, r.rule) for r in self.rows if any(r.rule.any_wanted(d) for d in cfgs)]
        if not chosen:
            Qw.QMessageBox.information(self, "MusicSync",
                                       "Nothing is ticked yet. Tick a device on a series, or open it and tick single files.")
            return None
        bad = [r.series.key for r in self.rows if self._needs_group(r)]
        if bad:
            Qw.QMessageBox.warning(self, "MusicSync",
                                   "These need a folder letter (a letter, #, or e.g. !Current Season):\n\n" + "\n".join(bad[:20]))
            return None
        if any(not r.name.strip() for _s, r in chosen):
            Qw.QMessageBox.warning(self, "MusicSync", "A ticked series has an empty name.")
            return None
        need = [d for d in cfgs if any(r.any_wanted(d) for _s, r in chosen)]
        for d in need:
            if not cfgs[d].root.strip():
                Qw.QMessageBox.warning(self, "MusicSync", f"Set the folder of '{cfgs[d].name}' in Settings first.")
                return None
        devs = self.make_devices()
        return chosen, {d: devs[d] for d in need}

    def _start_plan(self, chosen, used, then) -> None:
        st = self.settings

        def plan(w: FuncWorker):
            problems = []
            for k, d in used.items():
                ok, msg = d.available()
                if not ok:
                    problems.append(f"{d.name}: {msg}")
            if problems:
                return ("problem", problems)
            jobs: list = []
            skipped: list = []
            present = {d: 0 for d in used}
            per: dict = {}
            for i, (series, rule) in enumerate(chosen):
                if w.cancelled:
                    break
                w.report(f"Checking: {series.key}", i, len(chosen))
                j, p = core.make_plan([(series, rule)], used, st, skipped=skipped)
                jobs += j
                for k in present:
                    present[k] += p[k]
                cnt = {d: 0 for d in used}
                for x in j:
                    cnt[x.device] += 1
                per[series.key] = {d: (cnt[d] if rule.any_wanted(d) else None) for d in used}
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
        n_dev = {d: 0 for d in used}
        for j in jobs:
            n_dev[j.device] += 1
        conv = len({j.src for j in jobs if j.convert})
        names = {d: used[d].name for d in used}
        lines = [f"<b>{n_dev[d]}</b> files to <b>{names[d]}</b> (already there and left alone: {present[d]})"
                 for d in used]
        d = Qw.QDialog(self)
        d.setWindowTitle("Ready to copy")
        lay = Qw.QVBoxLayout(d)
        lay.addWidget(Qw.QLabel(
            "<br>".join(lines)
            + (f"<br>{conv} files will be converted ({self.settings.describe_conversion()})." if conv else "")
            + (f"<br><span style='color:#d08000'><b>{len(skipped)} files will be skipped</b>: another file already "
               f"has the same name once subfolders are ignored (listed at the end). Tick \"Keep subfolders\" on "
               f"that series to keep them apart.</span>" if skipped else "")))
        box = Qw.QPlainTextEdit("\n".join([f"[{names[j.device]}] {j.rel}" for j in jobs[:2000]]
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
        st = self.settings

        fails: list[str] = []

        def wrapped(w: FuncWorker):
            res = core.execute(jobs, used, st, tmp,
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
        self.save_all()
        self.qs.setValue("geometry", self.saveGeometry())
        e.accept()


def main(argv: Optional[list[str]] = None) -> int:
    app = Qw.QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName("MusicSync")
    win = MainWindow()
    win.show()
    return app.exec()
