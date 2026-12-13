"""Data model for a MangaScript project: pages, script lines, and the project file."""

from __future__ import annotations

import copy
import json
import os
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Optional

PROJECT_VERSION = 1
DEFAULT_PREFIX = "-"
DEFAULT_SYMBOLS = "1: ♥\n2: ♡\n3: ★\n4: ☆\n5: ♪\n6: ～\n7: ！？"

# Columns of the editor table, in their default order. (key, header, default width in px)
COLUMNS = [
    ("number", "Line", 60),
    ("character", "Speaker", 110),
    ("text", "Original (OCR)", 320),
    ("translation", "My translation", 320),
    ("context", "Comments / context", 260),
    ("font", "Font", 60),
]
COLUMN_KEYS = [c[0] for c in COLUMNS]
EDITABLE_KEYS = {"character", "text", "translation", "context", "font"}


@dataclass
class Line:
    """One row of the script: one bubble / piece of text."""

    text: str = ""  # ORIGINAL RAW (the OCR output, editable)
    character: str = ""
    translation: str = ""
    context: str = ""
    font: str = ""  # typesetting font code, e.g. "o"
    box: Optional[tuple[int, int, int, int]] = None  # x1, y1, x2, y2 in image pixels, None = no box

    def to_json(self) -> dict:
        d = asdict(self)
        d["box"] = list(self.box) if self.box else None
        return d

    @staticmethod
    def from_json(d: dict) -> "Line":
        box = d.get("box")
        return Line(
            text=str(d.get("text", "")),
            character=str(d.get("character", "")),
            translation=str(d.get("translation", "")),
            context=str(d.get("context", "")),
            font=str(d.get("font", "")),
            box=tuple(int(v) for v in box) if box else None,
        )

    def copy(self) -> "Line":
        return Line(self.text, self.character, self.translation, self.context, self.font, self.box)


@dataclass
class Page:
    path: str  # absolute path of the image on this machine
    lines: list[Line] = field(default_factory=list)

    @property
    def name(self) -> str:
        return Path(self.path).name

    def snapshot(self) -> list[Line]:
        return [ln.copy() for ln in self.lines]

    def restore(self, snap: list[Line]) -> None:
        self.lines = [ln.copy() for ln in snap]


@dataclass
class Project:
    pages: list[Page] = field(default_factory=list)
    shorthands: str = ""  # one per line, e.g. "S: Kusagakure Satoko = Kunoichi"
    prefix: str = DEFAULT_PREFIX  # typeset text = prefix + font + translation
    reading_order: str = "manga"  # "manga" (right to left), "comic" or "auto"
    path: Optional[str] = None  # where the project file lives
    symbols: str = DEFAULT_SYMBOLS  # one per line, "1: ♥" -> Ctrl+1 inserts ♥
    fonts: str = ""  # typesetting font codes, one per line, e.g. "o: Wild Words"

    # ---- numbering ----
    def global_start_numbers(self) -> list[int]:
        """Line number of the first line of each page (numbering continues across pages)."""
        out, n = [], 1
        for p in self.pages:
            out.append(n)
            n += len(p.lines)
        return out

    def shorthand_keys(self) -> list[str]:
        keys = []
        for raw in self.shorthands.splitlines():
            raw = raw.strip()
            if not raw:
                continue
            key = raw.split(":", 1)[0].strip()
            if key and key not in keys:
                keys.append(key)
        return keys

    @staticmethod
    def _keys_of(text: str) -> list[str]:
        keys = []
        for raw in text.splitlines():
            key = raw.strip().split(":", 1)[0].strip()
            if key and key not in keys:
                keys.append(key)
        return keys

    def font_keys(self) -> list[str]:
        return self._keys_of(self.fonts)

    def symbol_map(self) -> dict[str, str]:
        """{digit: text to insert} from the symbols list."""
        out: dict[str, str] = {}
        for raw in self.symbols.splitlines():
            if ":" not in raw:
                continue
            key, val = raw.split(":", 1)
            key, val = key.strip().lower(), val.strip()
            if len(key) == 1 and key.isdigit() and val:
                out[key] = val
        return out

    # ---- file io ----
    def to_json(self, base_dir: Optional[Path] = None) -> dict:
        def rel(p: str) -> str:
            if base_dir:
                try:
                    return os.path.relpath(p, base_dir)
                except ValueError:  # different drive on Windows
                    pass
            return p

        return {
            "version": PROJECT_VERSION,
            "shorthands": self.shorthands,
            "prefix": self.prefix,
            "reading_order": self.reading_order,
            "symbols": self.symbols,
            "fonts": self.fonts,
            "pages": [
                {"path": rel(p.path), "abs_path": p.path, "lines": [ln.to_json() for ln in p.lines]}
                for p in self.pages
            ],
        }

    def save(self, path: Optional[str | Path] = None) -> Path:
        target = Path(path or self.path or "")
        if not str(target):
            raise ValueError("no project path")
        self.path = str(target)
        data = self.to_json(target.parent)
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, target)
        return target

    @staticmethod
    def load(path: str | Path) -> "Project":
        path = Path(path)
        data = json.loads(path.read_text(encoding="utf-8"))
        proj = Project(
            shorthands=str(data.get("shorthands", "")),
            prefix=str(data.get("prefix", DEFAULT_PREFIX)),
            reading_order=str(data.get("reading_order", "manga")),
            symbols=str(data.get("symbols", DEFAULT_SYMBOLS)),
            fonts=str(data.get("fonts", "")),
            path=str(path),
        )
        for pd in data.get("pages", []):
            candidate = (path.parent / pd.get("path", "")).resolve()
            if not candidate.exists() and pd.get("abs_path") and Path(pd["abs_path"]).exists():
                candidate = Path(pd["abs_path"])
            proj.pages.append(
                Page(str(candidate), [Line.from_json(x) for x in pd.get("lines", [])])
            )
        return proj


def typeset_text(font: str, translation: str, prefix: str = DEFAULT_PREFIX) -> str:
    """Font 'o' + text 'are you ok' -> '-oare you ok'. No font: just the text."""
    font = (font or "").strip()
    if not translation:
        return ""
    return (f"{prefix}{font}" if font else "") + translation
