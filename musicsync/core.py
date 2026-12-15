"""Non-GUI logic: scanning, naming, planning, converting, copying. Never deletes anything of yours."""

from __future__ import annotations

import copy
import json
import os
import re
import shlex
import shutil
import time
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass, field, asdict
from pathlib import Path, PurePosixPath
from typing import Callable, Iterable, Optional

AUDIO_EXTS_DEFAULT = ".flac .mp3 .wav .aiff .aif .m4a .alac .aac .ogg .opus .wma .ape .wv .tta .dsf .mka"
VIDEO_ARGS_DEFAULT = "-c:v hevc_nvenc -crf 51 -preset fast"
DEFAULT_GROUP = "!Current Season"  # folder letter of every new series; changing it is always by hand
PHONE_PULL_DEFAULT = "/storage/emulated/0/DCIM/OpenCamera"
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


class Cancelled(Exception):
    pass


def _exts(text: str) -> set[str]:
    return {e if e.startswith(".") else "." + e for e in text.lower().replace(",", " ").split()}


# ---------------------------------------------------------------------------- settings
@dataclass
class DeviceCfg:
    """One place files are copied to: a drive/folder on this PC, or an Android phone over adb."""

    id: str = ""
    name: str = "Device"  # shown as the tick-box column
    kind: str = "folder"  # "folder" | "adb"
    root: str = ""  # E:\  /  /storage/XXXX-XXXX/Music
    pattern: str = "{series}"  # path below the root; {group} = folder letter, {series} = series name
    serial: str = ""  # adb only: which phone when several are connected (blank = the only one)

    def uses_group(self) -> bool:
        return "{group}" in self.pattern


def default_devices() -> list[DeviceCfg]:
    return [DeviceCfg("car", "Car", "folder", "E:\\", "{group}/{series}"),
            DeviceCfg("phone", "Phone", "adb", "", "{series}")]


@dataclass
class Settings:
    name: str = "Music"  # name of the profile
    root: str = ""
    preset: str = "music"  # "music": everything but .mp3 becomes MP3 | "custom": your own ffmpeg line
    quality: str = "320k"  # music: "320k" | "V0" | "V2"
    keep_art: bool = True  # music: cover art inside the MP3
    extensions: str = AUDIO_EXTS_DEFAULT  # the file types that are looked for
    convert_exts: str = ""  # custom: of those, the types that are converted (the rest is copied as is)
    out_ext: str = ".mkv"  # custom: extension of the converted file
    ffmpeg_args: str = VIDEO_ARGS_DEFAULT  # custom: ffmpeg options between the input(s) and the output
    sidecar_ext: str = ".srt"  # custom: a file of the same name with this extension is added as an input (blank = none)
    adb_path: str = ""  # blank = bundled / PATH
    pull_dir: str = PHONE_PULL_DEFAULT  # "Pull from phone": this folder on the phone is copied into the root folder
    pull_serial: str = ""  # which phone when several are connected (blank = the only one)
    loose_tag: str = "album"  # files lying directly in the root: grouped by this tag, or "none" = one group
    ignore: list = field(default_factory=list)  # file names containing any of these strings are left out
    devices: list = field(default_factory=default_devices)

    # -- helpers
    def exts(self) -> set[str]:
        return _exts(self.extensions)

    def convert_set(self) -> set[str]:
        if self.preset == "music":
            return self.exts() - {".mp3"}
        return _exts(self.convert_exts)

    def out_extension(self) -> str:
        if self.preset == "music":
            return ".mp3"
        e = self.out_ext.strip().lower()
        return e if e.startswith(".") else "." + e if e else ".mkv"

    def is_convert(self, path: Path) -> bool:
        return path.suffix.lower() in self.convert_set()

    def ignore_list(self) -> list[str]:
        return [s.strip().lower() for s in self.ignore if s and s.strip()]

    def describe_conversion(self) -> str:
        if self.preset == "music":
            return f"MP3 {self.quality}"
        return f"{self.out_extension()}: ffmpeg {self.ffmpeg_args}"

    def device(self, dev_id: str) -> Optional[DeviceCfg]:
        for d in self.devices:
            if d.id == dev_id:
                return d
        return None

    def device_map(self) -> dict[str, DeviceCfg]:
        return {d.id: d for d in self.devices}

    # -- files
    @staticmethod
    def load(path: Path) -> "Settings":
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return Settings()
        s = Settings()
        for k, v in d.items():
            if k != "devices" and hasattr(s, k):
                setattr(s, k, v)
        if "devices" in d:
            names = set(DeviceCfg.__dataclass_fields__)
            s.devices = [DeviceCfg(**{a: b for a, b in x.items() if a in names}) for x in d["devices"]]
        elif "pendrive" in d or "phone_music" in d:  # the first versions: one pendrive and one phone
            s.devices = [DeviceCfg("car", "Car", "folder", d.get("pendrive") or "E:", "{group}/{series}"),
                         DeviceCfg("phone", "Phone", "adb", d.get("phone_music", ""), "{series}")]
        for dev in s.devices:
            if not dev.id:
                dev.id = new_device_id(s.devices, dev.name)
        return s

    def save(self, path: Path) -> None:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)


