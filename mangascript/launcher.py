"""Entry point for the portable build: keep every model/cache inside the program's own folder."""

import multiprocessing
import os
import sys
from pathlib import Path


def _setup_env() -> None:
    base = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path.cwd()
    data = Path(os.environ.get("MANGASCRIPT_HOME", base / "data"))
    os.environ["MANGASCRIPT_HOME"] = str(data)
    hf = data / "hf_home"
    hf.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("HF_HOME", str(hf))
    os.environ.setdefault("HF_HUB_CACHE", str(hf / "hub"))
    os.environ.setdefault("TRANSFORMERS_CACHE", str(hf / "hub"))
    if (hf / "hub").exists() and any((hf / "hub").iterdir()):
        os.environ.setdefault("HF_HUB_OFFLINE", "1")  # models are bundled: never touch the network
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")


def _selftest() -> int:
    """Import everything the OCR needs and run a tiny torchvision op. Writes data/selftest.txt."""
    import traceback

    out = Path(os.environ["MANGASCRIPT_HOME"]) / "selftest.txt"
    try:
        import torch
        import torchvision

        boxes = torch.tensor([[0.0, 0, 10, 10], [1, 1, 11, 11]])
        torchvision.ops.nms(boxes, torch.tensor([0.9, 0.8]), 0.5)
        import pcleaner.preprocessor  # noqa: F401  (pulls in manga_ocr + transformers)
        import pcleaner.ocr.ocr  # noqa: F401
        from pcleaner.comic_text_detector.inference import TextDetector  # noqa: F401
        import mangascript.app  # noqa: F401
        from pcleaner.ocr.ocr_mangaocr import MangaOcr

        MangaOcr().initialize_model()  # loads the bundled model and runs its warm-up image

        out.write_text(f"OK torch {torch.__version__} torchvision {torchvision.__version__}\n")
        return 0
    except BaseException:
        out.write_text("FAILED\n" + traceback.format_exc())
        return 1


def run() -> int:
    multiprocessing.freeze_support()
    _setup_env()
    if "--selftest" in sys.argv:
        return _selftest()
    import logging

    log = Path(os.environ["MANGASCRIPT_HOME"]) / "mangascript.log"
    logging.basicConfig(filename=str(log), level=logging.INFO, filemode="w",
                        format="%(asctime)s %(levelname)s %(message)s")
    if sys.stdout is None:  # windowed exe: keep print() from crashing
        sys.stdout = open(log, "a", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = sys.stdout
    from mangascript.app import main

    return main()


if __name__ == "__main__":
    sys.exit(run())
