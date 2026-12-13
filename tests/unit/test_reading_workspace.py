"""Reading layout, precise click targets, and persistent cloze practice."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCursor

from shadowing_player.studio.flashcards import ReviewDialog, review_states
from shadowing_player.studio.focus_view import FocusView
from shadowing_player.studio.full_transcript import FullTranscriptView
from shadowing_player.studio.library import StudyLibrary, VocabularyEntry
from shadowing_player.studio.speech_cues import timed_words
from shadowing_player.studio.transcript_view import TranscriptView, query_ranges
from shadowing_player.transcription.postprocessor import TranscriptSegment


def passages():
    text = "The quickest route to campus is through the park. " * 3
    return [TranscriptSegment(i * 5000, (i + 1) * 5000, text,
                              tuple(timed_words(text, [], i * 5000, (i + 1) * 5000)))
            for i in range(16)]


def test_resizable_reading_and_long_row_tracking(qtbot):
    view = TranscriptView()
    qtbot.addWidget(view)
    view.resize(370, 245)
    view.replace(passages())
    view.show()
    view.set_reading_size(31)
    assert view.reading_size == 23
    last = len(view.transcript.segments[3].words) - 1
    view.highlight(3, last, follow=True)
    rect = view.visualRect(view.transcript.index(3, 0))
    box = view.cards.word_rect(3, rect.width(), 3, last)
    assert rect.height() > view.viewport().height()
    point = rect.topLeft() + box.center().toPoint()
    assert view.viewport().rect().contains(point)
    with qtbot.waitSignal(view.play_word, check_params_cb=lambda r, c: (r, c) == (3, last)):
        qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=point)
    view.set_reading_size(12)
    view.reveal_row(9)
    assert view.viewport().rect().intersects(view.visualRect(view.transcript.index(9, 0)))


def test_full_paragraph_time_and_row_reveal(qtbot):
    view = FullTranscriptView()
    qtbot.addWidget(view)
    view.resize(820, 380)
    view.replace(passages())
    view.set_translations(["经过公园的路最近。"] * 16)
    view.set_reading_size(14)
    view.show()
    view.highlight(0, 2, follow=True)
    view.reveal_row(9)
    assert view.active == (0, 2)
    marker = dict(view._visible_timestamps())[9]
    assert view.viewport().rect().contains(marker)
    with qtbot.waitSignal(view.play_word, check_params_cb=lambda r, c: (r, c) == (9, 0)):
        qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=marker.center())
    view.resize(360, 380)
    assert not list(view._visible_timestamps())


def test_find_keeps_utf16_offsets_and_does_not_rewrite_words(qtbot):
    assert list(query_ranges("🎧 A Room.", "room.")) == [(5, 5)]
    view = FullTranscriptView()
    qtbot.addWidget(view)
    view.replace(passages())
    before = view.word_ranges.copy()
    view.set_query("QUICKEST")
    first = view.document().firstBlock()
    assert first.layout().formats()
    assert view.word_ranges == before
    view.set_query("")
    assert not first.layout().formats()


def test_focused_context_preserves_word_links_and_shrinks(qtbot):
    cards = TranscriptView()
    focus = FocusView(cards)
    for view in (cards, focus):
        qtbot.addWidget(view)
        view.replace(passages())
    focus.resize(900, 600)
    focus.show()
    focus.highlight(4, 2, follow=True)
    focus.set_reading_size(16)
    assert focus.current_row() == 4
    assert (3, 0) not in focus.word_ranges
    assert (3, 24) in focus.word_ranges
    cursor = QTextCursor(focus.document())
    cursor.setPosition(focus.word_ranges[5, 1][0] + 1)
    focus.verticalScrollBar().setValue(focus.verticalScrollBar().maximum())
    point = focus.cursorRect(cursor).center()
    assert focus.anchorAt(point) == "word:5:1"
    focus.resize(390, 540)
    assert focus.active == (4, 2)
    assert (4, 2) in focus.word_ranges and (5, 1) not in focus.word_ranges


def test_cloze_replay_grading_and_removed_word(qtbot, tmp_path):
    media = tmp_path / "read.wav"
    media.touch()
    db = StudyLibrary(tmp_path / "local.sqlite3")
    first = VocabularyEntry("can't", "I can’t say CAN'T. <test>", str(media), "A", 489)
    second = VocabularyEntry("it", "It sits in its box.", str(media), "B", 1140)
    for entry in [first, second]:
        db.save_word(entry)
    dialog = ReviewDialog(None, db, [first, second])
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.sentence.toPlainText() == "I ______ say ______. <test>"
    with qtbot.waitSignal(dialog.play_source, check_params_cb=lambda entry: entry == first):
        dialog.play.click()
    dialog.show_answer.click()
    assert first.context in dialog.sentence.toPlainText()
    dialog.again.click()
    assert dialog.sentence.toPlainText() == "______ sits in its box."
    dialog.show_answer.click()
    dialog.known.click()
    assert dialog.repeat.isVisible()
    dialog.close()
    assert review_states(db) == {"can't": False, "it": True}
    returned = ReviewDialog(None, db, [second, first])
    qtbot.addWidget(returned)
    assert returned.deck == [first]
    returned.scope.setCurrentIndex(2)
    assert returned.deck == [second]
    db.remove_word("it")
    assert review_states(db) == {"can't": False}