def new_device_id(devices: Iterable[DeviceCfg], name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "", name.lower()) or "dev"
    used = {d.id for d in devices}
    n, cand = 1, base
    while cand in used:
        n += 1
        cand = f"{base}{n}"
    return cand


def template_settings(kind: str, name: str, base: Optional[Settings] = None) -> Settings:
    """Starting points for a new profile: 'music', 'video' (convert big recordings) or 'copy' of `base`."""
    if kind == "copy" and base is not None:
        s = copy.deepcopy(base)
        s.name = name
        s.root = ""
        return s
    adb = base.adb_path if base else ""
    if kind == "video":
        return Settings(name=name, preset="custom", extensions=".mp4 .mkv", convert_exts=".mp4", out_ext=".mkv",
                        ffmpeg_args=VIDEO_ARGS_DEFAULT, sidecar_ext=".srt", loose_tag="none", adb_path=adb,
                        devices=[])
    return Settings(name=name, adb_path=adb)


# ---------------------------------------------------------------------------- rules
@dataclass
class Rule:
    name: str = ""  # series name used on the devices
    group: str = ""  # folder letter: A..Z, #, !Current Season ... (only used by devices whose path has {group})
    group_manual: bool = False  # typed by hand: not recalculated when the name changes
    ticks: dict = field(default_factory=dict)  # device id -> the whole series goes there
    # ... except/plus these individual folders/files: {device id: {path inside the series (posix): True/False}}
    overs: dict = field(default_factory=dict)
    # subfolders inside the series: by default their files go straight into the series folder
    # (flattened). keep_subs keeps the folder names; keep_over overrides it per subfolder.
    keep_subs: bool = False
    keep_over: dict = field(default_factory=dict)
    # files that match an ignore string but should be copied anyway: {path inside the series: True}
    include_over: dict = field(default_factory=dict)
    # manual "done" mark, only valid while the series is unchanged
    hidden: bool = False
    hidden_mtime: float = 0.0
    hidden_n: int = 0

    def over(self, dev: str) -> dict:
        return self.overs.setdefault(dev, {})

    def ticked(self, dev: str) -> bool:
        return bool(self.ticks.get(dev))

    def any_wanted(self, dev: str) -> bool:
        """True if something at all goes to this device (series ticked, or single files ticked)."""
        return self.ticked(dev) or any(self.overs.get(dev, {}).values())

    @staticmethod
    def from_dict(d: dict, key: str = "") -> "Rule":
        d = dict(d)
        legacy = "car" in d or "phone" in d or "car_over" in d or "phone_over" in d
        ticks = dict(d.pop("ticks", {}) or {})
        overs = {k: dict(v) for k, v in (d.pop("overs", {}) or {}).items()}
        for old, dev in (("car", "car"), ("phone", "phone")):
            if old in d:
                ticks.setdefault(dev, bool(d.pop(old)))
            if old + "_over" in d:
                overs.setdefault(dev, dict(d.pop(old + "_over") or {}))
        names = set(Rule.__dataclass_fields__)
        r = Rule(**{a: b for a, b in d.items() if a in names and a not in ("ticks", "overs")})
        r.ticks, r.overs = ticks, overs
        if "group_manual" not in d:
            # an old rule: a letter that is not what the folder name would give was typed by hand
            r.group_manual = bool(r.group) and r.group != auto_group(key)
        return r


