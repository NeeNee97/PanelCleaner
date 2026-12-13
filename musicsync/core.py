"""Non-GUI logic: scanning the library, naming, planning, converting, copying. Never deletes anything."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field, asdict
from pathlib import Path, PurePosixPath
from typing import Callable, Iterable, Optional

AUDIO_EXTS_DEFAULT = ".flac .mp3 .wav .aiff .aif .m4a .alac .aac .ogg .opus .wma .ape .wv .tta .dsf .mka"
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


# ---------------------------------------------------------------------------- settings / rules
@dataclass
class Settings:
    root: str = ""
    quality: str = "320k"  # "320k" | "V0" | "V2"
    keep_art: bool = True
    extensions: str = AUDIO_EXTS_DEFAULT
    pendrive: str = "E:"
    phone_music: str = ""  # e.g. /storage/ABCD-1234/Music
    adb_path: str = ""  # blank = bundled / PATH
    loose_tag: str = "album"  # tag used for files lying directly in the root folder

    def exts(self) -> set[str]:
        return {e if e.startswith(".") else "." + e for e in self.extensions.lower().replace(",", " ").split()}

    @staticmethod
    def load(path: Path) -> "Settings":
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
            s = Settings()
            for k, v in d.items():
                if hasattr(s, k):
                    setattr(s, k, v)
            return s
        except Exception:
            return Settings()

    def save(self, path: Path) -> None:
        path.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=1), encoding="utf-8")


@dataclass
class Rule:
    name: str = ""  # series name used on the devices
    group: str = ""  # pendrive folder: A..Z, #, !Current Season ...
    car: bool = False  # whole series goes to the car ...
    phone: bool = False
    # ... except/plus these individual folders/files: {path inside the series (posix): True/False}
    car_over: dict = field(default_factory=dict)
    phone_over: dict = field(default_factory=dict)
    # subfolders inside the series: by default their files go straight into the series folder
    # (flattened). keep_subs keeps the folder names; keep_over overrides it per subfolder.
    keep_subs: bool = False
    keep_over: dict = field(default_factory=dict)
    # manual "done" mark, only valid while the series is unchanged
    hidden: bool = False
    hidden_mtime: float = 0.0
    hidden_n: int = 0

    def over(self, device: str) -> dict:
        return self.car_over if device == "Car" else self.phone_over

    def ticked(self, device: str) -> bool:
        return self.car if device == "Car" else self.phone

    def any_wanted(self, device: str) -> bool:
        """True if something at all goes to this device (series ticked, or single files ticked)."""
        return self.ticked(device) or any(self.over(device).values())


def normalize_group(text: str) -> str:
    t = text.strip()
    if t == "!":
        return "!Current Season"
    if len(t) == 1 and t.isascii() and t.isalpha():
        return t.upper()
    return t


def rel_key(series: "Series", src: Path) -> str:
    return src.relative_to(series.path).as_posix() if series.path else src.name


def file_wanted(rule: Rule, device: str, series: "Series", src: Path) -> bool:
    """Per-file decision: the nearest override (file, then enclosing folders) wins, else the series tick."""
    over = rule.over(device)
    if over:
        key = rel_key(series, src)
        while True:
            if key in over:
                return bool(over[key])
            if "/" not in key:
                break
            key = key.rsplit("/", 1)[0]
    return rule.ticked(device)


def keep_dir(rule: Rule, dir_rel: str) -> bool:
    """Is the subfolder (path inside the series, posix) kept in the destination path?"""
    key = dir_rel
    while True:
        if key in rule.keep_over:
            return bool(rule.keep_over[key])
        if "/" not in key:
            break
        key = key.rsplit("/", 1)[0]
    return rule.keep_subs


def load_rules(path: Path) -> dict[str, Rule]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        names = set(Rule.__dataclass_fields__)
        return {k: Rule(**{a: b for a, b in v.items() if a in names}) for k, v in raw.items()}
    except Exception:
        return {}


def save_rules(path: Path, rules: dict[str, Rule]) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({k: asdict(v) for k, v in rules.items()}, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    os.replace(tmp, path)


# ---------------------------------------------------------------------------- naming
def sanitize(part: str) -> str:
    part = _BAD.sub("_", part).strip().rstrip(". ")
    return part or "_"


def split_series_name(name: str) -> list[str]:
    """A series name may contain / or \\ to make sub-folders (for very big series)."""
    return [sanitize(p) for p in re.split(r"[\\/]+", name) if p.strip()]


def auto_group(name: str) -> str:
    """Pendrive folder for a series: its first letter, '#' for digits, '' when it must be chosen by hand."""
    for ch in name.strip():
        if ch.isascii() and ch.isalpha():
            return ch.upper()
        if ch.isdigit():
            return "#"
        if ch.isalnum():
            return ""  # e.g. Japanese: cannot guess
    return ""


# ---------------------------------------------------------------------------- scanning
@dataclass
class Series:
    key: str  # folder name (or "(loose) <tag>")
    path: Optional[Path]  # None for loose-file groups
    files: list[Path] = field(default_factory=list)
    mtime: float = 0.0  # newest file modification time
    ctime: float = 0.0  # folder creation time (Windows) / change time


def _audio_files(folder: Path, exts: set[str]) -> list[Path]:
    out = []
    for dp, _dn, fn in os.walk(folder):
        for f in fn:
            if Path(f).suffix.lower() in exts:
                out.append(Path(dp) / f)
    return sorted(out, key=lambda p: [t.lower() for t in p.parts])


def read_tag(path: Path, tag: str) -> str:
    try:
        import mutagen

        m = mutagen.File(path, easy=True)
        if m and m.get(tag):
            return str(m[tag][0]).strip()
    except Exception:
        pass
    return ""


def _times(files: list[Path], folder: Optional[Path]) -> tuple[float, float]:
    m = 0.0
    for f in files:
        try:
            m = max(m, f.stat().st_mtime)
        except OSError:
            pass
    try:
        c = (folder or files[0]).stat().st_ctime
    except (OSError, IndexError):
        c = m
    return m, c


def scan_library(root: Path, settings: Settings) -> list[Series]:
    exts = settings.exts()
    out: list[Series] = []
    loose: dict[str, list[Path]] = {}
    for entry in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        if entry.is_dir():
            files = _audio_files(entry, exts)
            if files:
                m, c = _times(files, entry)
                out.append(Series(entry.name, entry, files, m, c))
        elif entry.suffix.lower() in exts:
            val = read_tag(entry, settings.loose_tag) or "(no tag)"
            loose.setdefault(val, []).append(entry)
    for val, files in sorted(loose.items()):
        m, c = _times(files, None)
        out.append(Series(f"(loose) {val}", None, files, m, c))
    return out


# ---------------------------------------------------------------------------- devices
def _run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, creationflags=NO_WINDOW, **kw)


def find_tool(name: str, override: str = "") -> str:
    if override and Path(override).exists():
        return override
    base = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path.cwd()
    exe = name + (".exe" if sys.platform == "win32" else "")
    for cand in (base / name / exe, base / "_internal" / name / exe, base / "platform-tools" / exe,
                 base / exe, base / "ffmpeg" / exe):
        if cand.exists():
            return str(cand)
    return shutil.which(name) or name


class Device:
    name = "device"

    def available(self) -> tuple[bool, str]:
        raise NotImplementedError

    def existing(self, rel_dir: PurePosixPath) -> set[str]:
        raise NotImplementedError

    def put(self, local: Path, rel_file: PurePosixPath) -> None:
        raise NotImplementedError


class Pendrive(Device):
    name = "Car"

    def __init__(self, drive: str):
        d = drive.strip().rstrip("\\/")
        self.root = Path(d + "/") if len(d) == 2 and d[1] == ":" else Path(d)

    def available(self):
        if self.root.exists():
            try:
                free = shutil.disk_usage(self.root).free / 1e9
                return True, f"{self.root} found, {free:.0f} GB free"
            except OSError:
                return True, f"{self.root} found"
        return False, f"{self.root} not found"

    def existing(self, rel_dir):
        d = self.root.joinpath(*rel_dir.parts)
        try:
            return {p.name for p in d.iterdir() if p.is_file()}
        except OSError:
            return set()

    def put(self, local, rel_file):
        dest = self.root.joinpath(*rel_file.parts)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".part")
        shutil.copyfile(local, tmp)
        os.replace(tmp, dest)


def _q(s: str) -> str:
    return "'" + s.replace("'", "'\\''") + "'"


class AdbPhone(Device):
    name = "Phone"

    def __init__(self, music_dir: str, adb: str):
        self.music = music_dir.rstrip("/")
        self.adb = adb

    def _adb(self, *args: str, timeout=None) -> subprocess.CompletedProcess:
        return _run([self.adb, *args], timeout=timeout)

    def available(self):
        try:
            r = self._adb("devices", timeout=30)
        except Exception as e:
            return False, f"adb not usable ({e})"
        lines = [l for l in r.stdout.decode("utf-8", "replace").splitlines()[1:] if l.strip()]
        ok = [l for l in lines if l.split()[-1] == "device"]
        if ok:
            return True, "phone connected" + ("" if self.music else " (set its Music folder in Settings)")
        if any("unauthorized" in l for l in lines):
            return False, "phone found but not authorised: accept the USB debugging prompt on it"
        return False, "phone not found (USB debugging on? cable in?)"

    def detect_music_dir(self) -> str:
        r = self._adb("shell", "ls", "/storage", timeout=30)
        for n in r.stdout.decode("utf-8", "replace").split():
            if n in ("emulated", "self"):
                continue
            p = f"/storage/{n}/Music"
            t = self._adb("shell", f"[ -d {_q(p)} ] && echo yes", timeout=30)
            if b"yes" in t.stdout:
                return p
        return ""

    def existing(self, rel_dir):
        d = "/".join([self.music, *rel_dir.parts])
        r = self._adb("shell", f"find {_q(d)} -maxdepth 1 -type f 2>/dev/null", timeout=120)
        out = set()
        for line in r.stdout.decode("utf-8", "replace").splitlines():
            line = line.strip()
            if line:
                out.add(line.rsplit("/", 1)[-1])
        return out

    def put(self, local, rel_file):
        full = "/".join([self.music, *rel_file.parts])
        parent = full.rsplit("/", 1)[0]
        r = self._adb("shell", f"mkdir -p {_q(parent)}", timeout=60)
        if r.returncode != 0:
            raise RuntimeError(r.stderr.decode("utf-8", "replace") or "mkdir failed")
        tmp = full + ".part"
        r = self._adb("push", str(local), tmp)
        if r.returncode != 0:
            raise RuntimeError((r.stderr or r.stdout).decode("utf-8", "replace"))
        r = self._adb("shell", f"mv {_q(tmp)} {_q(full)}", timeout=60)
        if r.returncode != 0:
            raise RuntimeError(r.stderr.decode("utf-8", "replace") or "rename failed")


# ---------------------------------------------------------------------------- planning
@dataclass
class Job:
    device: str  # "Car" | "Phone"
    series: str
    src: Path
    rel: PurePosixPath  # destination path relative to the device root (pendrive) / Music folder (phone)
    convert: bool


def dest_rel(row_name: str, group: Optional[str], series: Series, src: Path,
             rule: Optional[Rule] = None) -> tuple[PurePosixPath, bool]:
    convert = src.suffix.lower() != ".mp3"
    sub: list[str] = []
    if series.path:
        dirs = src.relative_to(series.path).parent.parts
        for k, d in enumerate(dirs):
            if rule is not None and keep_dir(rule, "/".join(dirs[: k + 1])):
                sub.append(d)
    fname = sanitize(src.stem + ".mp3") if convert else sanitize(src.name)
    parts = []
    if group:
        parts.append(sanitize(group))
    parts += split_series_name(row_name)
    parts += [sanitize(p) for p in sub]
    return PurePosixPath(*parts, fname), convert


def make_plan(
    rows: Iterable[tuple[Series, Rule]],
    devices: dict[str, Device],
    log: Callable[[str], None] = lambda s: None,
    should_cancel: Callable[[], bool] = lambda: False,
    skipped: Optional[list] = None,
) -> tuple[list[Job], dict[str, int]]:
    """Jobs for every file not already on the device. Existing files are never touched."""
    jobs: list[Job] = []
    present = {"Car": 0, "Phone": 0}
    for series, rule in rows:
        for dev_name in ("Car", "Phone"):
            if not rule.any_wanted(dev_name) or dev_name not in devices:
                continue
            if should_cancel():
                return jobs, present
            dev = devices[dev_name]
            seen: set[PurePosixPath] = set()
            cache: dict[PurePosixPath, set[str]] = {}
            for src in series.files:
                if not file_wanted(rule, dev_name, series, src):
                    continue
                rel, conv = dest_rel(rule.name, rule.group if dev_name == "Car" else None, series, src, rule)
                if rel in seen:
                    log(f"skipped (same target name already used): {src.name}")
                    if skipped is not None:
                        skipped.append(f"[{dev_name}] {series.key}: {src.relative_to(series.path) if series.path else src.name}")
                    continue
                seen.add(rel)
                folder = rel.parent
                if folder not in cache:
                    cache[folder] = dev.existing(folder)
                if rel.name in cache[folder]:
                    present[dev_name] += 1
                    continue
                jobs.append(Job(dev_name, series.key, src, rel, conv))
    return jobs, present


# ---------------------------------------------------------------------------- converting
def ffmpeg_cmd(ffmpeg: str, src: Path, out: Path, s: Settings) -> list[str]:
    cmd = [ffmpeg, "-nostdin", "-y", "-v", "error", "-i", str(src), "-c:a", "libmp3lame"]
    cmd += ["-q:a", "0"] if s.quality == "V0" else ["-q:a", "2"] if s.quality == "V2" else ["-b:a", "320k"]
    cmd += ["-id3v2_version", "3"]
    if not s.keep_art:
        cmd += ["-vn"]
    cmd += ["-f", "mp3", str(out)]
    return cmd


def convert_to_mp3(ffmpeg: str, src: Path, tmp_dir: Path, s: Settings, index: int) -> Path:
    tmp_dir.mkdir(parents=True, exist_ok=True)
    out = tmp_dir / f"{index:06d}.mp3"
    r = _run(ffmpeg_cmd(ffmpeg, src, out, s))
    if r.returncode != 0 or not out.exists():
        raise RuntimeError((r.stderr or b"").decode("utf-8", "replace").strip()[-400:] or "ffmpeg failed")
    return out


def execute(
    jobs: list[Job],
    devices: dict[str, Device],
    settings: Settings,
    tmp_dir: Path,
    progress: Callable[[str, int, int], None] = lambda *_: None,
    log: Callable[[str], None] = lambda s: None,
    should_cancel: Callable[[], bool] = lambda: False,
) -> dict[str, int]:
    ffmpeg = find_tool("ffmpeg")
    done = {"ok": 0, "failed": 0, "converted": 0}
    converted: dict[Path, Path] = {}
    n = len(jobs)
    try:
        for i, job in enumerate(jobs):
            if should_cancel():
                log("cancelled")
                break
            progress(f"{job.device}: {job.rel}", i, n)
            try:
                local = job.src
                if job.convert:
                    if job.src not in converted:
                        converted[job.src] = convert_to_mp3(ffmpeg, job.src, tmp_dir, settings, len(converted))
                        done["converted"] += 1
                    local = converted[job.src]
                devices[job.device].put(local, job.rel)
                done["ok"] += 1
            except Exception as e:
                done["failed"] += 1
                log(f"FAILED {job.device}: {job.src.name}: {e}")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    progress("Done", n, n)
    return done
