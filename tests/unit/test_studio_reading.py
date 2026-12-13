from pathlib import Path
import wave

import numpy as np

from PySide6.QtCore import QUrl

from shadowing_player.studio.full_transcript import FullTranscriptView
from shadowing_player.studio.pause_edit import PauseDraft
from shadowing_player.studio.neural_speech import SAMPLE_RATE, EnglishVoice, SpeechOptions, add_word_spacing
from shadowing_player.studio.reading import correct_spoken_glosses, reading_blocks
from shadowing_player.studio.speech import _assemble_speech
from shadowing_player.studio.speech_cues import read_script_chunk, read_speech_cues, script_cues, timed_words, write_speech_cues
from shadowing_player.studio.transcript_view import TranscriptView
from shadowing_player.studio.translation import clean_translation
from shadowing_player.transcription.postprocessor import TranscriptSegment, TranscriptWord


def test_bilingual_drill_groups_corrected_native_gloss_without_losing_sync(qtbot):
    captions = ["Scholarship", "降血金", "Campus", "校圆", "Schedule", "制程"]
    cues = [TranscriptSegment(i * 3000, i * 3000 + 1100, text,
                              (TranscriptWord(i * 3000, i * 3000 + 1100, text),))
            for i, text in enumerate(captions)]
    translations = ["奖学金", "", "校园", "", "时间表", ""]
    result = correct_spoken_glosses(cues, translations)
    assert [(block.primary, block.spoken) for block in reading_blocks(result)] == [
        (0, (1,)), (2, (3,)), (4, (5,)),
    ]
    assert result[1].words[0] == TranscriptWord(3000, 4100, "奖学金")
    assert result[3].words[0] == TranscriptWord(9000, 10100, "校园")
    assert result[5] == cues[5]

    cards, full = TranscriptView(), FullTranscriptView()
    for view in (cards, full):
        qtbot.addWidget(view)
        view.replace(result)
        view.set_translations(translations)
        view.set_translation_visible(False)
    assert cards.item_for_row[1] == cards.item_for_row[0]
    assert cards.cards.word_rect(0, 540, 1, 0).isValid()
    assert "Scholarship\n奖学金" in full.toPlainText()
    assert full.toPlainText().count("奖学金") == 1
    assert len(full.word_ranges) == len(cues)


def test_source_wav_retains_paragraphs_and_word_addresses(tmp_path: Path, qtbot):
    source = "A few extra miles,\nwith a change of course.\n\nWhen the time comes, we can turn."
    cues = [TranscriptSegment(0, 2500, text, tuple(timed_words(text, [], 0, 2500)))
            for text in script_cues(source)]
    path = tmp_path / "reading.wav"
    with wave.open(str(path), "wb") as output:
        output.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        output.writeframes(b"\0" * 32000)
    assert read_speech_cues(path) is None
    write_speech_cues(path, cues)
    assert read_speech_cues(path) == cues
    with wave.open(str(path), "rb") as audio:
        assert audio.getnframes() == 16000

    full = FullTranscriptView()
    qtbot.addWidget(full)
    full.replace(cues, source_text=True)
    assert full.toPlainText() == source
    full.set_translations(["多走几英里。", "时机到了，我们可以转向。"])
    assert "多走几英里。\n\nWhen the time comes, we can turn.\n时机到了，我们可以转向。" in full.toPlainText()
    with qtbot.waitSignal(full.play_word, check_params_cb=lambda row, col: (row, col) == (1, 2)):
        full.anchorClicked.emit(QUrl("word:1:2"))
    full.set_translation_visible(False)
    assert full.toPlainText() == source


def test_generated_translation_strips_subtitle_markup():
    assert clean_translation(r"{\fn黑体\fs20\shad2}当时机来临, <i>你可以改变方向</i>。") == (
        "当时机来临，你可以改变方向。"
    )