def normalize_group(text: str) -> str:
    t = text.strip()
    if t == "!":
        return "!Current Season"
    if len(t) == 1 and t.isascii() and t.isalpha():
        return t.upper()
    return t


def rel_key(series: "Series", src: Path) -> str:
    return src.relative_to(series.path).as_posix() if series.path else src.name


def file_wanted(rule: Rule, dev: str, series: "Series", src: Path) -> bool:
    """Per-file decision: the nearest override (file, then enclosing folders) wins, else the series tick."""
    over = rule.overs.get(dev)
    if over:
        key = rel_key(series, src)
        while True:
            if key in over:
                return bool(over[key])
            if "/" not in key:
                break
            key = key.rsplit("/", 1)[0]
    return rule.ticked(dev)


def ignore_match(settings: Settings, name: str) -> str:
    """The ignore string that `name` contains ('' if none). Case does not matter."""
    low = name.lower()
    for s in settings.ignore_list():
        if s in low:
            return s
    return ""


def omitted_by(settings: Settings, rule: Rule, series: "Series", src: Path) -> str:
    """Why a file is left out: the ignore string it contains - unless you included it by hand."""
    m = ignore_match(settings, src.name)
    if m and not rule.include_over.get(rel_key(series, src)):
        return m
    return ""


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
        return {k: Rule.from_dict(v, k) for k, v in raw.items()}
    except Exception:
        return {}


