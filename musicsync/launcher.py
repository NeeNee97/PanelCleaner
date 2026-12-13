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


def _install_error_handling() -> None:
    """Windowed exe has no console: write every unexpected error to data/musicsync.log and show it."""
    import logging
    import traceback

    home = Path(os.environ.get("MUSICSYNC_HOME") or (Path(sys.executable).parent / "data"))
    home.mkdir(parents=True, exist_ok=True)
    log = home / "musicsync.log"
    logging.basicConfig(filename=str(log), level=logging.INFO, filemode="a",
                        format="%(asctime)s %(levelname)s %(message)s")
    if sys.stdout is None:
        sys.stdout = open(log, "a", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = sys.stdout

    def hook(etype, value, tb):
        text = "".join(traceback.format_exception(etype, value, tb))
        logging.error(text)
        try:
            from PySide6 import QtWidgets as Qw

            if Qw.QApplication.instance():
                box = Qw.QMessageBox(Qw.QMessageBox.Icon.Critical, "MusicSync - unexpected error",
                                     f"Something broke. It was also saved in:\n{log}")
                box.setDetailedText(text)
                box.exec()
        except Exception:
            pass

    sys.excepthook = hook


def run() -> int:
    if "--selftest" in sys.argv:
        return _selftest()
    _install_error_handling()
    from musicsync.app import main

    return main()


if __name__ == "__main__":
    sys.exit(run())
