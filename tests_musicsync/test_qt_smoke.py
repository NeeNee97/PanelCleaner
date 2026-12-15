import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest

pytest.importorskip("PySide6")
from PySide6 import QtCore as Qc, QtWidgets as Qw
from PySide6.QtGui import QPalette

from musicsync import app as app_mod
from musicsync.app import COL_FOLDER, COL_GROUP, COL_NAME, MainWindow
from musicsync.core import DeviceCfg

CHECK = Qc.Qt.CheckState


@pytest.fixture(scope="module")
def qapp():
    return Qw.QApplication.instance() or Qw.QApplication([])


def wait_idle(w, qapp):
    for _ in range(200):
        qapp.processEvents()
        if w.worker is None:
            break
        Qc.QThread.msleep(10)
    qapp.processEvents()


def tops(w):
    return {w.table.topLevelItem(i).text(0): w.table.topLevelItem(i) for i in range(w.table.topLevelItemCount())}


def make_lib(tmp_path):
    lib = tmp_path / "lib"
    (lib / "Yuru Yuri" / "S2").mkdir(parents=True)
    (lib / "Yuru Yuri" / "01.mp3").write_bytes(b"x")
    (lib / "Yuru Yuri" / "S2" / "02.mp3").write_bytes(b"x")
    (lib / "Yuru Yuri" / "S2" / "03.mp3").write_bytes(b"x")
    (lib / "ゆるゆり").mkdir()
    (lib / "ゆるゆり" / "01.flac").write_bytes(b"x")
    return lib


def test_scan_rules_persist(qapp, tmp_path):
    lib = make_lib(tmp_path)
    home = tmp_path / "home"
    w = MainWindow(home=home)
    w.settings.root = str(lib)
    w.rescan()
    wait_idle(w, qapp)
    t = tops(w)
    assert set(t) == {"Yuru Yuri", "ゆるゆり"}
    yy = t["Yuru Yuri"]
    assert yy.text(COL_GROUP) == "!Current Season" and "NEW" in yy.text(w.c_status)
    yy.setCheckState(w.c_dev["car"], CHECK.Checked)
    jp = t["ゆるゆり"]
    assert jp.text(COL_GROUP) == "!Current Season"
    jp.setCheckState(w.c_dev["car"], CHECK.Checked)
    assert "Needs" not in jp.text(w.c_status)
    jp.setText(COL_GROUP, "y")
    assert jp.text(COL_GROUP) == "Y"
    jp.setText(COL_GROUP, "!")  # shorthand
    assert jp.text(COL_GROUP) == "!Current Season"
    jp.setText(COL_NAME, "Yuru Yuri Japanese")
    w.close()

    w2 = MainWindow(home=home)
    w2.settings.root = str(lib)
    w2.rescan()
    wait_idle(w2, qapp)
    jp2 = tops(w2)["ゆるゆり"]
    assert jp2.text(COL_NAME) == "Yuru Yuri Japanese" and jp2.text(COL_GROUP) == "!Current Season"
    assert jp2.checkState(w2.c_dev["car"]) == CHECK.Checked and jp2.text(w2.c_status) == "not checked"
    w2.close()


def test_open_folder_and_pick_single_files(qapp, tmp_path):
    lib = make_lib(tmp_path)
    w = MainWindow(home=tmp_path / "home")
    w.settings.root = str(lib)
    w.rescan()
    wait_idle(w, qapp)
    yy = tops(w)["Yuru Yuri"]
    yy.setExpanded(True)
    qapp.processEvents()
    kids = {yy.child(i).text(0): yy.child(i) for i in range(yy.childCount())}
    assert "📁 S2" in kids and "01.mp3" in kids
    # tick only the single file 01.mp3 for the phone: series row becomes partial
    kids["01.mp3"].setCheckState(w.c_dev["phone"], CHECK.Checked)
    assert yy.checkState(w.c_dev["phone"]) == CHECK.PartiallyChecked
    rule = w.rows[0].rule if w.rows[0].series.key == "Yuru Yuri" else w.rows[1].rule
    assert rule.overs["phone"] == {"01.mp3": True} and not rule.ticked("phone")
    # tick the whole series for car, then untick the S2 folder
    yy.setCheckState(w.c_dev["car"], CHECK.Checked)
    kids["📁 S2"].setCheckState(w.c_dev["car"], CHECK.Unchecked)
    assert rule.ticked("car") and rule.overs["car"] == {"S2": False}
    assert yy.checkState(w.c_dev["car"]) == CHECK.PartiallyChecked
    assert "picked" in yy.text(w.c_status)
    w.close()


