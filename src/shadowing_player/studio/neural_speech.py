"""Offline English TTS and word timing from Kokoro's predicted phoneme durations."""

from __future__ import annotations

import json
import shutil
import tempfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

from shadowing_player.runtime.bundle_paths import bundle_internal_dir, executable_dir
from shadowing_player.studio.speech_cues import lexemes
from shadowing_player.transcription.postprocessor import TranscriptWord

SAMPLE_RATE = 24_000
VOICE_NAMES = (("af_heart", "Kokoro 美式女声 · Heart"), ("am_michael", "Kokoro 美式男声 · Michael"))


def model_folder() -> Path:
    external = executable_dir() / "models/kokoro-tts"
    return external if external.is_dir() else bundle_internal_dir() / "models/kokoro-tts"


def available() -> bool:
    root = model_folder()
    return all((root / name).is_file()
               for name in ("model.onnx", "vocab.json", "af_heart.bin", "am_michael.bin"))


@dataclass(frozen=True)
class SpeechOptions:
    voice: str = "windows"
    speed: float = 1.0
    word_gap_ms: int = 0
    separate_words: bool = False


class EnglishVoice:
    def __init__(self, root: Path) -> None:
        from onnxruntime import InferenceSession, SessionOptions
        from espeakng_loader import get_data_path, get_library_path
        from phonemizer.backend import EspeakBackend
        from phonemizer.backend.espeak.wrapper import EspeakWrapper

        options = SessionOptions()
        options.intra_op_num_threads = 4
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.session = InferenceSession(str(root / "model.onnx"), sess_options=options,
                                        providers=["CPUExecutionProvider"])
        self.vocab = json.loads((root / "vocab.json").read_text(encoding="utf-8"))["vocab"]
        self.voices = {
            voice: np.fromfile(root / f"{voice}.bin", dtype="<f4").reshape(-1, 1, 256)
            for voice, _ in VOICE_NAMES
        }
        # eSpeak on Windows needs a short ASCII data directory. The source workspace
        # can have a Unicode name, unlike the short app extraction directory.
        data = Path(get_data_path())
        self.data_copy = None
        if not str(data).isascii() or len(str(data)) >= 120:
            self.data_copy = tempfile.TemporaryDirectory(prefix="wl-espeak-")
            if not self.data_copy.name.isascii():
                self.data_copy.cleanup()
                raise RuntimeError("语音组件需要可用的英文路径临时目录。")
            data = Path(self.data_copy.name) / "espeak-ng-data"
            shutil.copytree(get_data_path(), data)
        EspeakWrapper.set_library(get_library_path())
        EspeakWrapper.set_data_path(str(data.parent))
        self.backend = EspeakBackend("en-us", preserve_punctuation=True, with_stress=True)

    def _known(self, value: str) -> str:
        return "".join(character for character in value if character in self.vocab).strip()

    def _groups(self, text: str, words) -> list[str]:
        from phonemizer.separator import Separator

        spoken = self.backend.phonemize([text], separator=Separator(word="|"), strip=True)[0]
        groups = [self._known(part) for part in spoken.split("|")]
        groups = [part for part in groups if part]
        if len(groups) == len(words):
            return groups
        # Numbers can expand to several spoken words and hyphenated compounds can
        # merge. Use source token boundaries in those cases, retaining punctuation.
        chunks = [text[word.start():words[i + 1].start() if i + 1 < len(words) else len(text)]
                  for i, word in enumerate(words)]
        return [self._known(part) for part in self.backend.phonemize(chunks, strip=True)]

    def render(self, text: str, options: SpeechOptions) -> tuple[bytes, list[TranscriptWord]]:
        words = lexemes(text)
        if not words:
            return b"", []
        if options.separate_words:
            return self._render_separate(words, options)
        groups = self._groups(text, words)
        audio_parts = []
        timed = []
        count = 0
        for first, last in _batches(groups):
            signal, edges = self._infer(groups[first:last], options.voice, options.speed)
            for word, (start, end) in zip(words[first:last], edges):
                timed.append((word.group(), count + start, count + end))
            audio_parts.append(signal)
            count += len(signal)
        return add_word_spacing(np.concatenate(audio_parts), timed, options.word_gap_ms)

    def _render_separate(self, words, options: SpeechOptions) -> tuple[bytes, list[TranscriptWord]]:
        # Phonemize isolated words too. Reusing sentence phonemes would retain
        # reduced forms of words such as "to", "and" and "of".
        originals = [word.group() for word in words]
        phonemes = self.backend.phonemize(originals, strip=True)
        clips = [self._isolated_clip(self._known(group), options.voice, options.speed)
                 for group in phonemes]
        return join_word_clips(originals, clips, options.word_gap_ms)

    @lru_cache(maxsize=256)
    def _isolated_clip(self, phonemes: str, voice: str, speed: float) -> bytes:
        if len(phonemes) > 510:
            raise ValueError("有一个单词太长，无法清读。")
        signal, [(start, end)] = self._infer([phonemes], voice, speed)
        # Keep the predicted consonants and any audible tails outside those
        # boundaries, while removing the model's long start/end padding.
        samples_per_window = SAMPLE_RATE // 100
        power = np.maximum.reduceat(np.abs(signal), np.arange(0, len(signal), samples_per_window))
        audible = np.flatnonzero(power >= max(.001, float(power.max()) * .009))
        if audible.size:
            start = min(start, int(audible[0]) * samples_per_window)
            end = max(end, (int(audible[-1]) + 1) * samples_per_window)
        margin = SAMPLE_RATE // 100
        clip = signal[max(0, start - margin):min(len(signal), end + margin)].copy()
        fade_length = min(len(clip) // 2, SAMPLE_RATE // 500)
        if fade_length:
            fade = np.linspace(0, 1, fade_length)
            clip[:fade_length] *= fade
            clip[-fade_length:] *= fade[::-1]
        return (np.clip(clip, -1, 1) * 32767).astype("<i2").tobytes()

    def _infer(self, groups: list[str], voice: str, speed: float):
        phonemes = " ".join(groups)
        if not phonemes.strip():
            raise ValueError("这段文字没有可识别的英文发音。")
        tokens = [self.vocab[character] for character in phonemes]
        style = self.voices[voice][min(len(tokens), len(self.voices[voice])) - 1]
        wave, durations = self.session.run(["waveform", "durations"], {
            "input_ids": np.array([[0, *tokens, 0]], dtype=np.int64),
            "style": style,
            "speed": np.array([speed], dtype=np.float32),
        })
        signal = wave.ravel()
        durations = durations.ravel()
        if durations.size != len(tokens) + 2 or not durations.sum() or not signal.size:
            raise RuntimeError("音色模型没有生成可用的逐词时间。")
        edges = np.rint(np.r_[0, np.cumsum(durations)] * len(signal) / durations.sum()).astype(int)
        offset = 1
        spans = []
        for group in groups:
            leading = len(group) - len(group.lstrip(" .,!?;:\"'()"))
            trailing = len(group.rstrip(" .,!?;:\"'()"))
            start, end = edges[offset + leading], edges[offset + max(leading, trailing)]
            spans.append((int(start), int(end)))
            offset += len(group) + 1
        return signal, spans


def _batches(groups):
    start = length = 0
    for index, group in enumerate(groups):
        if len(group) > 510:
            raise ValueError("有一个单词太长，无法朗读。")
        if length + len(group) > 510:
            yield start, index
            start, length = index, 0
        length += len(group) + 1
    yield start, len(groups)


def join_word_clips(words: list[str], clips: list[bytes], gap_ms: int) -> tuple[bytes, list[TranscriptWord]]:
    gap_samples = round(gap_ms * SAMPLE_RATE / 1000)
    position = 0
    timings = []
    for word, clip in zip(words, clips, strict=True):
        end = position + len(clip) // 2
        timings.append(TranscriptWord(round(position * 1000 / SAMPLE_RATE),
                                      round(end * 1000 / SAMPLE_RATE), word))
        position = end + gap_samples
    return bytes(gap_samples * 2).join(clips), timings


def add_word_spacing(signal, boundaries, gap_ms: int):
    """Insert optional silence between rendered words and shift every later cue."""
    gap = round(gap_ms * SAMPLE_RATE / 1000)
    silence = bytes(gap * 2)
    samples = (np.clip(signal, -1, 1) * 32767).astype("<i2")
    cuts = []
    if gap:
        for (_, _, end), (_, start, _) in zip(boundaries, boundaries[1:]):
            cut = (end + start) // 2
            ramp = min(round(SAMPLE_RATE * .002), cut, len(samples) - cut)
            if ramp:
                fade = np.linspace(0, 1, ramp)
                samples[cut-ramp:cut] = samples[cut-ramp:cut] * fade[::-1]
                samples[cut:cut+ramp] = samples[cut:cut+ramp] * fade
            cuts.append(2 * cut)
    pcm = samples.tobytes()
    parts = []
    cursor = 0
    for cut in cuts:
        parts.extend((pcm[cursor:cut], silence))
        cursor = cut
    parts.append(pcm[cursor:])
    timed = []
    for index, (text, start, end) in enumerate(boundaries):
        shift = index * gap
        start_ms = round((start + shift) * 1000 / SAMPLE_RATE)
        end_ms = max(start_ms + 1, round((end + shift) * 1000 / SAMPLE_RATE))
        timed.append(TranscriptWord(start_ms, end_ms, text))
    return b"".join(parts), timed


@lru_cache(maxsize=1)
def english_voice(root: Path) -> EnglishVoice:
    return EnglishVoice(root)
