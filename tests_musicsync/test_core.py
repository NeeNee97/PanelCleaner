import os
import shutil
import subprocess
from pathlib import Path, PurePosixPath

import pytest

from musicsync import core
from musicsync.core import (DeviceCfg, Pendrive, Rule, Settings, auto_group, make_plan, sanitize, scan_library,
                            split_series_name)

HAS_FFMPEG = shutil.which("ffmpeg") is not None
CAR = DeviceCfg("car", "Car", "folder", "", "{group}/{series}")
PHONE = DeviceCfg("phone", "Phone", "adb", "", "{series}")


def cfg_settings(*cfgs, **kw) -> Settings:
    return Settings(devices=list(cfgs), **kw)


def make_flac(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=0.3",
                    "-metadata", "title=テスト", str(path)], check=True)


def test_auto_group():
    assert auto_group("Yuru Yuri") == "Y"
    assert auto_group("300 Slime") == "#"
    assert auto_group("ゆるゆり") == ""
    assert auto_group("  rokujouma") == "R"


def test_sanitize_and_split():
    assert sanitize('02. a:b*c?') == "02. a_b_c_"
    assert sanitize("name. ") == "name"
    assert split_series_name("Big Series/Part 1") == ["Big Series", "Part 1"]


def test_scan_and_dest(tmp_path):
    root = tmp_path / "lib"
    (root / "Yuru Yuri" / "S2-Carason").mkdir(parents=True)
    (root / "Yuru Yuri" / "S2-Carason" / "01. ない・ない.flac").write_bytes(b"x")
    (root / "Yuru Yuri" / "02.mp3").write_bytes(b"x")
    (root / "Empty").mkdir()
    (root / "Empty" / "readme.txt").write_text("x")
    st = Settings()
    series = scan_library(root, st)
    assert [s.key for s in series] == ["Yuru Yuri"]
    s = series[0]
    keep = Rule(name="Yuru Yuri", keep_subs=True)
    rels = {core.dest_rel(st, CAR, "Yuru Yuri", "Y", s, f, keep)[0].as_posix():
            core.dest_rel(st, CAR, "Yuru Yuri", "Y", s, f, keep)[1] for f in s.files}
    assert rels == {"Y/Yuru Yuri/S2-Carason/01. ない・ない.mp3": True, "Y/Yuru Yuri/02.mp3": False}
    # default: subfolders are ignored (flattened)
    flat = {core.dest_rel(st, CAR, "Yuru Yuri", "Y", s, f, Rule(name="Yuru Yuri"))[0].as_posix() for f in s.files}
    assert flat == {"Y/Yuru Yuri/01. ない・ない.mp3", "Y/Yuru Yuri/02.mp3"}
    # a device whose path has no {group}
    rel, _ = core.dest_rel(st, PHONE, "Yuru Yuri", "Y", s, s.files[0])
    assert rel.parts[0] == "Yuru Yuri"
    # any layout: root-relative pattern with fixed folders and both tokens
    odd = DeviceCfg("x", "X", "folder", "", "Music/{group}/_{series}")
    assert core.dest_rel(st, odd, "Yuru Yuri", "Y", s, s.files[0])[0].as_posix() == "Music/Y/_Yuru Yuri/02.mp3"


@pytest.mark.skipif(not HAS_FFMPEG, reason="needs ffmpeg")
def test_plan_and_execute_never_overwrites(tmp_path):
    root = tmp_path / "lib"
    make_flac(root / "Rokujouma" / "01. 魔法少女.flac")
    make_flac(root / "Rokujouma" / "02. b.flac")
    drive = tmp_path / "E"
    drive.mkdir()
    st = cfg_settings(CAR)
    dev = {"car": Pendrive(str(drive), "Car")}
    series = scan_library(root, st)
    rule = Rule(name="Rokujouma", group="R", ticks={"car": True})
    jobs, present = make_plan([(series[0], rule)], dev, st)
    assert len(jobs) == 2 and all(j.convert for j in jobs)
    res = core.execute(jobs, dev, st, tmp_path / "tmp")
    assert res["ok"] == 2 and res["failed"] == 0
    out = drive / "R" / "Rokujouma" / "01. 魔法少女.mp3"
    assert out.exists() and out.stat().st_size > 1000
    assert not (tmp_path / "tmp").exists()
    # existing file is left alone, new one added later
    out.write_bytes(b"MINE")
    make_flac(root / "Rokujouma" / "03. c.flac")
    series = scan_library(root, st)
    jobs, present = make_plan([(series[0], rule)], dev, st)
    assert [j.rel.name for j in jobs] == ["03. c.mp3"] and present["car"] == 2
    core.execute(jobs, dev, st, tmp_path / "tmp")
    assert out.read_bytes() == b"MINE"
    assert (drive / "R" / "Rokujouma" / "03. c.mp3").exists()


