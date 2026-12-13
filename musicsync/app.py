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

COL_FOLDER, COL_NAME, COL_GROUP, COL_CAR, COL_PHONE, COL_FILES, COL_STATUS = range(7)
HEADERS = ["Folder in library", "Series name (on devices)", "Car folder", "Car", "Phone", "Files", "Status"]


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
        self.rows: list[RowData] = []
        self._loading = False
        self.worker: Optional[FuncWorker] = None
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
        self.only_new = Qw.QCheckBox("Only new / not set up")
        self.only_new.toggled.connect(self.apply_filter)
        for w in (b_root, self.root_label):
            top.addWidget(w, 1 if w is self.root_label else 0)
        top.addWidget(b_scan)
        top.addWidget(self.filter)
        top.addWidget(self.only_new)

        # ---- table
        self.table = Qw.QTableWidget(0, len(HEADERS))
        self.table.setHorizontalHeaderLabels(HEADERS)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(Qw.QAbstractItemView.SelectionBehavior.SelectRows)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(Qw.QHeaderView.ResizeMode.Interactive)
        for c, w in zip(range(7), (300, 300, 110, 60, 60, 150, 180)):
            self.table.setColumnWidth(c, w)
        h.setStretchLastSection(True)
        self.table.itemChanged.connect(self._item_changed)

        # ---- bottom
        bottom = Qw.QHBoxLayout()
        self.dev_label = Qw.QLabel("Devices: …")
        b_dev = Qw.QPushButton("Check devices")
        b_dev.clicked.connect(self.check_devices)
        b_set = Qw.QPushButton("Settings…")
        b_set.clicked.connect(self.open_settings)
        self.b_sync = Qw.QPushButton("Sync…")
        self.b_sync.setDefault(True)
        self.b_sync.clicked.connect(self.sync)
        bottom.addWidget(self.dev_label, 1)
        bottom.addWidget(b_dev)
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
            Qc.QTimer.singleShot(200, self.rescan)
        Qc.QTimer.singleShot(400, self.check_devices)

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
                self.dlg.close()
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

    def fill_table(self) -> None:
        self._loading = True
        self.table.setRowCount(len(self.rows))
        for i, r in enumerate(self.rows):
            def item(text, editable=False, check=None):
                it = Qw.QTableWidgetItem(text)
                fl = Qc.Qt.ItemFlag.ItemIsEnabled | Qc.Qt.ItemFlag.ItemIsSelectable
                if editable:
                    fl |= Qc.Qt.ItemFlag.ItemIsEditable
                if check is not None:
                    fl |= Qc.Qt.ItemFlag.ItemIsUserCheckable
                    it.setCheckState(Qc.Qt.CheckState.Checked if check else Qc.Qt.CheckState.Unchecked)
                    it.setText("")
                it.setFlags(fl)
                return it

            self.table.setItem(i, COL_FOLDER, item(r.series.key))
            self.table.setItem(i, COL_NAME, item(r.rule.name, True))
            self.table.setItem(i, COL_GROUP, item(r.rule.group, True))
            self.table.setItem(i, COL_CAR, item("", check=r.rule.car))
            self.table.setItem(i, COL_PHONE, item("", check=r.rule.phone))
            n = len(r.series.files)
            conv = sum(1 for f in r.series.files if f.suffix.lower() != ".mp3")
            self.table.setItem(i, COL_FILES, item(f"{n}" + (f"  ({conv} to convert)" if conv else "")))
            self.table.setItem(i, COL_STATUS, item(""))
            self._update_status(i)
        self._loading = False
        self.apply_filter()

    def _update_status(self, i: int) -> None:
        r = self.rows[i]
        it = self.table.item(i, COL_STATUS)
        if r.rule.car and not r.rule.group.strip():
            msg, color = "Needs a car folder (A-Z, #, …)", Qg.QColor(220, 60, 60)
        elif r.is_new and not (r.rule.car or r.rule.phone):
            msg, color = "NEW - tick where it goes", Qg.QColor(230, 150, 0)
        elif r.rule.car or r.rule.phone:
            msg, color = "", None
        else:
            msg, color = "not synced", Qg.QColor(140, 140, 140)
        it.setText(msg)
        it.setForeground(Qg.QBrush(color) if color else Qg.QBrush())

    def apply_filter(self, *_):
        text = self.filter.text().strip().lower()
        only_new = self.only_new.isChecked()
        for i, r in enumerate(self.rows):
            hide = bool(text) and text not in r.series.key.lower() and text not in r.rule.name.lower()
            if only_new and not (r.is_new or (r.rule.car and not r.rule.group.strip())):
                hide = True
            self.table.setRowHidden(i, hide)

    def _item_changed(self, it: Qw.QTableWidgetItem) -> None:
        if self._loading:
            return
        i, c = it.row(), it.column()
        r = self.rows[i]
        if c == COL_NAME:
            r.rule.name = it.text().strip()
        elif c == COL_GROUP:
            r.rule.group = it.text().strip()
        elif c == COL_CAR:
            r.rule.car = it.checkState() == Qc.Qt.CheckState.Checked
        elif c == COL_PHONE:
            r.rule.phone = it.checkState() == Qc.Qt.CheckState.Checked
        else:
            return
        r.is_new = False
        self.rules[r.series.key] = r.rule
        core.save_rules(self.rules_path, self.rules)
        self._loading = True
        self._update_status(i)
        self._loading = False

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
        if self.worker is not None:
            return
        self.dev_label.setText("Devices: checking…")
        devs = self.make_devices()
        w = FuncWorker(lambda _w: {k: d.available() for k, d in devs.items()})

        def done(res):
            self.dev_label.setText("Car: " + res["Car"][1] + "   |   Phone: " + res["Phone"][1])

        self.worker = w
        w.done.connect(done)
        w.failed.connect(lambda e: self.dev_label.setText("Devices: check failed"))
        w.finished.connect(lambda: setattr(self, "worker", None))  # only after the thread has really ended
        w.start()

    # ------------------------------------------------------------------ sync
    def sync(self) -> None:
        if self.worker is not None:
            return
        chosen = [(r.series, r.rule) for r in self.rows if r.rule.car or r.rule.phone]
        if not chosen:
            Qw.QMessageBox.information(self, "MusicSync", "Nothing is ticked yet. Tick Car and/or Phone on some series.")
            return
        bad = [r.series.key for r in self.rows if r.rule.car and not r.rule.group.strip()]
        if bad:
            Qw.QMessageBox.warning(self, "MusicSync",
                                   "These need a car folder (a letter, #, or e.g. !Current Season):\n\n" + "\n".join(bad[:20]))
            return
        if any(not r.rule.name.strip() for _s, r in chosen):
            Qw.QMessageBox.warning(self, "MusicSync", "A ticked series has an empty name.")
            return
        devs = self.make_devices()
        need = {"Car": any(r.car for _s, r in chosen), "Phone": any(r.phone for _s, r in chosen)}
        if need["Phone"] and not self.settings.phone_music:
            Qw.QMessageBox.warning(self, "MusicSync", "Set the phone's Music folder in Settings first.")
            return
        used = {k: devs[k] for k, v in need.items() if v}

        def plan(w: FuncWorker):
            problems = []
            for k, d in used.items():
                ok, msg = d.available()
                if not ok:
                    problems.append(f"{k}: {msg}")
            if problems:
                return ("problem", problems)
            jobs, present = core.make_plan(chosen, used, lambda s: w.report(s), lambda: w.cancelled)
            return ("plan", jobs, present)

        self.run_worker("Checking what is already on the devices…", plan, lambda res: self._planned(res, used))

    def _planned(self, res, used) -> None:
        if res[0] == "problem":
            Qw.QMessageBox.warning(self, "MusicSync", "Cannot sync yet:\n\n" + "\n".join(res[1]))
            return
        _kind, jobs, present = res
        if not jobs:
            Qw.QMessageBox.information(self, "MusicSync",
                                       "Everything is already on the devices. Nothing to copy.")
            return
        per = {"Car": 0, "Phone": 0}
        for j in jobs:
            per[j.device] += 1
        conv = len({j.src for j in jobs if j.convert})
        d = Qw.QDialog(self)
        d.setWindowTitle("Ready to copy")
        lay = Qw.QVBoxLayout(d)
        lay.addWidget(Qw.QLabel(
            f"<b>{per['Car']}</b> files to the car pendrive, <b>{per['Phone']}</b> files to the phone.<br>"
            f"{conv} files will be converted to MP3 ({self.settings.quality}).<br>"
            f"Already there and left alone: car {present['Car']}, phone {present['Phone']}."))
        box = Qw.QPlainTextEdit("\n".join(f"[{j.device}] {j.rel}" for j in jobs[:2000]))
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
