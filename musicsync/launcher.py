import os
import subprocess
import sys
from pathlib import Path


def _selftest() -> int:
    out = Path(os.environ.get("MUSICSYNC_HOME") or (Path(sys.executable).parent / "data"))
    out.mkdir(parents=True, exist_ok=True)
    lines, ok = [], True
    try:
        from musicsync import core
        import mutagen  # noqa: F401
        import musicsync.app  # noqa: F401

        for tool, arg in (("ffmpeg", "-version"), ("adb", "version")):
            exe = core.find_tool(tool)
            r = subprocess.run([exe, arg], capture_output=True, creationflags=core.NO_WINDOW)
            good = r.returncode == 0
            ok &= good
            lines.append(f"{tool}: {'OK' if good else 'FAILED'} ({exe})")
    except BaseException:
        import traceback

        ok = False
        lines.append(traceback.format_exc())
    (out / "selftest.txt").write_text(("OK\n" if ok else "FAILED\n") + "\n".join(lines))
    return 0 if ok else 1


def run() -> int:
    if "--selftest" in sys.argv:
        return _selftest()
    from musicsync.app import main

    return main()


if __name__ == "__main__":
    sys.exit(run())