def save_rules(path: Path, rules: dict[str, Rule]) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({k: asdict(v) for k, v in rules.items()}, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    os.replace(tmp, path)


# ---------------------------------------------------------------------------- profiles on disk
def list_profiles(home: Path) -> list[tuple[str, str]]:
    """[(id, name)] of the profile folders, in name order. Folders starting with _ are retired ones."""
    out = []
    pd = home / "profiles"
    if pd.is_dir():
        for d in sorted(pd.iterdir()):
            if d.is_dir() and not d.name.startswith("_") and (d / "settings.json").exists():
                out.append((d.name, Settings.load(d / "settings.json").name or d.name))
    return sorted(out, key=lambda t: t[1].lower())


def profile_dir(home: Path, pid: str) -> Path:
    return home / "profiles" / pid


def create_profile(home: Path, name: str, settings: Settings) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "profile"
    pid, n = base, 1
    while (home / "profiles" / pid).exists() or (home / "profiles" / ("_" + pid)).exists():
        n += 1
        pid = f"{base}-{n}"
    d = home / "profiles" / pid
    d.mkdir(parents=True)
    settings.name = name
    settings.save(d / "settings.json")
    return pid


def retire_profile(home: Path, pid: str) -> None:
    """'Delete' a profile: its folder is renamed with a leading _ and is no longer listed. Nothing is erased."""
    d = home / "profiles" / pid
    target = home / "profiles" / ("_" + pid)
    n = 1
    while target.exists():
        n += 1
        target = home / "profiles" / f"_{pid}-{n}"
    d.rename(target)


def migrate_legacy(home: Path) -> None:
    """The first versions kept one set of files in the data folder: it becomes the profile 'Music'."""
    old = home / "settings.json"
    if (home / "profiles").exists() or not old.exists():
        return
    s = Settings.load(old)
    s.name = "Music"
    d = home / "profiles" / "music"
    d.mkdir(parents=True)
    s.save(d / "settings.json")
    if (home / "rules.json").exists():
        shutil.copyfile(home / "rules.json", d / "rules.json")  # old rules are converted when they are loaded
    try:
        rec = json.loads((home / "status.json").read_text(encoding="utf-8"))
        ren = {"Car": "car", "Phone": "phone"}
        rec = {k: {ren.get(a, a): b for a, b in v.items()} for k, v in rec.items()}
        (d / "status.json").write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


# ---------------------------------------------------------------------------- naming
def sanitize(part: str) -> str:
    part = _BAD.sub("_", part).strip().rstrip(". ")
    return part or "_"


def split_series_name(name: str) -> list[str]:
    """A series name may contain / or \\ to make sub-folders (for very big series)."""
    return [sanitize(p) for p in re.split(r"[\\/]+", name) if p.strip()]


def auto_group(name: str) -> str:
    """Folder letter for a series: its first letter, '#' for digits, '' when it must be chosen by hand."""
    for ch in name.strip():
        if ch.isascii() and ch.isalpha():
            return ch.upper()
        if ch.isdigit():
            return "#"
        if ch.isalnum():
            return ""  # e.g. Japanese: cannot guess
    return ""


def pattern_parts(pattern: str, name: str, group: str) -> list[str]:
    """The folders between a device's root and the file, from its path pattern."""
    parts: list[str] = []
    for seg in re.split(r"[\\/]+", pattern.strip()):
        if not seg:
            continue
        if seg == "{series}":
            parts += split_series_name(name)
            continue
        t = seg.replace("{group}", group or "").replace("{series}", re.sub(r"[\\/]+", "_", name))
        if t.strip():
            parts.append(sanitize(t))
    return parts


# ---------------------------------------------------------------------------- scanning
@dataclass
class Series:
    key: str  # folder name (or "(loose) <tag>")
    path: Optional[Path]  # None for loose-file groups
    files: list[Path] = field(default_factory=list)
    mtime: float = 0.0  # newest file modification time
    ctime: float = 0.0  # folder creation time (Windows) / change time


def _media_files(folder: Path, exts: set[str]) -> list[Path]:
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
    by_tag = settings.loose_tag not in ("", "none")
    for entry in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        if entry.is_dir():
            files = _media_files(entry, exts)
            if files:
                m, c = _times(files, entry)
                out.append(Series(entry.name, entry, files, m, c))
        elif entry.suffix.lower() in exts:
            val = (read_tag(entry, settings.loose_tag) or "(no tag)") if by_tag else ""
            loose.setdefault(val, []).append(entry)
    for val, files in sorted(loose.items()):
        m, c = _times(files, None)
        out.append(Series(f"(loose) {val}" if by_tag else "(loose files)", None, files, m, c))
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


def list_adb_devices(adb: str) -> list[tuple[str, str, str]]:
    """[(serial, state, model)] of what `adb devices -l` shows."""
    r = _run([adb, "devices", "-l"], timeout=30)
    out = []
    for line in r.stdout.decode("utf-8", "replace").splitlines()[1:]:
        parts = line.split()
        if len(parts) < 2 or parts[0].startswith("*"):
            continue
        model = next((p.split(":", 1)[1] for p in parts[2:] if p.startswith("model:")), "")
        out.append((parts[0], parts[1], model))
    return out


def _phone_cmd(adb: str, serial: str, *args: str) -> list[str]:
    return [adb, *(["-s", serial] if serial.strip() else []), *args]


def list_phone_files(adb: str, serial: str, remote: str) -> list[tuple[str, Optional[int]]]:
    """[(path on the phone, size or None)] of every file below `remote`."""
    base = remote.rstrip("/")
    q = "'" + base.replace("'", "'\\''") + "'"
    r = _run(_phone_cmd(adb, serial, "shell", f"find {q} -type f -exec stat -c '%s|%n' {{}} +"), timeout=300)
    out: list[tuple[str, Optional[int]]] = []
    for line in r.stdout.decode("utf-8", "replace").replace("\r", "").splitlines():
        size, sep, path = line.partition("|")
        if sep and size.strip().isdigit() and path.startswith("/"):
            out.append((path, int(size)))
    if out:
        return out
    # no stat on this phone: names only (then a file is skipped if one of the same name is already here)
    r2 = _run(_phone_cmd(adb, serial, "shell", f"find {q} -type f"), timeout=300)
    names = [x for x in r2.stdout.decode("utf-8", "replace").replace("\r", "").splitlines() if x.startswith("/")]
    if not names and (r2.returncode != 0):
        raise RuntimeError((r2.stderr or r.stderr).decode("utf-8", "replace").strip()
                           or "could not list the folder on the phone")
    return [(x, None) for x in names]


def _replace_with_retry(tmp: Path, dest: Path, should_cancel: Callable[[], bool]) -> None:
    """Windows often refuses to rename a big, just-written file for a moment (antivirus, indexer, thumbnails
    hold it open): try again for a while, then copy it instead."""
    last: Optional[Exception] = None
    for _ in range(30):
        try:
            os.replace(tmp, dest)
            return
        except OSError as e:
            last = e
            if should_cancel():
                raise Cancelled()
            time.sleep(0.5)
    try:
        shutil.copyfile(tmp, dest)
        tmp.unlink(missing_ok=True)
    except OSError as e:
        raise RuntimeError(f"could not move {tmp.name} into place ({last}; copy: {e})")


def pull_from_phone(adb: str, serial: str, remote: str, local_root: Path,
                    progress: Callable[[str, int, int], None] = lambda *_: None,
                    log: Callable[[str], None] = lambda s: None,
                    should_cancel: Callable[[], bool] = lambda: False) -> dict[str, int]:
    """Copies the files of a phone folder that are not on the PC yet (same name and size) into `local_root`,
    keeping the sub-folders and the file dates. Nothing is ever deleted - on the phone or on the PC."""
    base = remote.rstrip("/")
    files = list_phone_files(adb, serial, remote)
    done = {"pulled": 0, "updated": 0, "skipped": 0, "failed": 0, "bytes": 0}
    todo = []
    for path, size in files:
        rel = [sanitize(p) for p in path[len(base):].strip("/").split("/") if p]
        if not rel:
            continue
        dest = local_root.joinpath(*rel)
        if dest.exists() and (size is None or dest.stat().st_size == size):
            done["skipped"] += 1
        else:
            todo.append((path, size, dest))
    for i, (path, size, dest) in enumerate(todo):
        if should_cancel():
            log("cancelled")
            break
        progress(f"Pulling {dest.name}", i, len(todo))
        existed = dest.exists()  # a file of another size, e.g. a recording that was still being written
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".part")
        try:
            code, err = _run_cancellable(_phone_cmd(adb, serial, "pull", "-a", path, str(tmp)), should_cancel)
            if code != 0 or not tmp.exists():
                raise RuntimeError(err.decode("utf-8", "replace").strip()[-300:] or "adb pull failed")
            _replace_with_retry(tmp, dest, should_cancel)
            done["updated" if existed else "pulled"] += 1
            done["bytes"] += dest.stat().st_size
        except Cancelled:
            tmp.unlink(missing_ok=True)
            log("cancelled")
            break
        except Exception as e:
            tmp.unlink(missing_ok=True)
            done["failed"] += 1
            log(f"FAILED {path}: {e}")
    progress("Done", len(todo), len(todo))
    return done


