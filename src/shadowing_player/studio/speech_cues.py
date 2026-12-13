from __future__ import annotations

import re
import struct
from pathlib import Path

from shadowing_player.studio.library import decode_segments, encode_segments
from shadowing_player.studio.text import HAN
from shadowing_player.transcription.postprocessor import TranscriptSegment, TranscriptWord


_BREAK = re.compile(r"(?<=[。！？])|(?<=[.!?])(?=\s)|(?=\n[ \t]*\n)")
_LEXEME = re.compile(r"[\u3400-\u9fff]+|[^\W\d_]+(?:['’][^\W\d_]+)*|\d+(?:[.,]\d+)*")
_CHUNK = b"wls2"
_LEGACY_CHUNK = b"wlst"
_MAX_SCRIPT = 16 * 1024 * 1024


def script_cues(text: str) -> list[str]:
    """Keep the original separators, including the whitespace across cues."""
    cues: list[str] = []
    prefix = ""
    for piece in _BREAK.split(text):
        if not piece.strip():
            prefix += piece
            continue
        cues.append(prefix + piece)
        prefix = ""
    if cues:
        cues[-1] += prefix
    return cues


def lexemes(text: str):
    return list(_LEXEME.finditer(text))


def voice_runs(text: str) -> list[dict[str, str]]:
    runs = []
    start = 0
    language = None
    for match in _LEXEME.finditer(text):
        if match.group()[0].isdigit():
            continue
        detected = "zh" if HAN.match(match.group()) else "en"
        if language and detected != language:
            runs.append({"language": language, "text": text[start:match.start()]})
            start = match.start()
        language = detected
    if text[start:].strip():
        runs.append({"language": language or "en", "text": text[start:]})
    return runs


def timed_words(text: str, events: list[list[int]], start: int, end: int) -> list[TranscriptWord]:
    # System.Speech reports a UTF-16 character offset and a position in the current stream.
    offsets: dict[int, int] = {}
    units = 0
    for index, character in enumerate(text):
        offsets[units] = index
        units += 2 if ord(character) > 0xffff else 1
    matches = lexemes(text)
    points: dict[int, int] = {}
    word = 0
    for character, elapsed in events:
        offset = offsets.get(character)
        if offset is None or not 0 <= elapsed < end - start:
            continue
        while word < len(matches) and offset >= matches[word].end():
            word += 1
        if word < len(matches) and matches[word].start() <= offset:
            points.setdefault(word, start + elapsed)
    # Some voices report multi-word progress events. Interpolate only the unreported starts.
    anchors = sorted({0: start, **points, len(matches): end}.items())
    timing = [start] * (len(matches) + 1)
    for (left, first), (right, last) in zip(anchors, anchors[1:]):
        timing[left:right] = [round(first + (last - first) * part / (right - left))
                              for part in range(right - left)]
    timing[-1] = end
    return [TranscriptWord(timing[i], max(timing[i] + 1, timing[i + 1]), match.group())
            for i, match in enumerate(matches)]


def write_speech_cues(path: Path, cues: list[TranscriptSegment]) -> None:
    data = encode_segments(cues).encode("utf-8")
    write_wave_chunk(path, _CHUNK, data)


def write_wave_chunk(path: Path, chunk: bytes, data: bytes) -> None:
    if len(data) > _MAX_SCRIPT:
        raise ValueError("写入 WAV 的数据太长，请分成多份朗读音频。")
    with path.open("r+b") as wav:
        wav.seek(0, 2)
        wav.write(chunk + struct.pack("<I", len(data)))
        wav.write(data)
        if len(data) % 2:
            wav.write(b"\0")
        length = wav.tell()
        wav.seek(4)
        wav.write(struct.pack("<I", length - 8))


def read_speech_cues(path: Path) -> list[TranscriptSegment] | None:
    result = read_script_chunk(path)
    return result[0] if result else None


def read_script_chunk(path: Path) -> tuple[list[TranscriptSegment], bool] | None:
    result = read_wave_chunk(path, (_CHUNK, _LEGACY_CHUNK))
    if result is None:
        return None
    name, data = result
    try:
        cues = decode_segments(data.decode("utf-8"))
        return (cues, name == _LEGACY_CHUNK) if cues else None
    except (ValueError, TypeError, KeyError):
        return None


def read_wave_chunk(path: Path, chunks: tuple[bytes, ...]) -> tuple[bytes, bytes] | None:
    if path.suffix.lower() != ".wav":
        return None
    with path.open("rb") as wav:
        header = wav.read(12)
        if header[:4] != b"RIFF" or header[8:] != b"WAVE":
            return None
        remaining = min(struct.unpack_from("<I", header, 4)[0] + 8, path.stat().st_size) - 12
        while remaining >= 8:
            chunk = wav.read(8)
            if len(chunk) != 8:
                break
            name, size = struct.unpack("<4sI", chunk)
            padded = size + size % 2
            if padded > remaining - 8:
                break
            if name in chunks and 0 < size <= _MAX_SCRIPT:
                return name, wav.read(size)
            wav.seek(padded, 1)
            remaining -= 8 + padded
    return None
