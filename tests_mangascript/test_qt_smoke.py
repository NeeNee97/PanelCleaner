import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest

pytest.importorskip("PySide6")

from PySide6 import QtWidgets as Qw, QtGui as Qg, QtCore as Qc

from mangascript.app import MainWindow
from mangascript.model import Line, Page


@pytest.fixture(scope="module")
def qapp():
    return Qw.QApplication.instance() or Qw.QApplication([])


def make_image(path):
    img = Qg.QImage(400, 600, Qg.QImage.Format.Format_RGB32)
    img.fill(Qg.QColor("white"))
    img.save(str(path))


def test_window_flow(qapp, tmp_path):
    a, b = tmp_path / "001.png", tmp_path / "002.png"
    make_image(a)
    make_image(b)
    w = MainWindow(data_dir=tmp_path / "data")
    w.project.pages = [
        Page(str(a), [Line(text="一", box=(10, 10, 100, 100)), Line(text="二", box=(150, 10, 250, 100)),
                      Line(text="三", box=(10, 200, 100, 300))]),
        Page(str(b), [Line(text="四")]),
    ]
    w.refresh_all()
    assert w.model.rowCount() == 3 and w.model.start_number == 1

    # add blank row and edit
    w.table.setCurrentIndex(w.model.index(0, 2))
    w.table.insert_blank(False)
    assert w.model.rowCount() == 4
    w.table.closePersistentEditor(w.table.currentIndex())
    assert w.model.setData(w.model.index(1, 3), "hello")
    # numbering continues on page 2
    w.select_page(1)
    assert w.model.start_number == 5
    w.select_page(0)

    # delete + undo
    w.table.setCurrentIndex(w.model.index(1, 2))
    w.delete_rows()
    assert w.model.rowCount() == 3
    w.undo()
    assert w.model.rowCount() == 4

    # click to order: pick the last two first
    w.a_order.setChecked(True)
    w.toggle_order()
    w._order_clicked(3)
    w._order_clicked(2)
    w.finish_order()
    assert [ln.text for ln in w.project.pages[0].lines][:2] == ["三", "二"]
    assert w.model.rowCount() == 4

    # row move
    w.model.move_row(0, 2)

    # save / load
    proj = tmp_path / "t.msproj"
    w.project.path = str(proj)
    assert w.save_project()
    w2 = MainWindow(data_dir=tmp_path / "data2")
    w2.load_project(str(proj))
    assert len(w2.project.pages) == 2
    w.dirty = False
    w2.dirty = False
    w.close()
    w2.close()


def test_pageview_zoom(qapp, tmp_path):
    from mangascript.pageview import PageView

    img = tmp_path / "p.png"
    make_image(img)
    v = PageView()
    v.resize(300, 300)
    assert v.set_image(str(img))
    before = v.transform().m11()
    v.zoom(2.0)
    assert v.transform().m11() > before


def _editor(w, row, col):
    idx = w.model.index(row, col)
    w.table.setCurrentIndex(idx)
    qapp = Qw.QApplication.instance()
    for _ in range(5):
        qapp.processEvents()
    ed = w.table.indexWidget(idx)
    assert ed is not None, "editor should open as soon as a cell becomes current"
    return ed