def test_legacy_synthesis_clock_is_converted_before_end_of_sentence_filter(tmp_path):
    for i in range(2):
        with wave.open(str(tmp_path / f"{i}.wav"), "wb") as part:
            part.setparams((1, 2, 22050, 0, "NONE", ""))
            part.writeframes(bytes(44100))
        (tmp_path / f"{i}.csv").write_text("0,137\n5,1102\n")
    text = "Read this."
    cues = [(text, [{"language": "en", "text": text}])] * 2
    path = tmp_path / "generated.wav"
    segments = _assemble_speech(cues, tmp_path, path, 22050)
    assert [[w.start_ms for w in cue.words] for cue in segments] == [[99, 800], [1099, 1800]]
    write_speech_cues(path, segments)
    assert read_script_chunk(path) == (segments, False)
    path.write_bytes(path.read_bytes().replace(b"wls2", b"wlst", 1))
    assert read_script_chunk(path) == (segments, True)


def test_wrapped_transcript_rows_reflow_on_resize(qtbot):
    view = TranscriptView()
    qtbot.addWidget(view)
    caption = "Long sentences need enough vertical space to display every word clearly. " * 2
    view.replace([TranscriptSegment(i * 2000, i * 2000 + 1500, caption) for i in range(4)])
    view.set_translations(["这句译文在窗口缩窄后也会换行，需要完整显示。" * 3] * 4)
    view.resize(950, 530)
    view.show()
    first, second = (view.transcript.index(i, 0) for i in range(2))
    original = view.visualRect(second).y()
    view.resize(430, 530)

    def rows_are_separate():
        box = view.visualRect(first)
        return view.visualRect(second).y() == box.height() and box.height() > original

    qtbot.waitUntil(rows_are_separate)


def test_added_word_silence_shifts_following_words():
    signal = np.full(SAMPLE_RATE, 0.25, dtype=np.float32)
    source = [("first", 2400, 9600), ("second", 12000, 21600)]
    pcm, words = add_word_spacing(signal, source, 200)
    assert len(pcm) == (SAMPLE_RATE + 4800) * 2
    assert not any(pcm[10800 * 2:15600 * 2])
    assert words == [TranscriptWord(100, 400, "first"), TranscriptWord(700, 1100, "second")]


