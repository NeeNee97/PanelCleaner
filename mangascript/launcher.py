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


def run() -> int:
    multiprocessing.freeze_support()
    _setup_env()
    from mangascript.app import main

    return main()


if __name__ == "__main__":
    sys.exit(run())
