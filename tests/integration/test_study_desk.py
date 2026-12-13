"""Regression coverage for the offline desktop workspace."""

import wave

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest

from shadowing_player.studio.desk import Journal
from shadowing_player.studio.library import StudyLibrary, media_fingerprint
from shadowing_player.studio.notes import target_at
from shadowing_player.studio.rehearsal import RehearsalDialog
from shadowing_player.studio.speech_cues import write_speech_cues
from shadowing_player.studio.window import StudioWindow, SUBTITLES, VOCABULARY, bilingual_text
from shadowing_player.transcription.postprocessor import TranscriptSegment, TranscriptWord


def fixture(qtbot, tmp_path):
    db = StudyLibrary(tmp_path / "study.sqlite3")
    path = tmp_path / "listening.wav"
    with wave.open(str(path), "wb") as writer:
        writer.setparams((1, 2, 24000, 0, "NONE", ""))
        writer.writeframes(bytes(24000 * 2 * 6))
    cues = [
        TranscriptSegment(start, start + 720, word, (TranscriptWord(start, start + 720, word),))
        for start, word in ((0, "Echo"), (1000, "Listen"), (3000, "Focus"))
    ]
    write_speech_cues(path, cues)
    db.save_translation(media_fingerprint(path), ["回声", "听", "集中"])
    w = StudioWindow(db, tmp_path, tmp_path)
    qtbot.addWidget(w)
    w.resize(920, 570)
    w.show()
    w.audio.setMuted(True)
    w.import_media([path])
    qtbot.waitUntil(lambda: w.player.isSeekable() and w.worker is None and w.waveform_job is None, timeout=8000)
    return w


def test_history_uses_wall_time_not_seek_or_speed(monkeypatch, tmp_path):
    db = StudyLibrary(tmp_path / "study.sqlite3")
    session = Journal(db)
    tick = iter([2, 5, 11, 12])
    monkeypatch.setattr("shadowing_player.studio.desk.time.monotonic", lambda: next(tick))
    session.playing(True)
    session.checkpoint(None, None, 90000, 120000)
    session.playing(False)
    session.checkpoint(None, None, 3000, 120000)
    assert session.week()[-1] == 9000


def test_notes_search_resume_and_review(qtbot, tmp_path):
    w = fixture(qtbot, tmp_path)
    w._show_page(SUBTITLES)
    w._toggle_search()
    w.query.setText("集中")
    w._find(1)
    assert w.player.position() == 3000
    assert not w.player.isPlaying()
    w._toggle_search()
    w._toggle_notes()
    w.notes.insert_time()
    w.notes.body.insertPlainText("Don't miss this.")
    original = w.notes.body.toPlainText()
    assert original.startswith("[00:03]")
    assert target_at("听 [121:22]", 6) == 7282000
    w.notes.load("", None)
    w.notes.load(w.fingerprint, w.media_path)
    assert w.notes.body.toPlainText() == original
    w._home()
    assert w.desk.resume[2] == 3000
    w.desk.start.click()
    qtbot.waitUntil(w.player.isPlaying, timeout=3000)
    w.player.pause()
    w._save_word(1, 0)
    w._show_page(VOCABULARY)
    w.book.setCurrentRow(0)
    w._play_saved()
    assert len(w.library.vocabulary()) == 1
    w.player.pause()
    w._review_source(w.entries[0])
    assert w.segment_end == 1720
    w.player.pause()
    w._show_page(VOCABULARY)
    w.book.setCurrentRow(0)
    w._remove_saved()
    assert not w.library.vocabulary()
    text = bilingual_text(w.timeline.segments, w.transcript.translations, "srt")
    assert "00:00:01,000 --> 00:00:01,720\nListen\n听" in text


def test_rehearsal_takes_turns_and_ends_without_playing_next_file(qtbot, tmp_path):
    w = fixture(qtbot, tmp_path)

    def configure():
        dialog = w.findChild(RehearsalDialog)
        dialog.count.setValue(2)
        dialog.adaptive.setChecked(False)
        dialog.pause_time.setValue(0.5)
        dialog.advance.setChecked(False)
        dialog.accept()

    QTimer.singleShot(10, configure)
    w.train.click()
    qtbot.waitUntil(lambda: w.rehearsal.deadline is not None, timeout=3500)
    assert not w.player.isPlaying()
    qtbot.waitUntil(lambda: w.rehearsal.attempt == 2, timeout=3000)
    qtbot.waitUntil(lambda: w.rehearsal is None, timeout=4000)
    assert not w.player.isPlaying()
    assert w.player.position() < 1000
    w._practice()
    assert w.stack.currentIndex() == 2
    QTest.keyClicks(w.practice.entry, "Echo")
    QTest.keyClick(w.practice.entry, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    assert w.practice.mark.correct
    w._listen()
    assert w.stack.currentIndex() == 1
