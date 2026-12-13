from __future__ import annotations

from dataclasses import replace
from difflib import SequenceMatcher
import logging
import re
from collections.abc import Callable
from io import BytesIO
from pathlib import Path

import av
from numpy import float32, frombuffer, int16, ndarray
from opencc import OpenCC
from PySide6.QtCore import QThread, Signal

from shadowing_player.studio.library import StudyLibrary, media_fingerprint
from shadowing_player.studio.speech import reproduce_legacy_timings
from shadowing_player.studio.speech_cues import read_script_chunk
from shadowing_player.studio.text import join_words
from shadowing_player.studio.translation import translate_segments
from shadowing_player.transcription.model_manager import ModelManager
from shadowing_player.transcription.postprocessor import (
    TranscriptSegment,
    TranscriptWord,
    prepare_segments,
)
from shadowing_player.transcription.service import TranscriptionCancelled, TranscriptionService


LOGGER = logging.getLogger(__name__)
MODEL_NAME = "faster-whisper-small"
SAMPLE_RATE = 16_000
_CHINESE_MARK = re.compile(r"(?<=[\u3400-\u9fff])[,!?;:]")
_FULL_WIDTH = str.maketrans(",!?;:", "，！？；：")


def _audio_track(path: Path) -> tuple[int, int]:
    with av.open(str(path)) as media:
        audio = media.streams.best("audio")
        if audio is None:
            raise ValueError("这个文件没有可识别的音轨。")
        ordinal = next(i for i, stream in enumerate(media.streams.audio) if stream.index == audio.index)
        media_start = (media.start_time or 0) / av.time_base
        audio_start = (
            float(audio.start_time * audio.time_base) if audio.start_time is not None else media_start
        )
        return ordinal, round((audio_start - media_start) * 1000)


def _decode_track(path: Path, track: int, cancelled: Callable[[], bool]) -> ndarray:
    if track == 0:
        from faster_whisper.audio import decode_audio

        return decode_audio(str(path), sampling_rate=SAMPLE_RATE)

    resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
    samples = BytesIO()
    with av.open(str(path), metadata_errors="ignore") as media:
        stream = media.streams.audio[track]
        for packet in media.demux(stream):
            if cancelled():
                raise TranscriptionCancelled()
            try:
                frames = packet.decode()
            except av.error.InvalidDataError:
                continue
            for frame in frames:
                frame.pts = None
                for decoded in resampler.resample(frame):
                    samples.write(decoded.to_ndarray())
        for decoded in resampler.resample(None):
            samples.write(decoded.to_ndarray())
    return frombuffer(samples.getbuffer(), dtype=int16).astype(float32) / 32768


def practice_segments(
    transcript: list[TranscriptSegment], offset_ms: int = 0
) -> list[TranscriptSegment]:
    simplifier = OpenCC("t2s")

    def normalize(text: str) -> str:
        return _CHINESE_MARK.sub(lambda mark: mark.group().translate(_FULL_WIDTH),
                                 simplifier.convert(text.strip()))

    phrases = []
    for segment in transcript:
        words = []
        for word in segment.words:
            if not word.text.strip():
                continue
            start = max(0, word.start_ms + offset_ms)
            end = max(start + 1, word.end_ms + offset_ms)
            words.append(TranscriptWord(start, end, normalize(word.text)))
            if word.text.rstrip("\"')”’）").endswith((".", "?", "!", "。", "？", "！")):
                phrases.append(_phrase(words))
                words = []
        if words:
            phrases.append(_phrase(words))
        elif not segment.words and segment.text.strip():
            start = max(0, segment.start_ms + offset_ms)
            end = max(start + 1, segment.end_ms + offset_ms)
            phrases.append(TranscriptSegment(start, end, normalize(segment.text)))

    # Keep the text of cues for which the decoder could not supply word timings.
    return [
        _phrase(segment.words) if segment.words else segment
        for segment in prepare_segments(phrases, minimum_ms=0, maximum_ms=6_500)
    ]


def _phrase(words: list[TranscriptWord] | tuple[TranscriptWord, ...]) -> TranscriptSegment:
    return TranscriptSegment(
        words[0].start_ms, words[-1].end_ms,
        join_words(word.text for word in words), tuple(words),
    )


def _no_download(*_args, **_kwargs) -> str:
    raise FileNotFoundError("内置语音识别模型缺失。")


def _lesson_clips(audio: ndarray) -> list[float] | None:
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    regions = get_speech_timestamps(
        audio, VadOptions(min_silence_duration_ms=500, min_speech_duration_ms=100, speech_pad_ms=60)
    )
    short_regions = sum(region["end"] - region["start"] <= 4 * SAMPLE_RATE for region in regions)
    if len(regions) < 2 or 3 * short_regions < 2 * len(regions):
        return None

    # The pauses guide window boundaries. Every audio sample stays in the decoder input.
    boundaries = [0.0]
    boundaries.extend(
        (left["end"] + right["start"]) / (2 * SAMPLE_RATE)
        for left, right in zip(regions, regions[1:])
    )
    boundaries.append(len(audio) / SAMPLE_RATE)
    return [point for pair in zip(boundaries, boundaries[1:]) for point in pair]


