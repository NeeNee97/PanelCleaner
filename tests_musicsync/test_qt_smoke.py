import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest

pytest.importorskip("PySide6")
from PySide6 import QtCore as Qc, QtWidgets as Qw

from musicsync.app import COL_CAR, COL_GROUP, COL_MOD, COL_NAME, COL_PHONE, COL_STATUS, MainWindow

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
    assert yy.text(COL_GROUP) == "Y" and "NEW" in yy.text(COL_STATUS)
    yy.setCheckState(COL_CAR, CHECK.Checked)
    jp = t["ゆるゆり"]
    assert jp.text(COL_GROUP) == ""
    jp.setCheckState(COL_CAR, CHECK.Checked)
    assert "Needs" in jp.text(COL_STATUS)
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
    assert jp2.checkState(COL_CAR) == CHECK.Checked and jp2.text(COL_STATUS) == "not checked"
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
    kids["01.mp3"].setCheckState(COL_PHONE, CHECK.Checked)
    assert yy.checkState(COL_PHONE) == CHECK.PartiallyChecked
    rule = w.rows[0].rule if w.rows[0].series.key == "Yuru Yuri" else w.rows[1].rule
    assert rule.phone_over == {"01.mp3": True} and not rule.phone
    # tick the whole series for car, then untick the S2 folder
    yy.setCheckState(COL_CAR, CHECK.Checked)
    kids["📁 S2"].setCheckState(COL_CAR, CHECK.Unchecked)
    assert rule.car and rule.car_over == {"S2": False}
    assert yy.checkState(COL_CAR) == CHECK.PartiallyChecked
    assert "picked" in yy.text(COL_STATUS)
    w.close()


def test_sort_by_date(qapp, tmp_path):
    lib = make_lib(tmp_path)
    old = lib / "ゆるゆり" / "01.flac"
    os.utime(old, (1_000_000_000, 1_000_000_000))
    w = MainWindow(home=tmp_path / "home")
    w.settings.root = str(lib)
    w.rescan()
    wait_idle(w, qapp)
    w.table.sortByColumn(COL_MOD, Qc.Qt.SortOrder.DescendingOrder)
    assert w.table.topLevelItem(0).text(0) == "Yuru Yuri"
    w.table.sortByColumn(COL_MOD, Qc.Qt.SortOrder.AscendingOrder)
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
    w.settings.pendrive = str(drive)
    w.rescan()
    wait_idle(w, qapp)
    yy = tops(w)["Yuru Yuri"]
    yy.setCheckState(COL_CAR, CHECK.Checked)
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
    assert (drive / "Y" / "Yuru Yuri" / "S2" / "03.mp3").exists()
    assert any("3 copied" in str(x) for x in shown), shown
    # finished series is marked up to date and can be filtered out
    yy = tops(w)["Yuru Yuri"]
    assert yy.text(COL_STATUS).startswith("✓")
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
    assert tops(w)["Yuru Yuri"].text(COL_STATUS).startswith("not checked")
    # Check contents (copies nothing) finds exactly that one file missing
    w.check_contents()
    wait_idle(w, qapp)
    for _ in range(50):
        qapp.processEvents()
        Qc.QThread.msleep(10)
    assert tops(w)["Yuru Yuri"].text(COL_STATUS).startswith("1 to copy")
    assert not (drive / "Y" / "Yuru Yuri" / "04.mp3").exists()
    w.close()
