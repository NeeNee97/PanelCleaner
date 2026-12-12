"""Excel / CSV export laid out like the user's master script."""

from __future__ import annotations

import csv
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .model import Project, typeset_text

HEADERS = {
    "B": "Line",
    "C": "Speaker",
    "D": "ORIGINAL RAW",
    "E": "MY TRANSLATION",
    "F": "COMMENTS/CONTEXT",
    "G": "FONT",
    "H": "TYPESET",
}
WIDTHS = {"A": 3, "B": 9, "C": 22, "D": 70, "E": 70, "F": 55, "G": 8, "H": 60}


def _q(s: str) -> str:
    """Quote a string for use inside an Excel formula."""
    return '"' + s.replace('"', '""') + '"'


def build_workbook(project: Project) -> Workbook:
    wb = Workbook()
    ws = wb.active
    ws.title = "Script"

    bold = Font(bold=True)
    head_fill = PatternFill("solid", fgColor="D9E1F2")
    wrap_top = Alignment(wrap_text=True, vertical="top")

    # ---- character shorthand block (grows with the list) ----
    shorthands = [ln.strip() for ln in project.shorthands.splitlines() if ln.strip()]
    row = 1
    if shorthands:
        row = 3
        ws.cell(row=row, column=3, value="CHARACTER SHORTHANDS:").font = bold
        ws.merge_cells(start_row=row, start_column=3, end_row=row, end_column=4)
        for sh in shorthands:
            row += 1
            ws.cell(row=row, column=3, value=sh)
            ws.merge_cells(start_row=row, start_column=3, end_row=row, end_column=4)
        row += 2  # one blank row

    header_row = row
    for col, label in HEADERS.items():
        c = ws[f"{col}{header_row}"]
        c.value = label
        c.font = bold
        c.fill = head_fill
    first = header_row + 1

    # ---- data ----
    r = first
    for page_index, page in enumerate(project.pages):
        if not page.lines:
            continue
        if r > first:
            r += 1  # empty row between pages (it still carries the numbering formula)
        # page row: name in the raw column, copied into the translation column; no number
        ws[f"D{r}"] = page.name
        ws[f"E{r}"] = f"=D{r}"
        r += 1
        for ln in page.lines:
            ws[f"C{r}"] = ln.character.strip() or "?"
            ws[f"D{r}"] = ln.text
            ws[f"E{r}"] = ln.translation
            if ln.context:
                ws[f"F{r}"] = ln.context
            if ln.font:
                ws[f"G{r}"] = ln.font
            ws[f"H{r}"] = (
                f'=IF(E{r}="","",IF(G{r}="","",{_q(project.prefix)}&G{r})&E{r})'
            )
            r += 1
    last = max(r - 1, first)

    # line-number formula on every data row, as in the master script
    for rr in range(first, last + 1):
        ws[f"B{rr}"] = f'=IF(C{rr}<>"",COUNTA($C${first}:C{rr}),"")'
        for col in "DEFH":
            ws[f"{col}{rr}"].alignment = wrap_top
        ws[f"B{rr}"].alignment = Alignment(vertical="top", horizontal="center")

    for col, w in WIDTHS.items():
        ws.column_dimensions[col].width = w
    ws.freeze_panes = f"A{first}"
    return wb


def save_xlsx(project: Project, path: str | Path) -> None:
    build_workbook(project).save(str(path))


def save_csv(project: Project, path: str | Path) -> None:
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["Page", "Line", "Speaker", "ORIGINAL RAW", "MY TRANSLATION",
                    "COMMENTS/CONTEXT", "FONT", "TYPESET"])
        n = 0
        for page in project.pages:
            for ln in page.lines:
                n += 1
                w.writerow([page.name, n, ln.character.strip() or "?", ln.text, ln.translation,
                            ln.context, ln.font, typeset_text(ln.font, ln.translation, project.prefix)])


def typeset_lines(project: Project, page_index: int | None = None) -> list[str]:
    """The TYPESET column as plain strings (one per line), for pasting into the typesetting tool."""
    pages = project.pages if page_index is None else [project.pages[page_index]]
    out = []
    for p in pages:
        for ln in p.lines:
            t = typeset_text(ln.font, ln.translation, project.prefix)
            if t:
                out.append(t)
    return out