def test_not_ticked_means_nothing(tmp_path):
    root = tmp_path / "lib"
    (root / "A").mkdir(parents=True)
    (root / "A" / "x.mp3").write_bytes(b"x")
    st = cfg_settings(CAR)
    series = scan_library(root, st)
    jobs, _ = make_plan([(series[0], Rule(name="A", group="A"))], {"car": Pendrive(str(tmp_path), "Car")}, st)
    assert jobs == []


def test_v0_and_no_art_flags():
    s = Settings(quality="V0", keep_art=False)
    cmd = core.ffmpeg_cmd("ffmpeg", Path("a.flac"), Path("o.mp3"), s)
    assert "-q:a" in cmd and "0" in cmd and "-vn" in cmd
    assert "320k" in core.ffmpeg_cmd("ffmpeg", Path("a.flac"), Path("o.mp3"), Settings())


def test_per_file_overrides(tmp_path):
    root = tmp_path / "lib"
    for n in ("a.mp3", "sub/b.mp3", "sub/c.mp3"):
        (root / "S" / n).parent.mkdir(parents=True, exist_ok=True)
        (root / "S" / n).write_bytes(b"x")
    st = cfg_settings(CAR)
    s = scan_library(root, st)[0]
    dev = {"car": Pendrive(str(tmp_path / "E"), "Car")}

    def planned(rule):
        return sorted(j.rel.name for j in make_plan([(s, rule)], dev, st)[0])

    on = {"car": True}
    # whole series, but not the folder "sub" and then c.mp3 back in
    assert planned(Rule(name="S", group="S", ticks=on)) == ["a.mp3", "b.mp3", "c.mp3"]
    assert planned(Rule(name="S", group="S", ticks=on, overs={"car": {"sub": False}})) == ["a.mp3"]
    assert planned(Rule(name="S", group="S", ticks=on, overs={"car": {"sub": False, "sub/c.mp3": True}})) == ["a.mp3", "c.mp3"]
    # series not ticked, only one file picked
    assert planned(Rule(name="S", group="S", overs={"car": {"sub/b.mp3": True}})) == ["b.mp3"]
    assert Rule(overs={"car": {"x": True}}).any_wanted("car") and not Rule(overs={"car": {"x": False}}).any_wanted("car")


def test_group_shorthand():
    assert core.normalize_group("!") == "!Current Season"
    assert core.normalize_group(" y ") == "Y"
    assert core.normalize_group("#") == "#"
    assert core.normalize_group("!Current Season") == "!Current Season"


def test_flatten_keep_and_collisions(tmp_path):
    root = tmp_path / "lib"
    for n in ("01.mp3", "CD/01.mp3", "CD/02.mp3", "Live/05.mp3"):
        (root / "K" / n).parent.mkdir(parents=True, exist_ok=True)
        (root / "K" / n).write_bytes(b"x")
    st = cfg_settings(CAR)
    s = scan_library(root, st)[0]
    dev = {"car": Pendrive(str(tmp_path / "E"), "Car")}
    on = {"car": True}
    skipped = []
    jobs, _ = make_plan([(s, Rule(name="K", group="K", ticks=on))], dev, st, skipped=skipped)
    assert sorted(j.rel.as_posix() for j in jobs) == ["K/K/01.mp3", "K/K/02.mp3", "K/K/05.mp3"]
    assert len(skipped) == 1 and "CD" in skipped[0]  # CD/01.mp3 collides with 01.mp3 once flattened
    # keep only the Live subfolder; CD stays flattened
    jobs, _ = make_plan([(s, Rule(name="K", group="K", ticks=on, keep_over={"Live": True}))], dev, st)
    assert "K/K/Live/05.mp3" in {j.rel.as_posix() for j in jobs}
    # keep everything, but not CD
    jobs, _ = make_plan([(s, Rule(name="K", group="K", ticks=on, keep_subs=True, keep_over={"CD": False}))], dev, st)
    assert "K/K/Live/05.mp3" in {j.rel.as_posix() for j in jobs}


