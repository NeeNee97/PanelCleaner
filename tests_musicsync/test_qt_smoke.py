import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest

pytest.importorskip("PySide6")
from PySide6 import QtCore as Qc, QtWidgets as Qw

from musicsync.app import COL_CAR, COL_GROUP, COL_NAME, MainWindow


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


def test_scan_rules_persist(qapp, tmp_path):
    lib = tmp_path / "lib"
    (lib / "Yuru Yuri").mkdir(parents=True)
    (lib / "Yuru Yuri" / "01.mp3").write_bytes(b"x")
    (lib / "ゆるゆり").mkdir()
    (lib / "ゆるゆり" / "01.flac").write_bytes(b"x")
    home = tmp_path / "home"
    w = MainWindow(home=home)
    w.settings.root = str(lib)
    w.rescan()
    wait_idle(w, qapp)
    assert w.table.rowCount() == 2
    names = {w.table.item(i, 0).text(): i for i in range(2)}
    i = names["Yuru Yuri"]
    assert w.table.item(i, COL_GROUP).text() == "Y"
    assert "NEW" in w.table.item(i, 6).text()
    w.table.item(i, COL_CAR).setCheckState(Qc.Qt.CheckState.Checked)
    j = names["ゆるゆり"]
    assert w.table.item(j, COL_GROUP).text() == ""  # Japanese: cannot guess a letter
    w.table.item(j, COL_CAR).setCheckState(Qc.Qt.CheckState.Checked)
    assert "Needs" in w.table.item(j, 6).text()
    w.table.item(j, COL_GROUP).setText("Y")
    w.table.item(j, COL_NAME).setText("Yuru Yuri Japanese")
    w.close()

    w2 = MainWindow(home=home)
    w2.settings.root = str(lib)
    w2.rescan()
    wait_idle(w2, qapp)
    names = {w2.table.item(i, 0).text(): i for i in range(2)}
    k = names["ゆるゆり"]
    assert w2.table.item(k, COL_NAME).text() == "Yuru Yuri Japanese"
    assert w2.table.item(k, COL_CAR).checkState() == Qc.Qt.CheckState.Checked
    assert w2.table.item(k, 6).text() == ""
    w2.close()
