import openpyxl

from mangascript.export import save_csv, save_xlsx, typeset_lines
from mangascript.model import Line, Page, Project, typeset_text


def make_project():
    p = Project(shorthands="S: Satoko = Kunoichi\nK: Kei")
    p.pages = [
        Page("a/001.png", [Line(text="あ", character="S", translation="are you ok", font="o"),
                           Line(text="い", translation="hi")]),
        Page("a/002.png", [Line(text="う", character="K", translation="yo")]),
    ]
    return p


def test_typeset():
    assert typeset_text("o", "are you ok") == "-oare you ok"
    assert typeset_text("", "hi") == "hi"
    assert typeset_text("o", "") == ""


def test_numbers_continue():
    assert make_project().global_start_numbers() == [1, 3]


def test_roundtrip(tmp_path):
    p = make_project()
    f = tmp_path / "x.msproj"
    p.save(f)
    q = Project.load(f)
    assert [len(x.lines) for x in q.pages] == [2, 1]
    assert q.pages[0].lines[0].font == "o"


def test_xlsx_header_scales(tmp_path):
    for shorthands in ("", "A: a", "A: a\nB: b\nC: c\nD: d\nE: e\nF: f\nG: g"):
        p = make_project()
        p.shorthands = shorthands
        out = tmp_path / "o.xlsx"
        save_xlsx(p, out)
        ws = openpyxl.load_workbook(out).active
        hdr = [r for r in range(1, 40) if ws.cell(r, 3).value == "Speaker"]
        assert len(hdr) == 1
        n = len([s for s in shorthands.splitlines() if s.strip()])
        if n:
            assert hdr[0] > n + 2
        assert any(str(ws.cell(r, 2).value or "").startswith("=IF(") for r in range(hdr[0] + 1, ws.max_row + 1))
        formulas = [ws.cell(r, 8).value for r in range(hdr[0] + 1, ws.max_row + 1) if ws.cell(r, 8).value]
        assert any("&" in str(f) for f in formulas)


def test_csv_and_typeset(tmp_path):
    p = make_project()
    save_csv(p, tmp_path / "o.csv")
    assert (tmp_path / "o.csv").read_text(encoding="utf-8-sig").count("\n") >= 3
    assert typeset_lines(p, 0)[0] == "-oare you ok"
