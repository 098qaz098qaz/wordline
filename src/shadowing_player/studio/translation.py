from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

from shadowing_player.studio.text import HAN
from shadowing_player.transcription.postprocessor import TranscriptSegment
from shadowing_player.transcription.service import TranscriptionCancelled


TRANSLATION_MODEL = "argos-en-zh"
_ASS_OVERRIDE = re.compile(r"\{\\[^{}]*\}")
_FORMAT_TAG = re.compile(r"</?(?:i|b|u|font|span|br|em|strong)(?:\s[^<>]*)?/?>", re.I)
_FULL_WIDTH = str.maketrans(",;:!?", "，；：！？")


def clean_translation(text: str) -> str:
    text = _ASS_OVERRIDE.sub("", text)
    text = _FORMAT_TAG.sub("", text)
    text = re.sub(r"\\[Nnh]", " ", text.replace("▁", " "))
    text = " ".join(text.split())
    text = re.sub(r"(?<=[\u3400-\u9fff])[,;:!?]",
                  lambda mark: mark.group().translate(_FULL_WIDTH), text)
    return re.sub(r"(?<=[\u3400-\u9fff，。！？、；：]) +(?=[\u3400-\u9fff，。！？、；：])", "", text)


def translate_segments(
    segments: list[TranscriptSegment],
    directory: Path,
    progress: Callable[[int], None],
    cancelled: Callable[[], bool],
) -> list[str]:
    translations = [""] * len(segments)
    pending = [index for index, segment in enumerate(segments)
               if re.search(r"[A-Za-z]", segment.text)
               and not HAN.search(segment.text)]
    if not pending:
        return translations

    import ctranslate2
    import sentencepiece

    if not (directory / "model" / "model.bin").is_file():
        raise FileNotFoundError("内置中译模型缺失。")
    tokenizer = sentencepiece.SentencePieceProcessor(
        model_proto=(directory / "sentencepiece.model").read_bytes()
    )
    translator = ctranslate2.Translator(str(directory / "model"), device="cpu", compute_type="int8")
    for start in range(0, len(pending), 12):
        if cancelled():
            raise TranscriptionCancelled()
        batch = pending[start:start + 12]
        texts = [" ".join(segments[index].text.split()) for index in batch]
        tokens = tokenizer.encode(texts, out_type=str)
        results = translator.translate_batch(tokens, beam_size=4, max_decoding_length=192)
        for index, result in zip(batch, results):
            translations[index] = clean_translation(tokenizer.decode(result.hypotheses[0]))
        progress(round(100 * (start + len(batch)) / len(pending)))
    return translations