def test_ignore_strings_and_include_override(tmp_path):
    root = tmp_path / "lib"
    for n in ("01. Song.mp3", "02. Song (Instrumental).mp3", "03. Song (off vocal).mp3", "04. TV size ver.mp3"):
        (root / "K").mkdir(parents=True, exist_ok=True)
        (root / "K" / n).write_bytes(b"x")
    st = cfg_settings(CAR, ignore=["(Instrumental)", "(Off Vocal)", " "])  # blank entries do nothing
    s = scan_library(root, st)[0]
    dev = {"car": Pendrive(str(tmp_path / "E"), "Car")}
    rule = Rule(name="K", group="K", ticks={"car": True})
    assert core.ignore_match(st, "x (INSTRUMENTAL).flac") == "(instrumental)"
    assert sorted(j.rel.name for j in make_plan([(s, rule)], dev, st)[0]) == ["01. Song.mp3", "04. TV size ver.mp3"]
    # a false positive: put one back by hand
    rule.include_over["02. Song (Instrumental).mp3"] = True
    assert "02. Song (Instrumental).mp3" in [j.rel.name for j in make_plan([(s, rule)], dev, st)[0]]
    assert core.omitted_by(st, rule, s, s.files[1]) == ""
    assert core.omitted_by(st, rule, s, s.files[2]) == "(off vocal)"


def test_generic_devices_patterns_and_two_adb_phones_ids(tmp_path):
    # the same series goes to a drive with letters and to a plain folder, each with its own layout
    root = tmp_path / "lib"
    (root / "Rokujouma").mkdir(parents=True)
    (root / "Rokujouma" / "01.mp3").write_bytes(b"x")
    a, b = tmp_path / "A", tmp_path / "B"
    cfgs = [DeviceCfg("a", "Pen", "folder", str(a), "{group}/{series}"),
            DeviceCfg("b", "Backup", "folder", str(b), "Music/{series}")]
    st = Settings(devices=cfgs)
    s = scan_library(root, st)[0]
    devs = {c.id: core.make_device(c, "adb") for c in cfgs}
    jobs, _ = make_plan([(s, Rule(name="Rokujouma", group="R", ticks={"a": True, "b": True}))], devs, st)
    assert sorted((j.device, j.rel.as_posix()) for j in jobs) == [("a", "R/Rokujouma/01.mp3"),
                                                                  ("b", "Music/Rokujouma/01.mp3")]
    assert core.execute(jobs, devs, st, tmp_path / "tmp")["ok"] == 2
    assert (a / "R" / "Rokujouma" / "01.mp3").exists() and (b / "Music" / "Rokujouma" / "01.mp3").exists()


def test_legacy_settings_and_rules_are_converted(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / "settings.json").write_text(
        '{"root": "D:/Music", "quality": "V2", "pendrive": "F:", "phone_music": "/storage/AAAA-BBBB/Music"}')
    (home / "rules.json").write_text(
        '{"Yuru Yuri": {"name": "Yuru Yuri", "group": "Y", "car": true, "phone": false, "car_over": {"S2": false}},'
        ' "ゆるゆり": {"name": "Yuru Yuri JP", "group": "!Current Season", "car": true},'
        ' "Rokujouma": {"name": "Rokujouma", "group": "R"}}')
    (home / "status.json").write_text('{"Yuru Yuri": {"mtime": 1.0, "n": 3, "Car": 0, "Phone": null}}')
    core.migrate_legacy(home)
    assert core.list_profiles(home) == [("music", "Music")]
    pd = core.profile_dir(home, "music")
    st = Settings.load(pd / "settings.json")
    assert st.root == "D:/Music" and st.quality == "V2"
    assert [(d.id, d.kind, d.root, d.pattern) for d in st.devices] == [
        ("car", "folder", "F:", "{group}/{series}"), ("phone", "adb", "/storage/AAAA-BBBB/Music", "{series}")]
    rules = core.load_rules(pd / "rules.json")
    y = rules["Yuru Yuri"]
    assert y.ticks == {"car": True, "phone": False} and y.overs == {"car": {"S2": False}}
    assert not y.group_manual  # Y was just the automatic letter of the folder name
    assert rules["ゆるゆり"].group_manual  # a hand-typed one is kept
    assert not rules["Rokujouma"].group_manual
    import json

    assert json.loads((pd / "status.json").read_text())["Yuru Yuri"]["car"] == 0
    # retiring a profile never erases anything
    core.retire_profile(home, "music")
    assert core.list_profiles(home) == [] and (home / "profiles" / "_music" / "rules.json").exists()


def test_profile_templates_and_custom_conversion_command():
    video = core.template_settings("video", "Dashcam")
    assert video.preset == "custom" and video.devices == [] and video.loose_tag == "none"
    assert video.is_convert(Path("a/REC_001.MP4")) and not video.is_convert(Path("x.mkv"))
    assert video.out_extension() == ".mkv"
    cmd = core.ffmpeg_cmd("ffmpeg", Path("a.mp4"), Path("o.mkv"), video, sidecar=Path("a.srt"))
    assert cmd[cmd.index("-i") + 1] == "a.mp4" and cmd.count("-i") == 2
    assert "hevc_nvenc" in cmd and cmd[-1] == "o.mkv"
    copy = core.template_settings("copy", "Other", video)
    assert copy.name == "Other" and copy.ffmpeg_args == video.ffmpeg_args and copy.root == ""


