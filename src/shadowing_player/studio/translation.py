from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

from shadowing_player.transcription.postprocessor import TranscriptSegment
from shadowing_player.transcription.service import TranscriptionCancelled


TRANSLATION_MODEL = "argos-en-zh"


def translate_segments(
    segments: list[TranscriptSegment],
    directory: Path,
    progress: Callable[[int], None],
    cancelled: Callable[[], bool],
) -> list[str]:
    import ctranslate2
    import sentencepiece

    if not (directory / "model" / "model.bin").is_file():
        raise FileNotFoundError("内置中译模型缺失。")
    tokenizer = sentencepiece.SentencePieceProcessor(
        model_proto=(directory / "sentencepiece.model").read_bytes()
    )
    translator = ctranslate2.Translator(str(directory / "model"), device="cpu", compute_type="int8")
    translations = []
    for start in range(0, len(segments), 12):
        if cancelled():
            raise TranscriptionCancelled()
        texts = [segment.text for segment in segments[start:start + 12]]
        tokens = tokenizer.encode(texts, out_type=str)
        results = translator.translate_batch(tokens, beam_size=4, max_decoding_length=192)
        for result in results:
            text = tokenizer.decode(result.hypotheses[0]).replace("▁", " ").strip()
            text = re.sub(r"(?<=[\u3400-\u9fff]) +(?=[\u3400-\u9fff，。！？、；：])", "", text)
            translations.append(text)
        progress(round(100 * len(translations) / len(segments)))
    return translations