def test_sort_by_date(qapp, tmp_path):
    lib = make_lib(tmp_path)
    old = lib / "ゆるゆり" / "01.flac"
    os.utime(old, (1_000_000_000, 1_000_000_000))
    w = MainWindow(home=tmp_path / "home")
    w.settings.root = str(lib)
    w.rescan()
    wait_idle(w, qapp)
    w.table.sortByColumn(w.c_mod, Qc.Qt.SortOrder.DescendingOrder)
    assert w.table.topLevelItem(0).text(0) == "Yuru Yuri"
    w.table.sortByColumn(w.c_mod, Qc.Qt.SortOrder.AscendingOrder)
    assert w.table.topLevelItem(0).text(0) == "ゆるゆり"
    w.close()


def test_progress_dialog_really_closes(qapp, tmp_path):
    lib = make_lib(tmp_path)
    w = MainWindow(home=tmp_path / "home")
    w.show()
    w.settings.root = str(lib)
    w.rescan()
    wait_idle(w, qapp)
    for _ in range(30):  # a leftover "show after minimum duration" timer would fire in here
        qapp.processEvents()
        Qc.QThread.msleep(10)
    assert w.dlg is None
    assert not [x for x in qapp.topLevelWidgets() if isinstance(x, Qw.QProgressDialog) and x.isVisible()]
    w.close()


def test_sync_flow_copies_files(qapp, tmp_path, monkeypatch):
    lib = make_lib(tmp_path)
    drive = tmp_path / "E"
    drive.mkdir()
    w = MainWindow(home=tmp_path / "home")
    w.settings.root = str(lib)
    w.settings.devices = [DeviceCfg("car", "Car", "folder", str(drive), "{group}/{series}")]
    w.rescan()
    wait_idle(w, qapp)
    yy = tops(w)["Yuru Yuri"]
    yy.setText(COL_GROUP, "y")  # letters are typed by hand now
    yy.setCheckState(w.c_dev["car"], CHECK.Checked)
    shown = []
    monkeypatch.setattr(Qw.QDialog, "exec", lambda self: 1)  # "Copy" in the confirmation window
    monkeypatch.setattr(Qw.QMessageBox, "information", lambda *a, **k: shown.append(a[2]))
    monkeypatch.setattr(Qw.QMessageBox, "warning", lambda *a, **k: shown.append("WARN " + a[2]))
    w.sync()
    wait_idle(w, qapp)  # planning
    wait_idle(w, qapp)  # copying
    for _ in range(100):
        qapp.processEvents()
        Qc.QThread.msleep(10)
    assert (drive / "Y" / "Yuru Yuri" / "01.mp3").exists()
    assert (drive / "Y" / "Yuru Yuri" / "03.mp3").exists()  # subfolder S2 is ignored (flattened)
    assert not (drive / "Y" / "Yuru Yuri" / "S2").exists()
    assert any("3 copied" in str(x) for x in shown), shown
    # finished series is marked up to date and can be filtered out
    yy = tops(w)["Yuru Yuri"]
    assert yy.text(w.c_status).startswith("✓")
    w.show_combo.setCurrentIndex(w.show_combo.findData("hide_synced"))
    assert yy.isHidden() and not tops(w)["ゆるゆり"].isHidden()
    w.show_combo.setCurrentIndex(w.show_combo.findData("only_synced"))
    assert not yy.isHidden() and tops(w)["ゆるゆり"].isHidden()
    w.show_combo.setCurrentIndex(w.show_combo.findData("all"))
    # a new file arrives in the series: it is no longer "up to date"
    (lib / "Yuru Yuri" / "04.mp3").write_bytes(b"x")
    os.utime(lib / "Yuru Yuri" / "04.mp3", None)
    w.rescan()
    wait_idle(w, qapp)
    assert tops(w)["Yuru Yuri"].text(w.c_status).startswith("not checked")
    # Check contents (copies nothing) finds exactly that one file missing
    w.check_contents()
    wait_idle(w, qapp)
    for _ in range(50):
        qapp.processEvents()
        Qc.QThread.msleep(10)
    assert tops(w)["Yuru Yuri"].text(w.c_status).startswith("1 to copy")
    assert not (drive / "Y" / "Yuru Yuri" / "04.mp3").exists()
    w.close()