def test_keyboard_flow(qapp, tmp_path):
    from PySide6.QtTest import QTest

    from mangascript.model import COLUMN_KEYS

    a = tmp_path / "001.png"
    make_image(a)
    w = MainWindow(data_dir=tmp_path / "data")
    w.project.shorthands = "S: Satoko\n4-koma title: x"
    w.project.pages = [Page(str(a), [Line(text="一"), Line(text="二"), Line(text="三")])]
    w.refresh_all()
    w.show()
    tcol = COLUMN_KEYS.index("translation")
    ccol = COLUMN_KEYS.index("character")

    # Enter commits (text kept) and moves down in the same column
    ed = _editor(w, 0, tcol)
    ed.setPlainText("hello")
    QTest.keyClick(ed, Qc.Qt.Key.Key_Return)
    qapp.processEvents()
    assert w.project.pages[0].lines[0].translation == "hello"
    assert w.table.currentIndex().row() == 1 and w.table.currentIndex().column() == tcol
    assert w.table.indexWidget(w.table.currentIndex()) is not None

    # Down arrow moves on without Enter
    ed = w.table.indexWidget(w.table.currentIndex())
    QTest.keyClick(ed, Qc.Qt.Key.Key_Down)
    qapp.processEvents()
    assert w.table.currentIndex().row() == 2

    # Symbol shortcut Ctrl+1 inserts the heart
    ed = w.table.indexWidget(w.table.currentIndex())
    ed.setPlainText("hi")
    ed.moveCursor(Qg.QTextCursor.MoveOperation.End)
    QTest.keyClick(ed, Qc.Qt.Key.Key_1, Qc.Qt.KeyboardModifier.ControlModifier)
    assert ed.toPlainText().endswith("♥")

    # Speaker: one-letter code typed as is; "4" + Enter completes the long shorthand
    ed = _editor(w, 1, ccol)
    QTest.keyClicks(ed, "4")
    QTest.keyClick(ed, Qc.Qt.Key.Key_Return)
    qapp.processEvents()
    assert w.project.pages[0].lines[1].character == "4-koma title"
    ed = _editor(w, 0, ccol)
    QTest.keyClicks(ed, "s")
    QTest.keyClick(ed, Qc.Qt.Key.Key_Return)
    qapp.processEvents()
    assert w.project.pages[0].lines[0].character == "S"
    w.dirty = False
    w.close()


def test_order_click_outside_applies(qapp, tmp_path):
    a = tmp_path / "001.png"
    make_image(a)
    w = MainWindow(data_dir=tmp_path / "data")
    w.project.pages = [Page(str(a), [Line(text="一", box=(10, 10, 100, 100)),
                                     Line(text="二", box=(150, 10, 250, 100))])]
    w.refresh_all()
    w.a_order.setChecked(True)
    w.toggle_order()
    w.view.order_clicked.emit(1)
    w.view.order_finish.emit()  # what a click on empty space emits
    assert [ln.text for ln in w.project.pages[0].lines] == ["二", "一"]
    assert not w.a_order.isChecked()
    w.dirty = False
    w.close()


def test_quick_set_panel(qapp, tmp_path):
    a = tmp_path / "001.png"
    make_image(a)
    w = MainWindow(data_dir=tmp_path / "data")
    w.project.shorthands = "S: Satoko = Kunoichi\nK: Kei"
    w.project.fonts = "o: Wild Words\nb: Bold"
    w.project.pages = [Page(str(a), [Line(text="一"), Line(text="二"), Line(text="三")])]
    w.refresh_all()
    w.show()
    from mangascript.model import COLUMN_KEYS

    _editor(w, 0, COLUMN_KEYS.index("translation"))
    w.a_quick.setChecked(True)
    w.toggle_quick()
    assert w.quick.speakers.count() == 2 and w.quick.fonts.count() == 2
    w.quick.speakers.itemClicked.emit(w.quick.speakers.item(1))  # K
    qapp.processEvents()
    assert w.project.pages[0].lines[0].character == "K"
    assert w.table.currentIndex().row() == 0  # font still empty: stays on the row
    w.quick.fonts.itemClicked.emit(w.quick.fonts.item(0))  # o -> row complete
    qapp.processEvents()
    assert w.project.pages[0].lines[0].font == "o"
    assert w.table.currentIndex().row() == 1  # now moved down
    assert w.table.currentIndex().column() == w._quick_col()
    # skip button: go down without filling
    w.quick.skip_btn.click()
    qapp.processEvents()
    assert w.table.currentIndex().row() == 2
    w.quick.fonts.itemClicked.emit(w.quick.fonts.item(1))  # b on the last row
    qapp.processEvents()
    assert w.project.pages[0].lines[2].font == "b" and w.table.currentIndex().row() == 2
    assert w.project.pages[0].lines[1].character == ""  # skipped row left untouched
    # saved in the project file
    proj = tmp_path / "q.msproj"
    w.project.path = str(proj)
    w.save_project()
    from mangascript.model import Project

    assert Project.load(proj).fonts.startswith("o: Wild")
    w.dirty = False
    w.close()


def test_theme(qapp, tmp_path):
    from mangascript.app import apply_theme

    apply_theme("dark")
    assert qapp.palette().window().color().lightness() < 100
    apply_theme("light")
    assert qapp.palette().window().color().lightness() > 150
    apply_theme("system")
    w = MainWindow(data_dir=tmp_path / "data")
    w.set_theme("dark")
    assert w.theme_actions["dark"].isChecked()
    w.set_theme("system")
    w.dirty = False
    w.close()