def test_separate_word_speech_uses_isolated_phonemes_and_fixed_gaps(monkeypatch):
    voice = EnglishVoice.__new__(EnglishVoice)
    class Backend:
        def phonemize(self, words, *, strip):
            assert strip and words == ["want", "to", "go"]
            return ["want", "too", "go"]

    voice.backend = Backend()
    voice.vocab = {letter: i for i, letter in enumerate("wantog")}
    called = []

    def isolated(group, kind, speed):
        called.append((group, kind, speed))
        return b"\x01\x00" * (SAMPLE_RATE // 10)

    monkeypatch.setattr(voice, "_isolated_clip", isolated)
    pcm, words = voice.render("want to go.", SpeechOptions("af_heart", .85, 220, True))
    assert called == [(group, "af_heart", .85) for group in ("want", "too", "go")]
    assert len(pcm) == 2 * SAMPLE_RATE * 740 // 1000
    assert [(w.start_ms, w.end_ms, w.text) for w in words] == [
        (0, 100, "want"), (320, 420, "to"), (640, 740, "go"),
    ]
    assert not any(pcm[(SAMPLE_RATE // 10) * 2:(SAMPLE_RATE * 320 // 1000) * 2])


def test_pause_edits_keep_spoken_pcm_and_rebase_timestamps(tmp_path):
    from shadowing_player.studio.neural_speech import join_word_clips

    sound = bytes([15, 1]) * (SAMPLE_RATE // 10)
    pcm, words = join_word_clips(["say", "each", "word"], [sound] * 3, 220)
    source = tmp_path / "original.wav"
    with wave.open(str(source), "wb") as audio:
        audio.setparams((1, 2, SAMPLE_RATE, 0, "NONE", ""))
        audio.writeframes(pcm)
    write_speech_cues(source, [TranscriptSegment(0, words[-1].end_ms, "say each word", tuple(words))])
    original = source.read_bytes()
    draft = PauseDraft(source)
    draft.set_pause(draft.pause_after((0, 0)), 0)
    draft.set_pause(draft.pause_after((0, 1)), 400)
    changed_file = tmp_path / "adjusted.wav"
    draft.export(changed_file)
    assert source.read_bytes() == original
    changed = PauseDraft(changed_file)
    assert changed.milliseconds(changed.pause_after((0, 0))) == 0
    assert changed.milliseconds(changed.pause_after((0, 1))) == 400
    assert [w.start_ms for w in changed.cues[0].words] == [0, 100, 600]
    with wave.open(str(changed_file), "rb") as audio:
        assert audio.readframes(audio.getnframes()) == sound + sound + bytes(SAMPLE_RATE * 8 // 10) + sound

    changed.set_pause(changed.pause_after((0, 0)), 80)
    final_file = tmp_path / "expanded.wav"
    changed.export(final_file)
    reopened = PauseDraft(final_file)
    assert reopened.milliseconds(reopened.pause_after((0, 0))) == 80


def test_whole_recording_preview_and_export_preserve_manual_pauses(tmp_path):
    from shadowing_player.studio.bulk_pause_dialog import translate_playhead
    from shadowing_player.studio.library import Timeline
    from shadowing_player.studio.neural_speech import join_word_clips

    count = 500
    sound = bytes([15, 1]) * (SAMPLE_RATE // 10)
    pcm, words = join_word_clips(["hello"] * count, [sound] * count, 220)
    source = tmp_path / "many.wav"
    with wave.open(str(source), "wb") as audio:
        audio.setparams((1, 2, SAMPLE_RATE, 0, "NONE", ""))
        audio.writeframes(pcm)
    cues = [TranscriptSegment(words[i].start_ms, words[i+9].end_ms, "hello " * 10, tuple(words[i:i+10]))
            for i in range(0, count, 10)]
    write_speech_cues(source, cues)
    original = source.read_bytes()
    draft = PauseDraft(source)
    draft.set_pause(draft.pause_after((0, 1)), 70)
    gaps = draft.editable_pauses()
    assert len(gaps) == 499
    edits = draft.bulk_edits(gaps, 100, False)
    assert len(edits) == 450
    assert len(draft.bulk_edits(gaps, 100, True)) == 499
    preview = tmp_path / "preview.wav"
    changed = draft.render_preview(preview, edits)
    assert len(draft.edits) == 1
    assert changed[0].words[2].start_ms == 370
    assert changed[1].start_ms - changed[0].end_ms == 220
    position = translate_playhead(words[-1].start_ms + 40, Timeline(cues), Timeline(changed))
    assert position == changed[-1].words[-1].start_ms + 40
    draft.edits = edits
    exported = tmp_path / "final.wav"
    draft.export(exported)
    assert source.read_bytes() == original
    assert read_speech_cues(exported) == changed
    with wave.open(str(preview), "rb") as before, wave.open(str(exported), "rb") as after:
        assert before.readframes(before.getnframes()) == after.readframes(after.getnframes())


def test_recorded_mouse_binding_and_keyboard_conflict(qtbot, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QWidget
    from shadowing_player.studio.library import StudyLibrary
    from shadowing_player.studio.shortcut_settings import RecordDialog, ShortcutDialog, shortcut

    host = QWidget()
    qtbot.addWidget(host)
    library = StudyLibrary(tmp_path / "shortcuts.sqlite3")
    settings = ShortcutDialog(host, library)
    record = RecordDialog(settings, "播放或暂停")
    gesture = Qt.MouseButton.XButton2, Qt.KeyboardModifier.ControlModifier
    qtbot.mouseClick(record.capture, *gesture)
    assert record.result_value
    settings.values["play"] = record.result_value
    settings.values["word"] = "Ctrl+T"
    settings._save()
    assert "冲突" in settings.note.text()
    settings.values["word"] = "Ctrl+Shift+J"
    settings._save()
    calls = []
    binding = shortcut(host, library, "play", lambda: calls.append(True))
    qtbot.mouseClick(host, *gesture)
    assert calls == [True]
    binding.setEnabled(False)
    qtbot.mouseClick(host, *gesture)
    assert calls == [True]
