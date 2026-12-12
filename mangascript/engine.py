"""OCR engine: Panel Cleaner's text detector + Manga OCR, run in-process without its cleaning pipeline.

Everything heavy (torch, manga_ocr, opencv) is imported lazily, so the editor itself starts fast and
the model-free parts of the app stay testable.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Callable, Optional

# One detected text block: (text, (x1, y1, x2, y2)) in ORIGINAL image pixels.
Detected = tuple[str, tuple[int, int, int, int]]

CV2_MODEL_NAME = "comictextdetector.pt.onnx"


class Cancelled(Exception):
    pass


class OcrEngine:
    def __init__(self, data_dir: Path):
        """
        :param data_dir: Folder for models (data_dir/models) and scratch files (data_dir/cache).
        """
        self.data_dir = Path(data_dir)
        self.models_dir = self.data_dir / "models"
        self.cache_dir = self.data_dir / "cache"
        self._manga_ocr = None

    # ---------------------------------------------------------------- setup
    def model_path(self) -> Path:
        return self.models_dir / CV2_MODEL_NAME

    def _config(self, reading_order: str):
        import pcleaner.config as cfg
        import pcleaner.ocr.supported_languages as osl

        config = cfg.Config()
        config.cache_dir = self.cache_dir
        config.default_cv2_model_path = self.model_path()
        profile = config.current_profile
        pre = profile.preprocessor
        pre.ocr_enabled = True
        pre.ocr_max_size = 10**10  # OCR every box
        pre.ocr_blacklist_pattern = ".*"  # and report every box
        pre.ocr_language = osl.LanguageCode.jpn
        pre.ocr_use_tesseract = False
        pre.ocr_engine = cfg.OCREngine.MANGAOCR
        pre.reading_order = cfg.ReadingOrder(reading_order)
        profile.text_detector.concurrent_models = 1  # no multiprocessing (breaks when frozen)
        profile.general.split_long_strips = False
        return config

    def ensure_models(self) -> None:
        """Download the text detector model if it is not bundled next to the program."""
        self.models_dir.mkdir(parents=True, exist_ok=True)
        if not self.model_path().is_file():
            from pcleaner import model_downloader as md

            got = md.download_cv2_model(self.models_dir)
            if got is None or not self.model_path().is_file():
                raise RuntimeError(
                    "The text detection model is missing and could not be downloaded.\n"
                    f"Put {CV2_MODEL_NAME} into: {self.models_dir}"
                )

    # ---------------------------------------------------------------- OCR of a crop
    def ocr_image(self, pil_image) -> str:
        """Run Manga OCR on a PIL image (used for boxes the user draws)."""
        if self._manga_ocr is None:
            from pcleaner.ocr.ocr_mangaocr import MangaOcr

            self._manga_ocr = MangaOcr()
        return self._manga_ocr(pil_image).strip()

    # ---------------------------------------------------------------- whole pages
    def process(
        self,
        image_paths: list[Path],
        reading_order: str = "manga",
        progress: Optional[Callable[[str, int, int], None]] = None,
        should_cancel: Optional[Callable[[], bool]] = None,
    ) -> dict[str, list[Detected]]:
        """Detect text blocks and read them. Returns {image path: [(text, box), ...]} in reading order."""
        progress = progress or (lambda *_: None)
        should_cancel = should_cancel or (lambda: False)

        import pcleaner.preprocessor as pp
        import pcleaner.ocr.ocr as ocr
        import pcleaner.config as cfg
        from pcleaner.comic_text_detector.inference import TextDetector
        from pcleaner.ctd_interface import process_image

        self.ensure_models()
        config = self._config(reading_order)
        profile = config.current_profile

        cache = config.get_cleaner_cache_dir()
        for item in cache.glob("*"):
            try:
                shutil.rmtree(item) if item.is_dir() else item.unlink()
            except OSError:
                pass

        total = len(image_paths)
        progress("Loading the text detector…", 0, total)
        model = TextDetector(model_path=str(self.model_path()), input_size=1024, device="cpu")

        for i, path in enumerate(image_paths):
            if should_cancel():
                raise Cancelled()
            progress(f"Finding text: {Path(path).name}", i, total)
            process_image(
                Path(path),
                model,
                cache,
                profile.general.input_height_lower_target,
                profile.general.input_height_upper_target,
            )
        del model

        progress("Loading the OCR model…", 0, total)
        factory = ocr.build_ocr_engine_factory(False, cfg.OCREngine.MANGAOCR)

        results: dict[str, list[Detected]] = {str(Path(p).resolve()): [] for p in image_paths}
        json_files = sorted(cache.glob("*#raw.json"))
        for j, jf in enumerate(json_files):
            if should_cancel():
                raise Cancelled()
            progress(f"Reading text ({j + 1}/{len(json_files)})", j, len(json_files))
            analytic = pp.prep_json_file(
                jf,
                preprocessor_conf=profile.preprocessor,
                cache_masks=False,
                ocr_engine_factory=factory,
                cache_masks_ocr=False,
                performing_ocr=True,
            )
            if not analytic:
                continue
            key = str(Path(analytic.path).resolve())
            bucket = results.setdefault(key, [])
            for text, box in analytic.removed_box_data:
                bucket.append((text.strip(), tuple(int(v) for v in box.as_tuple)))
        progress("Done", total, total)
        return results