def test_click_opens_everything_and_no_editor(qapp, tmp_path):
    lib = make_lib(tmp_path)
    (lib / "Yuru Yuri" / "S2" / "deep").mkdir()
    (lib / "Yuru Yuri" / "S2" / "deep" / "09.mp3").write_bytes(b"x")
    w = MainWindow(home=tmp_path / "home")
    w.show()
    w.settings.root = str(lib)
    w.rescan()
    wait_idle(w, qapp)
    yy = tops(w)["Yuru Yuri"]
    w.table.itemClicked.emit(yy, COL_FOLDER)  # click on the folder name
    qapp.processEvents()
    assert yy.isExpanded()
    s2 = [yy.child(i) for i in range(yy.childCount()) if yy.child(i).text(0) == "📁 S2"][0]
    assert s2.isExpanded()  # subfolders opened too
    deep = [s2.child(i) for i in range(s2.childCount()) if "deep" in s2.child(i).text(0)][0]
    assert deep.isExpanded()
    w.table.itemClicked.emit(yy, COL_FOLDER)  # again: closes
    assert not yy.isExpanded()
    # the folder-name cell never opens an editor; Series name does
    opt = Qw.QStyleOptionViewItem()
    delegate = w.table.itemDelegate()
    assert delegate.createEditor(w.table.viewport(), opt, w.table.indexFromItem(yy, COL_FOLDER)) is None
    assert delegate.createEditor(w.table.viewport(), opt, w.table.indexFromItem(yy, COL_NAME)) is not None
    w.close()


def test_keep_subfolders_column(qapp, tmp_path):
    from musicsync import core

    lib = make_lib(tmp_path)
    w = MainWindow(home=tmp_path / "home")
    w.settings.root = str(lib)
    w.rescan()
    wait_idle(w, qapp)
    yy = tops(w)["Yuru Yuri"]
    rd = [r for r in w.rows if r.series.key == "Yuru Yuri"][0]
    s2 = [f for f in rd.series.files if f.name == "02.mp3"][0]
    assert core.dest_rel(w.settings, w.settings.devices[0], "n", "Y", rd.series, s2, rd.rule)[0].as_posix() == "Y/n/02.mp3"  # flattened by default
    yy.setCheckState(w.c_keep, CHECK.Checked)
    assert core.dest_rel(w.settings, w.settings.devices[0], "n", "Y", rd.series, s2, rd.rule)[0].as_posix() == "Y/n/S2/02.mp3"
    yy.setExpanded(True)
    qapp.processEvents()
    folder = [yy.child(i) for i in range(yy.childCount()) if yy.child(i).text(0) == "📁 S2"][0]
    folder.setCheckState(w.c_keep, CHECK.Unchecked)  # this one subfolder flattened again
    assert core.dest_rel(w.settings, w.settings.devices[0], "n", "Y", rd.series, s2, rd.rule)[0].as_posix() == "Y/n/02.mp3"
    w.close()