class Device:
    name = "device"

    def available(self) -> tuple[bool, str]:
        raise NotImplementedError

    def existing(self, rel_dir: PurePosixPath) -> set[str]:
        raise NotImplementedError

    def put(self, local: Path, rel_file: PurePosixPath) -> None:
        raise NotImplementedError


class Pendrive(Device):
    """A drive or folder on this PC."""

    def __init__(self, drive: str, name: str = "Folder"):
        d = drive.strip().rstrip("\\/")
        self.root = Path(d + "/") if len(d) == 2 and d[1] == ":" else Path(d)
        self.set = bool(d)
        self.name = name

    def available(self):
        if not self.set:
            return False, "no folder set in Settings"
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
    """An Android phone over adb; `music_dir` is the folder on it that everything goes below."""

    def __init__(self, music_dir: str, adb: str, serial: str = "", name: str = "Phone"):
        self.music = music_dir.rstrip("/")
        self.adb = adb
        self.serial = serial.strip()
        self.name = name

    def _adb(self, *args: str, timeout=None) -> subprocess.CompletedProcess:
        pre = ["-s", self.serial] if self.serial else []
        return _run([self.adb, *pre, *args], timeout=timeout)

    def available(self):
        try:
            devs = list_adb_devices(self.adb)
        except Exception as e:
            return False, f"adb not usable ({e})"
        if self.serial:
            mine = [d for d in devs if d[0] == self.serial]
            if not mine:
                return False, f"phone {self.serial} not found (USB debugging on? cable in?)"
            if mine[0][1] == "unauthorized":
                return False, "phone found but not authorised: accept the USB debugging prompt on it"
            if mine[0][1] != "device":
                return False, f"phone is {mine[0][1]}"
            model = mine[0][2]
        else:
            ok = [d for d in devs if d[1] == "device"]
            if len(ok) > 1:
                return False, "several phones are connected: put this one's adb serial in Settings"
            if not ok:
                if any(d[1] == "unauthorized" for d in devs):
                    return False, "phone found but not authorised: accept the USB debugging prompt on it"
                return False, "phone not found (USB debugging on? cable in?)"
            model = ok[0][2]
        if not self.music:
            return False, "connected, but no folder set in Settings"
        return True, "connected" + (f" ({model})" if model else "")

    def detect_music_dir(self) -> str:
        r = self._adb("shell", "ls", "/storage", timeout=30)
        for n in r.stdout.decode("utf-8", "replace").split():
            if n in ("emulated", "self"):
                continue
            p = f"/storage/{n}/Music"
            t = self._adb("shell", f"[ -d {_q(p)} ] && echo yes", timeout=30)
            if b"yes" in t.stdout:
                return p
        t = self._adb("shell", "[ -d /storage/emulated/0/Music ] && echo yes", timeout=30)
        return "/storage/emulated/0/Music" if b"yes" in t.stdout else ""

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


