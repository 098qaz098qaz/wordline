from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from shadowing_player.runtime.bundle_paths import bundle_internal_dir, executable_dir
from shadowing_player.runtime.diagnostics import configure_file_logging
from shadowing_player.studio.library import StudyLibrary
from shadowing_player.studio.recognition import MODEL_NAME
from shadowing_player.studio.translation import TRANSLATION_MODEL
from shadowing_player.studio.window import StudioWindow


def data_dir() -> Path:
    if "WORDLINE_DATA_DIR" in os.environ:
        return Path(os.environ["WORDLINE_DATA_DIR"])
    return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Wordline"


def _model(name: str) -> Path:
    external = executable_dir() / "models" / name
    return external if external.is_dir() else bundle_internal_dir() / "models" / name


def main() -> int:
    parser = argparse.ArgumentParser(description="逐词 · 英语跟读")
    parser.add_argument("video", type=Path, nargs="?")
    parser.add_argument("--play", action="store_true", help="打开媒体并立即播放")
    args = parser.parse_args()
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ.setdefault("QT_MEDIA_BACKEND", "ffmpeg")
    application = QApplication(sys.argv[:1])
    application.setApplicationName("Wordline")
    application.setApplicationDisplayName("逐词 · 英语跟读")
    root = bundle_internal_dir()
    assets = root / "assets" / "studio"
    application.setWindowIcon(QIcon(str(assets / "wordline.ico")))
    logging.getLogger().setLevel(logging.INFO)

    try:
        configure_file_logging(data_dir())
        library = StudyLibrary(data_dir() / "study.sqlite3")
        window = StudioWindow(library, _model(MODEL_NAME), _model(TRANSLATION_MODEL))
        window.show()
        if args.video is not None:
            QTimer.singleShot(0, lambda: window.import_media([args.video], autoplay=args.play))
        return application.exec()
    except Exception as exc:
        logging.exception("Wordline could not start")
        QMessageBox.critical(None, "逐词 · 启动失败", str(exc))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