def test_manual_done_marks_and_ranges(qapp, tmp_path):
    lib = tmp_path / "lib"
    for i, name in enumerate(["A", "B", "C", "D"]):
        (lib / name).mkdir(parents=True)
        f = lib / name / "1.mp3"
        f.write_bytes(b"x")
        os.utime(f, (1_000_000_000 + i * 1000, 1_000_000_000 + i * 1000))
    w = MainWindow(home=tmp_path / "home")
    w.settings.root = str(lib)
    w.rescan()
    wait_idle(w, qapp)
    w.table.sortByColumn(w.c_mod, Qc.Qt.SortOrder.DescendingOrder)  # D, C, B, A
    t = tops(w)
    w._mark_range(t["B"], below=True)  # B and everything older (A)
    assert t["A"].isHidden() and t["B"].isHidden() and not t["C"].isHidden() and not t["D"].isHidden()
    assert t["A"].checkState(w.c_done) == CHECK.Checked
    w.show_hidden.setChecked(True)
    assert not t["A"].isHidden() and "hidden" in t["A"].text(w.c_status)
    w.show_hidden.setChecked(False)
    # a new file in a hidden folder makes it show up again
    (lib / "A" / "2.mp3").write_bytes(b"x")
    w.close()
    w2 = MainWindow(home=tmp_path / "home")  # marks are remembered
    w2.settings.root = str(lib)
    w2.rescan()
    wait_idle(w2, qapp)
    t2 = tops(w2)
    assert t2["B"].isHidden() and not t2["A"].isHidden()
    assert "changed since" in t2["A"].text(w2.c_status)
    w2.close()


def test_newest_first_is_the_default_when_opening(qapp, tmp_path):
    lib = tmp_path / "lib"
    for i, name in enumerate(["Old", "Mid", "New"]):
        (lib / name).mkdir(parents=True)
        f = lib / name / "1.mp3"
        f.write_bytes(b"x")
        os.utime(f, (1_000_000_000 + i * 5000, 1_000_000_000 + i * 5000))
    w = MainWindow(home=tmp_path / "home")
    w.settings.root = str(lib)
    w.rescan()
    wait_idle(w, qapp)
    assert [w.table.topLevelItem(i).text(0) for i in range(3)] == ["New", "Mid", "Old"]
    w.close()


def test_new_series_start_in_current_season_and_letters_are_manual(qapp, tmp_path):
    lib = make_lib(tmp_path)
    w = MainWindow(home=tmp_path / "home")
    w.settings.root = str(lib)
    w.rescan()
    wait_idle(w, qapp)
    jp = tops(w)["ゆるゆり"]
    assert jp.text(COL_GROUP) == "!Current Season"
    jp.setText(COL_NAME, "Yuru Yuri Japanese")  # renaming does not touch the letter any more
    assert jp.text(COL_GROUP) == "!Current Season"
    jp.setText(COL_GROUP, "q")
    assert jp.text(COL_GROUP) == "Q"
    jp.setText(COL_NAME, "Alpha")
    assert jp.text(COL_GROUP) == "Q"
    jp.setText(COL_GROUP, "")  # emptied: back to the default
    assert jp.text(COL_GROUP) == "!Current Season"
    w.close()


def test_ticking_one_box_ticks_the_whole_selection(qapp, tmp_path):
    lib = tmp_path / "lib"
    for n in "ABCD":
        (lib / n).mkdir(parents=True)
        (lib / n / "1.mp3").write_bytes(b"x")
    w = MainWindow(home=tmp_path / "home")
    w.settings.root = str(lib)
    w.rescan()
    wait_idle(w, qapp)
    t = tops(w)
    col = w.c_dev["car"]
    for n in "ABC":
        t[n].setSelected(True)
    t["B"].setCheckState(col, CHECK.Checked)  # clicked one of the selected series
    assert [t[n].checkState(col) for n in "ABCD"] == [CHECK.Checked] * 3 + [CHECK.Unchecked]
    rules = {r.series.key: r.rule for r in w.rows}
    assert [rules[n].ticks.get("car") for n in "ABCD"] == [True, True, True, None] or \
        [bool(rules[n].ticks.get("car")) for n in "ABCD"] == [True, True, True, False]
    t["A"].setCheckState(col, CHECK.Unchecked)  # and unticking works the same way
    assert [t[n].checkState(col) for n in "ABCD"] == [CHECK.Unchecked] * 4
    # a series that is not part of the selection only changes itself
    t["A"].setSelected(False), t["B"].setSelected(False), t["C"].setSelected(False)
    t["D"].setCheckState(col, CHECK.Checked)
    assert [t[n].checkState(col) for n in "ABCD"] == [CHECK.Unchecked] * 3 + [CHECK.Checked]
    w.close()