def make_device(cfg: DeviceCfg, adb: str) -> Device:
    if cfg.kind == "adb":
        return AdbPhone(cfg.root, adb, cfg.serial, cfg.name)
    return Pendrive(cfg.root, cfg.name)


# ---------------------------------------------------------------------------- planning
@dataclass
class Job:
    device: str  # device id
    series: str
    src: Path
    rel: PurePosixPath  # destination path relative to the device's root
    convert: bool


def dest_rel(settings: Settings, cfg: DeviceCfg, row_name: str, group: Optional[str], series: Series, src: Path,
             rule: Optional[Rule] = None) -> tuple[PurePosixPath, bool]:
    convert = settings.is_convert(src)
    sub: list[str] = []
    if series.path:
        dirs = src.relative_to(series.path).parent.parts
        for k, d in enumerate(dirs):
            if rule is not None and keep_dir(rule, "/".join(dirs[: k + 1])):
                sub.append(d)
    fname = sanitize(src.stem + settings.out_extension()) if convert else sanitize(src.name)
    parts = pattern_parts(cfg.pattern, row_name, group or "")
    parts += [sanitize(p) for p in sub]
    return PurePosixPath(*parts, fname), convert


def make_plan(
    rows: Iterable[tuple[Series, Rule]],
    devices: dict[str, Device],
    settings: Settings,
    log: Callable[[str], None] = lambda s: None,
    should_cancel: Callable[[], bool] = lambda: False,
    skipped: Optional[list] = None,
) -> tuple[list[Job], dict[str, int]]:
    """Jobs for every file not already on the device. Existing files are never touched."""
    cfgs = settings.device_map()
    jobs: list[Job] = []
    present = {d: 0 for d in devices}
    for series, rule in rows:
        for dev_id, dev in devices.items():
            if not rule.any_wanted(dev_id) or dev_id not in cfgs:
                continue
            if should_cancel():
                return jobs, present
            cfg = cfgs[dev_id]
            seen: set[PurePosixPath] = set()
            cache: dict[PurePosixPath, set[str]] = {}
            for src in series.files:
                if omitted_by(settings, rule, series, src) or not file_wanted(rule, dev_id, series, src):
                    continue
                rel, conv = dest_rel(settings, cfg, rule.name, rule.group, series, src, rule)
                if rel in seen:
                    log(f"skipped (same target name already used): {src.name}")
                    if skipped is not None:
                        skipped.append(f"[{cfg.name}] {series.key}: {src.relative_to(series.path) if series.path else src.name}")
                    continue
                seen.add(rel)
                folder = rel.parent
                if folder not in cache:
                    cache[folder] = dev.existing(folder)
                if rel.name in cache[folder]:
                    present[dev_id] += 1
                    continue
                jobs.append(Job(dev_id, series.key, src, rel, conv))
    return jobs, present


