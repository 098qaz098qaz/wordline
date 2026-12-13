from __future__ import annotations

import re
from dataclasses import dataclass, replace
from functools import lru_cache

from pypinyin import Style, pinyin

from shadowing_player.studio.text import HAN
from shadowing_player.transcription.postprocessor import TranscriptSegment


_GLOSS_SEPARATOR = re.compile(r"[,，。！？、;；/]")
_SHORT_GLOSS = re.compile(r"[\u3400-\u9fff]{2,8}")


@dataclass(frozen=True)
class ReadingBlock:
    primary: int
    spoken: tuple[int, ...] = ()


def reading_blocks(segments: list[TranscriptSegment]) -> list[ReadingBlock]:
    """Use the source audio's language order when presenting a bilingual drill."""
    pairs: dict[int, tuple[int, ...]] = {}
    source_english = [
        bool(re.search(r"[A-Za-z]", cue.text)) and not HAN.search(cue.text)
        for cue in segments
    ]
    for row, english in enumerate(source_english[:-1]):
        if not english or len(segments[row].text.split()) > 22:
            continue
        spoken = []
        for following in range(row + 1, min(len(segments), row + 4)):
            cue = segments[following]
            if (not HAN.search(cue.text) or re.search(r"[A-Za-z]", cue.text)
                    or cue.start_ms - segments[following - 1].end_ms > (3200 if not spoken else 2000)
                    or cue.end_ms - segments[row].end_ms > 9000):
                break
            spoken.append(following)
        if spoken:
            pairs[row] = tuple(spoken)
    # A single language switch in conversation is insufficient evidence of a drill.
    if len(pairs) < 3:
        pairs.clear()
    paired = {row for rows in pairs.values() for row in rows}
    return [ReadingBlock(row, pairs.get(row, ())) for row in range(len(segments)) if row not in paired]


@lru_cache(maxsize=512)
def _pronunciations(character: str) -> frozenset[str]:
    return frozenset(pinyin(character, style=Style.NORMAL, heteronym=True)[0])


def correct_spoken_glosses(
    segments: list[TranscriptSegment], translations: list[str],
) -> list[TranscriptSegment]:
    """Correct a short gloss if its translation and spoken syllables agree."""
    result = segments.copy()
    for block in reading_blocks(segments):
        if not block.spoken or len(segments[block.primary].text.split()) > 6:
            continue
        row = block.spoken[0]
        cue = segments[row]
        candidates = {part.strip() for part in _GLOSS_SEPARATOR.split(translations[block.primary])
                      if _SHORT_GLOSS.fullmatch(part.strip())}
        if not candidates:
            continue
        text = re.sub(r"(?<![\u3400-\u9fff])[\u3400-\u9fff]{2,8}(?![\u3400-\u9fff])",
                      lambda part: _match_gloss(part.group(), candidates), cue.text)
        if text == cue.text:
            continue
        words = tuple(replace(cue.words[column], text=text[start:end])
                      for column, start, end in word_spans(cue))
        if len(words) == len(cue.words):
            result[row] = replace(cue, text=text, words=words)
    return result


def _match_gloss(original: str, candidates: set[str]) -> str:
    if original in candidates:
        return original
    matching = [
        candidate for candidate in candidates
        if len(candidate) == len(original) and all(
            left == right or _pronunciations(left) & _pronunciations(right)
            for left, right in zip(original, candidate)
        )
    ]
    return matching[0] if len(matching) == 1 else original


def word_spans(segment: TranscriptSegment) -> tuple[tuple[int, int, int], ...]:
    """Locate the supplied timed words inside the original punctuation and whitespace."""
    spans = []
    position = 0
    for column, word in enumerate(segment.words):
        start = segment.text.find(word.text, position)
        if start >= 0 and word.text:
            position = start + len(word.text)
            spans.append((column, start, position))
    return tuple(spans)


def utf16_positions(text: str) -> list[int]:
    offsets = [0]
    for character in text:
        offsets.append(offsets[-1] + (2 if ord(character) > 0xffff else 1))
    return offsets