def make_fake_adb(tmp_path):
    """A stand-in for adb.exe (a Python script) that serves a folder as 'the phone'."""
    import sys
    script = tmp_path / "fakeadb.py"
    script.write_text(r"""
import os, sys, shutil
args = sys.argv[1:]
if args[:1] == ["-s"]:
    args = args[2:]
root = os.environ["FAKE_PHONE"]
def real(p):
    return os.path.join(root, p.lstrip("/"))
if args[0] == "shell":
    cmd = args[1]
    base = cmd.split("'")[1]
    out = []
    for d, _dirs, files in os.walk(real(base)):
        for f in files:
            full = os.path.join(d, f)
            ph = "/" + os.path.relpath(full, root).replace(os.sep, "/")
            out.append(("%d|%s" % (os.path.getsize(full), ph)) if "stat" in cmd else ph)
    if not out and not os.path.isdir(real(base)):
        sys.stderr.write("find: No such file or directory\n"); sys.exit(1)
    print("\n".join(out))
elif args[0] == "pull":
    rest = [a for a in args[1:] if a != "-a"]
    shutil.copyfile(real(rest[0]), rest[1])
""", encoding="utf-8")
    if os.name == "nt":
        return None
    wrapper = tmp_path / "adb"
    wrapper.write_text(f"#!/bin/sh\nexec {sys.executable} {script} \"$@\"\n")
    wrapper.chmod(0o755)
    return wrapper


def test_pull_from_phone_button(qapp, tmp_path, monkeypatch):
    adb = make_fake_adb(tmp_path)
    if adb is None:
        pytest.skip("needs a POSIX shell")
    phone = tmp_path / "phone"
    cam = phone / "storage/emulated/0/DCIM/OpenCamera"
    (cam / "sub").mkdir(parents=True)
    (cam / "VID_1.mp4").write_bytes(b"1111")
    (cam / "VID_1.srt").write_bytes(b"s")
    (cam / "sub" / "VID_2.mp4").write_bytes(b"22")
    monkeypatch.setenv("FAKE_PHONE", str(phone))
    shown = []
    monkeypatch.setattr(Qw.QMessageBox, "information", lambda *a, **k: shown.append(a[2]))
    dest = tmp_path / "dash"
    dest.mkdir()
    w = MainWindow(home=tmp_path / "home")
    w.settings.adb_path = str(adb)
    assert w.b_pull.isHidden()  # the Music profile has no pull button
    w.create_profile("Dashcam", "video")
    assert not w.b_pull.isHidden()
    w.settings.root = str(dest)
    w.settings.adb_path = str(adb)
    w.pull_phone()
    wait_idle(w, qapp)
    assert (dest / "VID_1.mp4").read_bytes() == b"1111" and (dest / "sub" / "VID_2.mp4").exists()
    assert "Pulled 3 new" in shown[-1]
    w.pull_phone()
    wait_idle(w, qapp)
    assert "Pulled 0 new" in shown[-1] and "3 already here" in shown[-1]
    (cam / "VID_1.mp4").write_bytes(b"11112222")  # grew: it was still being recorded
    w.pull_phone()
    wait_idle(w, qapp)
    assert "1 updated" in shown[-1] and (dest / "VID_1.mp4").read_bytes() == b"11112222"
    w.close()


