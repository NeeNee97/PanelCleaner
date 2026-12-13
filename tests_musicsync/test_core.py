import shutil
import subprocess
from pathlib import Path, PurePosixPath

import pytest

from musicsync import core
from musicsync.core import Pendrive, Rule, Settings, auto_group, make_plan, sanitize, scan_library, split_series_name

HAS_FFMPEG = shutil.which("ffmpeg") is not None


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
    series = scan_library(root, Settings())
    assert [s.key for s in series] == ["Yuru Yuri"]
    s = series[0]
    keep = Rule(name="Yuru Yuri", keep_subs=True)
    rels = {core.dest_rel("Yuru Yuri", "Y", s, f, keep)[0].as_posix(): core.dest_rel("Yuru Yuri", "Y", s, f, keep)[1]
            for f in s.files}
    assert rels == {"Y/Yuru Yuri/S2-Carason/01. ない・ない.mp3": True, "Y/Yuru Yuri/02.mp3": False}
    # default: subfolders are ignored (flattened)
    flat = {core.dest_rel("Yuru Yuri", "Y", s, f, Rule(name="Yuru Yuri"))[0].as_posix() for f in s.files}
    assert flat == {"Y/Yuru Yuri/01. ない・ない.mp3", "Y/Yuru Yuri/02.mp3"}
    # phone: no group folder
    rel, _ = core.dest_rel("Yuru Yuri", None, s, s.files[0])
    assert rel.parts[0] == "Yuru Yuri"


@pytest.mark.skipif(not HAS_FFMPEG, reason="needs ffmpeg")
def test_plan_and_execute_never_overwrites(tmp_path):
    root = tmp_path / "lib"
    make_flac(root / "Rokujouma" / "01. 魔法少女.flac")
    make_flac(root / "Rokujouma" / "02. b.flac")
    drive = tmp_path / "E"
    drive.mkdir()
    dev = {"Car": Pendrive(str(drive))}
    series = scan_library(root, Settings())
    rule = Rule(name="Rokujouma", group="R", car=True)
    jobs, present = make_plan([(series[0], rule)], dev)
    assert len(jobs) == 2 and all(j.convert for j in jobs)
    res = core.execute(jobs, dev, Settings(), tmp_path / "tmp")
    assert res["ok"] == 2 and res["failed"] == 0
    out = drive / "R" / "Rokujouma" / "01. 魔法少女.mp3"
    assert out.exists() and out.stat().st_size > 1000
    assert not (tmp_path / "tmp").exists()
    # existing file is left alone, new one added later
    out.write_bytes(b"MINE")
    make_flac(root / "Rokujouma" / "03. c.flac")
    series = scan_library(root, Settings())
    jobs, present = make_plan([(series[0], rule)], dev)
    assert [j.rel.name for j in jobs] == ["03. c.mp3"] and present["Car"] == 2
    core.execute(jobs, dev, Settings(), tmp_path / "tmp")
    assert out.read_bytes() == b"MINE"
    assert (drive / "R" / "Rokujouma" / "03. c.mp3").exists()


def test_not_ticked_means_nothing(tmp_path):
    root = tmp_path / "lib"
    (root / "A").mkdir(parents=True)
    (root / "A" / "x.mp3").write_bytes(b"x")
    series = scan_library(root, Settings())
    jobs, _ = make_plan([(series[0], Rule(name="A", group="A"))], {"Car": Pendrive(str(tmp_path))})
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
    s = scan_library(root, Settings())[0]
    dev = {"Car": Pendrive(str(tmp_path / "E"))}

    def planned(rule):
        return sorted(j.rel.name for j in make_plan([(s, rule)], dev)[0])

    # whole series, but not the folder "sub" and then c.mp3 back in
    assert planned(Rule(name="S", group="S", car=True)) == ["a.mp3", "b.mp3", "c.mp3"]
    assert planned(Rule(name="S", group="S", car=True, car_over={"sub": False})) == ["a.mp3"]
    assert planned(Rule(name="S", group="S", car=True, car_over={"sub": False, "sub/c.mp3": True})) == ["a.mp3", "c.mp3"]
    # series not ticked, only one file picked
    assert planned(Rule(name="S", group="S", car_over={"sub/b.mp3": True})) == ["b.mp3"]
    assert Rule(car_over={"x": True}).any_wanted("Car") and not Rule(car_over={"x": False}).any_wanted("Car")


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
    s = scan_library(root, Settings())[0]
    dev = {"Car": Pendrive(str(tmp_path / "E"))}
    skipped = []
    jobs, _ = make_plan([(s, Rule(name="K", group="K", car=True))], dev, skipped=skipped)
    assert sorted(j.rel.as_posix() for j in jobs) == ["K/K/01.mp3", "K/K/02.mp3", "K/K/05.mp3"]
    assert len(skipped) == 1 and "CD" in skipped[0]  # CD/01.mp3 collides with 01.mp3 once flattened
    # keep only the Live subfolder; CD stays flattened
    jobs, _ = make_plan([(s, Rule(name="K", group="K", car=True, keep_over={"Live": True}))], dev)
    assert "K/K/Live/05.mp3" in {j.rel.as_posix() for j in jobs}
    # keep everything, but not CD
    jobs, _ = make_plan([(s, Rule(name="K", group="K", car=True, keep_subs=True, keep_over={"CD": False}))], dev)
    assert "K/K/Live/05.mp3" in {j.rel.as_posix() for j in jobs}
