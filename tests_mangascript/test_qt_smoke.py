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