def test_ignore_strings_and_omitted_column(qapp, tmp_path, monkeypatch):
    lib = tmp_path / "lib"
    (lib / "Series").mkdir(parents=True)
    for n in ("01. Song.mp3", "02. Song (Instrumental).mp3", "03. Song (Off Vocal).mp3"):
        (lib / "Series" / n).write_bytes(b"x")
    w = MainWindow(home=tmp_path / "home")
    w.settings.root = str(lib)
    w.settings.ignore = ["(Instrumental)", "(off vocal)"]
    w.rescan()
    wait_idle(w, qapp)
    top = tops(w)["Series"]
    assert top.text(w.c_omit) == "2 omitted" and "+2 omitted" in top.text(w.c_files) and top.text(w.c_files).startswith("1")
    top.setCheckState(w.c_dev["car"], CHECK.Checked)
    assert top.checkState(w.c_dev["car"]) == CHECK.Checked  # only the one file that is not left out counts
    top.setExpanded(True)
    qapp.processEvents()
    kids = {top.child(i).text(0): top.child(i) for i in range(top.childCount())}
    inst = kids["02. Song (Instrumental).mp3"]
    assert inst.text(w.c_omit).startswith("omitted") and not (inst.flags() & Qc.Qt.ItemFlag.ItemIsUserCheckable)
    assert kids["01. Song.mp3"].text(w.c_omit) == ""
    # a click on it puts it back (false positive) ...
    w.table.itemClicked.emit(inst, w.c_omit)
    assert inst.text(w.c_omit) == "put back by hand" and (inst.flags() & Qc.Qt.ItemFlag.ItemIsUserCheckable)
    rule = [r for r in w.rows if r.series.key == "Series"][0].rule
    assert rule.include_over == {"02. Song (Instrumental).mp3": True}
    assert top.text(w.c_omit).startswith("1 omitted") and "put back" in top.text(w.c_omit)
    # ... and another click leaves it out again
    w.table.itemClicked.emit(inst, w.c_omit)
    assert inst.text(w.c_omit).startswith("omitted") and rule.include_over == {}
    # the list of the series: tick one in the dialog
    def fake_exec(self):
        for i in range(self.list.count()):
            if "Off Vocal" in self.list.item(i).text():
                self.list.item(i).setCheckState(CHECK.Checked)
        return 1

    monkeypatch.setattr(app_mod.OmittedDialog, "exec", fake_exec)
    w.table.itemClicked.emit(top, w.c_omit)
    assert rule.include_over == {"03. Song (Off Vocal).mp3": True}
    assert top.text(w.c_omit).startswith("1 omitted")
    # changing the ignore list in the settings redoes everything and forgets old counts
    w.apply_settings(lambda s: setattr(s, "ignore", []))
    assert tops(w)["Series"].text(w.c_omit) == ""
    w.close()


def test_devices_are_generic_columns(qapp, tmp_path):
    lib = make_lib(tmp_path)
    a, b, c = (tmp_path / x for x in "abc")
    for d in (a, b, c):
        d.mkdir()
    w = MainWindow(home=tmp_path / "home")
    w.settings.root = str(lib)
    w.rescan()
    wait_idle(w, qapp)
    assert w.headers[3:5] == ["Car", "Phone"] and not w.table.isColumnHidden(COL_GROUP)
    devs = [DeviceCfg("a17", "A17", "folder", str(a), "{group}/{series}"),
            DeviceCfg("back", "Backup", "folder", str(b), "Music/{series}"),
            DeviceCfg("dash", "Dash", "folder", str(c), "")]
    w.apply_settings(lambda s: setattr(s, "devices", devs))
    wait_idle(w, qapp)
    assert w.headers[3:6] == ["A17", "Backup", "Dash"] and w.c_dev == {"a17": 3, "back": 4, "dash": 5}
    assert w.c_status == len(w.headers) - 1
    # only devices without {group} in the path: the folder-letter column disappears
    w.apply_settings(lambda s: setattr(s, "devices", [devs[1], devs[2]]))
    wait_idle(w, qapp)
    assert w.table.isColumnHidden(COL_GROUP) and w.headers[3:5] == ["Backup", "Dash"]
    yy = tops(w)["Yuru Yuri"]
    yy.setCheckState(w.c_dev["back"], CHECK.Checked)
    rule = [r for r in w.rows if r.series.key == "Yuru Yuri"][0].rule
    assert rule.ticks == {"back": True}
    assert "Needs" not in yy.text(w.c_status)  # no folder letter is needed for these devices
    w.close()


