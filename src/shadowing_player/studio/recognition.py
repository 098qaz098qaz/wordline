from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

import av
from PySide6.QtCore import QThread, Signal

from shadowing_player.studio.library import StudyLibrary, media_fingerprint
from shadowing_player.studio.translation import translate_segments
from shadowing_player.transcription.model_manager import ModelManager
from shadowing_player.transcription.postprocessor import (
    TranscriptSegment,
    TranscriptWord,
    prepare_segments,
)
from shadowing_player.transcription.service import TranscriptionCancelled, TranscriptionService


LOGGER = logging.getLogger(__name__)
MODEL_NAME = "faster-whisper-base.en"


def _audio_offset_ms(path: Path) -> int:
    with av.open(str(path)) as media:
        if not media.streams.audio:
            raise ValueError("这个视频没有可识别的音轨。")
        audio = media.streams.audio[0]
        media_start = (media.start_time or 0) / av.time_base
        audio_start = (
            float(audio.start_time * audio.time_base) if audio.start_time is not None else media_start
        )
        return round((audio_start - media_start) * 1000)


def practice_segments(
    transcript: list[TranscriptSegment], offset_ms: int = 0
) -> list[TranscriptSegment]:
    phrases = []
    for segment in transcript:
        words = []
        for word in segment.words:
            if not word.text.strip():
                continue
            start = max(0, word.start_ms + offset_ms)
            end = max(start + 1, word.end_ms + offset_ms)
            words.append(TranscriptWord(start, end, word.text.strip()))
            if word.text.rstrip("\"')”’").endswith((".", "?", "!")):
                phrases.append(_phrase(words))
                words = []
        if words:
            phrases.append(_phrase(words))

    # The upstream splitter preserves word timing at pauses inside long phrases.
    return [
        segment for segment in prepare_segments(phrases, minimum_ms=0, maximum_ms=6_500)
        if segment.words
    ]


def _phrase(words: list[TranscriptWord]) -> TranscriptSegment:
    return TranscriptSegment(
        words[0].start_ms, words[-1].end_ms,
        " ".join(word.text for word in words), tuple(words),
    )


def _no_download(*_args, **_kwargs) -> str:
    raise FileNotFoundError("内置英文识别模型缺失。")


def recognize_media(
    path: Path,
    model_dir: Path,
    progress: Callable[[int], None],
    phase: Callable[[str], None],
    cancelled: Callable[[], bool],
) -> list[TranscriptSegment]:
    if not all((model_dir / item).is_file() for item in ("model.bin", "config.json", "tokenizer.json")):
        raise FileNotFoundError(f"内置英文识别模型缺失：{model_dir}")
    offset = _audio_offset_ms(path)
    service = TranscriptionService(path.parent, ModelManager(model_dir, _no_download), language="en")
    return practice_segments(service.recognize(path, progress, phase, cancelled), offset)


class RecognitionJob(QThread):
    step = Signal(str)
    progress = Signal(int)
    completed = Signal(object, bool)
    identified = Signal(str)
    translating = Signal()
    translation_ready = Signal(object, bool)
    translation_failed = Signal(str)
    failed = Signal(str)

    def __init__(
        self, path: Path, library: StudyLibrary, model_dir: Path, translation_dir: Path, revision: int
    ) -> None:
        super().__init__()
        self.path = path
        self.library = library
        self.model_dir = model_dir
        self.translation_dir = translation_dir
        self.revision = revision

    def run(self) -> None:
        cancelled = self.isInterruptionRequested
        try:
            stamp = self.path.stat()
            self.step.emit("checking_cache")
            fingerprint = media_fingerprint(self.path, cancelled)
            if cancelled():
                return
            self.identified.emit(fingerprint)
            segments = self.library.cached(fingerprint)
            hit = segments is not None
            if not hit:
                segments = recognize_media(
                    self.path, self.model_dir, self.progress.emit, self.step.emit, cancelled
                )
            if cancelled():
                return
            current = self.path.stat()
            if (stamp.st_size, stamp.st_mtime_ns) != (current.st_size, current.st_mtime_ns):
                raise ValueError("视频在读取期间被修改。请重新导入。")
            if not hit:
                self.library.save_transcript(fingerprint, segments)
            LOGGER.info("%s (%d segments): %s",
                        "Loaded cached transcript" if hit else "Saved new transcript",
                        len(segments), self.path)
            self.completed.emit(segments, hit)
            if segments:
                self._translate(fingerprint, segments)
        except TranscriptionCancelled:
            return
        except Exception as exc:
            LOGGER.exception("Recognition failed for %s", self.path)
            if not cancelled():
                self.failed.emit(str(exc))

    def _translate(self, fingerprint: str, segments: list[TranscriptSegment]) -> None:
        cancelled = self.isInterruptionRequested
        try:
            cached = self.library.cached_translation(fingerprint, len(segments))
            if cached is not None:
                LOGGER.info("Loaded cached translation (%d segments): %s", len(cached), self.path)
                self.translation_ready.emit(cached, True)
                return
            self.translating.emit()
            values = translate_segments(segments, self.translation_dir, self.progress.emit, cancelled)
            if not cancelled():
                self.library.save_translation(fingerprint, values)
                LOGGER.info("Saved new translation (%d segments): %s", len(values), self.path)
                self.translation_ready.emit(values, False)
        except TranscriptionCancelled:
            return
        except Exception as exc:
            LOGGER.exception("Translation failed for %s", self.path)
            if not cancelled():
                self.translation_failed.emit(str(exc))