# ---------------------------------------------------------------------------- converting
def find_sidecar(src: Path, ext: str) -> Optional[Path]:
    ext = ext.strip().lower()
    if not ext:
        return None
    if not ext.startswith("."):
        ext = "." + ext
    try:
        for p in src.parent.iterdir():
            if p.is_file() and p.suffix.lower() == ext and p.stem.lower() == src.stem.lower():
                return p
    except OSError:
        pass
    return None


def ffmpeg_cmd(ffmpeg: str, src: Path, out: Path, s: Settings, sidecar: Optional[Path] = None) -> list[str]:
    if s.preset == "custom":
        cmd = [ffmpeg, "-nostdin", "-y", "-v", "error", "-i", str(src)]
        if sidecar:
            cmd += ["-i", str(sidecar)]
        return cmd + shlex.split(s.ffmpeg_args) + [str(out)]
    cmd = [ffmpeg, "-nostdin", "-y", "-v", "error", "-i", str(src), "-c:a", "libmp3lame"]
    cmd += ["-q:a", "0"] if s.quality == "V0" else ["-q:a", "2"] if s.quality == "V2" else ["-b:a", "320k"]
    cmd += ["-id3v2_version", "3"]
    if not s.keep_art:
        cmd += ["-vn"]
    cmd += ["-f", "mp3", str(out)]
    return cmd


def _run_cancellable(cmd: list[str], should_cancel: Callable[[], bool]) -> tuple[int, bytes]:
    """Runs a command; a long conversion (video) can be cancelled while it is running."""
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
    while True:
        try:
            _out, err = p.communicate(timeout=0.5)
            return p.returncode, err or b""
        except subprocess.TimeoutExpired:
            if should_cancel():
                p.kill()
                p.communicate()
                raise Cancelled()


def convert_file(ffmpeg: str, src: Path, tmp_dir: Path, s: Settings, index: int,
                 should_cancel: Callable[[], bool] = lambda: False) -> Path:
    tmp_dir.mkdir(parents=True, exist_ok=True)
    out = tmp_dir / f"{index:06d}{s.out_extension()}"
    side = find_sidecar(src, s.sidecar_ext) if s.preset == "custom" else None
    code, err = _run_cancellable(ffmpeg_cmd(ffmpeg, src, out, s, side), should_cancel)
    if code != 0 or not out.exists():
        out.unlink(missing_ok=True)
        raise RuntimeError(err.decode("utf-8", "replace").strip()[-400:] or "ffmpeg failed")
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
    uses = Counter(j.src for j in jobs if j.convert)  # a converted file is deleted from the temp folder after its last use
    n = len(jobs)
    count = 0
    try:
        for i, job in enumerate(jobs):
            if should_cancel():
                log("cancelled")
                break
            dev = devices[job.device]
            progress(f"{dev.name}: {job.rel}", i, n)
            try:
                local = job.src
                if job.convert:
                    if job.src not in converted:
                        converted[job.src] = convert_file(ffmpeg, job.src, tmp_dir, settings, count, should_cancel)
                        count += 1
                        done["converted"] += 1
                    local = converted[job.src]
                dev.put(local, job.rel)
                done["ok"] += 1
            except Cancelled:
                log("cancelled")
                break
            except Exception as e:
                done["failed"] += 1
                log(f"FAILED {dev.name}: {job.src.name}: {e}")
            finally:
                if job.convert:
                    uses[job.src] -= 1
                    if uses[job.src] <= 0 and job.src in converted:
                        converted.pop(job.src).unlink(missing_ok=True)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    progress("Done", n, n)
    return done