def test_profiles_are_separate_and_deleting_keeps_the_files(qapp, tmp_path, monkeypatch):
    from musicsync import core

    lib = make_lib(tmp_path)
    home = tmp_path / "home"
    w = MainWindow(home=home)
    w.settings.root = str(lib)
    w.rescan()
    wait_idle(w, qapp)
    tops(w)["Yuru Yuri"].setCheckState(w.c_dev["car"], CHECK.Checked)
    w.create_profile("Dashcam", "video")
    wait_idle(w, qapp)
    assert w.settings.preset == "custom" and w.settings.devices == [] and w.rows == []
    assert [w.profile_combo.itemText(i) for i in range(w.profile_combo.count())] == ["Dashcam", "Music"]
    assert w.headers[3] == "Keep subfolders"  # no device columns at all yet
    # back to Music: the tick is still there, independent of the other profile
    w.profile_combo.setCurrentIndex(w.profile_combo.findData("music"))
    assert w.settings.name == "Music" and w.pid == "music"
    w.settings.root = str(lib)
    w.rescan()
    wait_idle(w, qapp)
    assert tops(w)["Yuru Yuri"].checkState(w.c_dev["car"]) == CHECK.Checked
    # deleting a profile only puts its settings aside
    w.profile_combo.setCurrentIndex(w.profile_combo.findData("dashcam"))
    monkeypatch.setattr(Qw.QMessageBox, "question", lambda *a, **k: Qw.QMessageBox.StandardButton.Yes)
    w.delete_profile()
    assert [p[1] for p in core.list_profiles(home)] == ["Music"] and w.pid == "music"
    assert (home / "profiles" / "_dashcam" / "settings.json").exists()
    w.close()


def test_old_data_folder_becomes_the_music_profile(qapp, tmp_path):
    lib = make_lib(tmp_path)
    home = tmp_path / "home"
    home.mkdir()
    import json

    (home / "settings.json").write_text(json.dumps({"root": str(lib), "pendrive": "F:", "phone_music": "/storage/X/Music"}))
    (home / "rules.json").write_text(json.dumps(
        {"ゆるゆり": {"name": "Yuru Yuri Japanese", "group": "!Current Season", "car": True, "phone": False}}))
    w = MainWindow(home=home)
    w.rescan()
    wait_idle(w, qapp)
    assert w.pid == "music" and [d.id for d in w.settings.devices] == ["car", "phone"]
    jp = tops(w)["ゆるゆり"]
    assert jp.checkState(w.c_dev["car"]) == CHECK.Checked and jp.checkState(w.c_dev["phone"]) == CHECK.Unchecked
    assert jp.text(COL_NAME) == "Yuru Yuri Japanese" and jp.text(COL_GROUP) == "!Current Season"
    w.close()


def test_dark_theme_applies_and_is_remembered(qapp, tmp_path):
    w = MainWindow(home=tmp_path / "home")
    w.set_theme("dark")
    assert qapp.palette().color(QPalette.ColorRole.Window).lightness() < 80
    assert w.theme_actions["dark"].isChecked() and str(w.qs.value("theme")) == "dark"
    w.set_theme("light")
    assert qapp.palette().color(QPalette.ColorRole.Window).lightness() > 150
    w.set_theme("system")  # leave things as they were for the other tests
    w.close()



def test_log_is_written_to_a_file_and_selection_is_restored(qapp, tmp_path):
    lib = tmp_path / "lib"
    for n in "AB":
        (lib / n).mkdir(parents=True)
        (lib / n / "1.mp3").write_bytes(b"x")
    w = MainWindow(home=tmp_path / "home")
    w.settings.root = str(lib)
    w.rescan()
    wait_idle(w, qapp)
    assert "Scan: 2 series" in (tmp_path / "home" / "musicsync.log").read_text(encoding="utf-8")
    t = tops(w)
    t["A"].setSelected(True), t["B"].setSelected(True)
    w._press_sel = [t["A"], t["B"]]  # as if the mouse went down on a selected row
    t["A"].setCheckState(w.c_dev["car"], CHECK.Checked)
    t["A"].setSelected(False)  # what the view does on release
    w._after_press()
    assert t["A"].isSelected() and t["B"].isSelected()
    assert t["B"].checkState(w.c_dev["car"]) == CHECK.Checked
    w.close()