@pytest.mark.skipif(not HAS_FFMPEG, reason="needs ffmpeg")
def test_custom_video_conversion_with_subtitles(tmp_path):
    rec = tmp_path / "rec"
    rec.mkdir()
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=duration=1:size=160x120:rate=10",
                    "-pix_fmt", "yuv420p", str(rec / "clip1.mp4")], check=True)
    (rec / "clip1.srt").write_text("1\n00:00:00,000 --> 00:00:00,800\nhello\n", encoding="utf-8")
    dest = tmp_path / "pen"
    cfg = DeviceCfg("pen", "Pen", "folder", str(dest), "")  # straight into the root
    st = Settings(name="Dashcam", preset="custom", extensions=".mp4", convert_exts=".mp4", out_ext=".mkv",
                  ffmpeg_args="-c:v libx264 -crf 40 -preset ultrafast", sidecar_ext=".srt", loose_tag="none",
                  devices=[cfg])
    series = scan_library(rec, st)
    assert [x.key for x in series] == ["(loose files)"]
    dev = {"pen": core.make_device(cfg, "adb")}
    jobs, _ = make_plan([(series[0], Rule(name="x", ticks={"pen": True}))], dev, st)
    assert [j.rel.as_posix() for j in jobs] == ["clip1.mkv"] and jobs[0].convert
    assert core.execute(jobs, dev, st, tmp_path / "tmp")["ok"] == 1
    out = dest / "clip1.mkv"
    assert out.exists()
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(out)],
                           capture_output=True, text=True).stdout.split()
    assert "video" in probe and "subtitle" in probe  # the .srt of the same name went in
    assert not (tmp_path / "tmp").exists()


def _fake_adb(tmp_path):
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
    if not os.path.isdir(real(base)):
        sys.stderr.write("find: No such file or directory\n"); sys.exit(1)
    for d, _dirs, files in os.walk(real(base)):
        for f in files:
            full = os.path.join(d, f)
            ph = "/" + os.path.relpath(full, root).replace(os.sep, "/")
            print(("%d|%s" % (os.path.getsize(full), ph)) if "stat" in cmd else ph)
elif args[0] == "pull":
    rest = [a for a in args[1:] if a != "-a"]
    shutil.copyfile(real(rest[0]), rest[1])
""", encoding="utf-8")
    wrapper = tmp_path / "adb"
    wrapper.write_text(f'#!/bin/sh\nexec {sys.executable} {script} "$@"\n')
    wrapper.chmod(0o755)
    return str(wrapper)


def test_pull_from_phone(tmp_path, monkeypatch):
    if os.name == "nt":
        pytest.skip("POSIX shell wrapper")
    adb = _fake_adb(tmp_path)
    phone = tmp_path / "phone"
    cam = phone / "storage/emulated/0/DCIM/OpenCamera"
    (cam / "sub").mkdir(parents=True)
    (cam / "VID_1.mp4").write_bytes(b"1111")
    (cam / "VID_1.srt").write_bytes(b"s")
    (cam / "sub" / "VID_2.mp4").write_bytes(b"22")
    monkeypatch.setenv("FAKE_PHONE", str(phone))
    dest = tmp_path / "pc"
    dest.mkdir()
    remote = core.PHONE_PULL_DEFAULT
    r = core.pull_from_phone(adb, "SER123", remote, dest)
    assert (r["pulled"], r["updated"], r["skipped"], r["failed"]) == (3, 0, 0, 0)
    assert (dest / "sub" / "VID_2.mp4").read_bytes() == b"22" and not list(dest.rglob("*.part"))
    r = core.pull_from_phone(adb, "", remote + "/", dest)
    assert (r["pulled"], r["skipped"]) == (0, 3)
    (cam / "VID_1.mp4").write_bytes(b"11112222")  # was still being recorded
    r = core.pull_from_phone(adb, "", remote, dest)
    assert (r["pulled"], r["updated"], r["skipped"]) == (0, 1, 2)
    assert (dest / "VID_1.mp4").read_bytes() == b"11112222"
    with pytest.raises(RuntimeError):
        core.pull_from_phone(adb, "", "/storage/emulated/0/Nope", dest)
    assert core.Settings().pull_dir == "/storage/emulated/0/DCIM/OpenCamera"
