from __future__ import annotations

import re


HAN = re.compile(r"[\u3400-\u9fff]")
_CJK_CLOSING = "，。！？；：、）】》"
_CLOSING = _CJK_CLOSING + ",.!?;:%)]}"
_OPENING = "（【《([{"


def word_separator(previous: str, following: str) -> str:
    if not previous or not following:
        return ""
    left, right = previous[-1], following[0]
    if right in _CLOSING or left in _OPENING:
        return ""
    if HAN.fullmatch(right) and (HAN.fullmatch(left) or left in _CJK_CLOSING):
        return ""
    return " "


def join_words(words) -> str:
    parts = []
    previous = ""
    for word in words:
        parts.extend((word_separator(previous, word), word))
        previous = word
    return "".join(parts)