def recognize_media(
    path: Path,
    model_dir: Path,
    progress: Callable[[int], None],
    phase: Callable[[str], None],
    cancelled: Callable[[], bool],
    *,
    audio_track: tuple[int, int] | None = None,
) -> list[TranscriptSegment]:
    if not all((model_dir / item).is_file() for item in ("model.bin", "config.json", "tokenizer.json")):
        raise FileNotFoundError(f"内置语音识别模型缺失：{model_dir}")
    phase("analyzing_audio")
    track, offset = audio_track if audio_track is not None else _audio_track(path)
    audio = _decode_track(path, track, cancelled)
    if cancelled():
        raise TranscriptionCancelled()
    clips = _lesson_clips(audio)
    service = TranscriptionService(path.parent, ModelManager(model_dir, _no_download), language="en")
    decoder_options = {
        "multilingual": True, "vad_filter": False, "condition_on_previous_text": False,
    }
    if clips is not None:
        decoder_options["clip_timestamps"] = clips
    raw = service.recognize(path, progress, phase, cancelled, audio=audio, decoder_options=decoder_options)
    return practice_segments(raw, offset)


def align_recognized_words(script, recognized):
    """Keep the manuscript and sentence boundaries when a different Windows voice is installed."""
    heard = [word for cue in recognized for word in cue.words]
    def spelling(word):
        return re.sub(r"[^\w]", "", word.text.casefold())

    aligned = []
    pos = 0
    for cue in script:
        while pos < len(heard) and heard[pos].end_ms <= cue.start_ms:
            pos += 1
        right = pos
        while right < len(heard) and heard[right].start_ms < cue.end_ms:
            right += 1
        candidates = heard[pos:right]
        matches = SequenceMatcher(None, [spelling(w) for w in cue.words],
                                  [spelling(w) for w in candidates], autojunk=False)
        count = len(cue.words)
        anchors = {0: cue.start_ms, count: cue.end_ms}
        for match in matches.get_matching_blocks():
            for i in range(match.size):
                anchors[match.a + i] = max(cue.start_ms, candidates[match.b + i].start_ms)
        if len(anchors) <= 2 and count and not any(m.size for m in matches.get_matching_blocks()):
            aligned.append(cue)
            continue
        points = [cue.start_ms] * (count + 1)
        boundaries = sorted(anchors.items())
        for (a, start), (b, end) in zip(boundaries, boundaries[1:]):
            for i in range(a, b):
                points[i] = round(start + (end - start) * (i - a) / (b - a))
        points[-1] = cue.end_ms
        words = tuple(replace(w, start_ms=points[i], end_ms=max(points[i] + 1, points[i+1]))
                      for i, w in enumerate(cue.words))
        aligned.append(replace(cue, words=words))
    return aligned


class RecognitionJob(QThread):
    step = Signal(str)
    progress = Signal(int)
    completed = Signal(object, bool)
    script_ready = Signal(object)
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
            chunk = read_script_chunk(self.path)
            script, legacy = chunk if chunk else (None, False)
            audio_track = _audio_track(self.path) if script is None else (0, 0)
            track, _ = audio_track
            cache_key = f"{fingerprint}:track:{track}" if track else fingerprint
            timing_key = f"{cache_key}:tts-word-clock-2" if legacy else cache_key
            segments = self.library.cached(timing_key) if legacy or script is None else script
            hit = segments is not None
            if legacy and not hit:
                self.step.emit("aligning_script")
                segments = reproduce_legacy_timings(self.path, script)
            if segments is None and not cancelled():
                heard = recognize_media(
                    self.path, self.model_dir, self.progress.emit, self.step.emit, cancelled,
                    audio_track=audio_track,
                )
                segments = align_recognized_words(script, heard) if legacy else heard
            if cancelled():
                return
            current = self.path.stat()
            if (stamp.st_size, stamp.st_mtime_ns) != (current.st_size, current.st_mtime_ns):
                raise ValueError("文件在读取期间被修改。请重新导入。")
            if not hit:
                self.library.save_transcript(timing_key, segments)
            LOGGER.info("%s (%d segments): %s",
                        "Loaded cached transcript" if hit else "Saved new transcript",
                        len(segments), self.path)
            if script is not None:
                self.script_ready.emit(segments)
            else:
                self.completed.emit(segments, hit)
            if segments:
                self._translate(cache_key, segments)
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
