from PySide6.QtCore import QUrl

from shadowing_player.studio.library import StudyLibrary
from shadowing_player.studio.practice import PracticeView, compare
from shadowing_player.transcription.postprocessor import TranscriptSegment, TranscriptWord


def test_dictation_word_alignment_keeps_mixed_languages_and_ignores_punctuation():
    assert compare("We’ll go, 现在！", "WE'LL GO现在").correct
    assert compare("ＣＡＭＰＵＳ", "campus").correct
    assert compare("Read the book", "read book").missing == 1
    assert compare("Read aloud", "read it aloud").extra == 1
    error = compare("Read the book", "Read the boook!")
    assert (error.wrong, error.expected, error.supplied) == (1, [(9, 13)], [(9, 14)])


def test_practice_retry_review_persistence_and_masked_word_listening(qtbot, tmp_path):
    db = StudyLibrary(tmp_path / "library.sqlite3")
    view = PracticeView(db)
    qtbot.addWidget(view)
    segments = [
        TranscriptSegment(0, 1000, "Read aloud.", (
            TranscriptWord(0, 400, "Read"), TranscriptWord(500, 1000, "aloud"),
        )),
        TranscriptSegment(1200, 2000, "Try again!"),
    ]
    view.resize(530, 330)
    view.load(segments, "one")
    view.set_translations(["大声读。", "再试一次！"])
    view.show()
    assert view.width() <= 530 and view.height() <= 330
    assert "aloud" not in view.prompt.toPlainText()
    with qtbot.waitSignal(view.audition_word, check_params_cb=lambda r, c: (r, c) == (0, 1)):
        view.prompt.anchorClicked.emit(QUrl("word:1"))
    view.hint.click()
    view.gloss.click()
    assert "大声读" in view.prompt.toPlainText()
    view.entry.setPlainText("Read aluud")
    view.check.click()
    assert "aloud" in view.prompt.toPlainText()
    assert "错写 1" in view.prompt.toPlainText()
    assert view.entry.extraSelections()[0].cursor.selectedText() == "aluud"
    assert "aluud" not in db.preference("dictation:one", "")
    with qtbot.waitSignal(view.play_segment, check_params_cb=lambda row: row == 1):
        view.next.click()
    view.entry.setPlainText("try")
    view.previous.click()
    view.next.click()
    assert view.entry.toPlainText() == "try"
    view.load(segments, "two")
    assert not view.review.isEnabled()
    view.load(segments, "one", 1)
    view.review.click()
    assert view.rows == [0]
    view.entry.setPlainText("read aloud")
    view.check.click()
    assert view.mark.correct
    assert "完全正确" in view.prompt.toPlainText()
    view.retry.click()
    assert view.mark is None and not view.entry.isReadOnly()
    view.load(segments, "one")
    assert not view.review.isEnabled()
    assert "1/2" in view.mastery.text()
    view.load([], "")
    assert not view.check.isEnabled()


def test_dictation_groups_spoken_glosses_and_handles_empty_attempt(qtbot, tmp_path):
    view = PracticeView(StudyLibrary(tmp_path / "library.sqlite3"))
    qtbot.addWidget(view)
    lines = ["Campus.", "校园", "Library.", "图书馆", "Tuition.", "学费"]
    view.load([TranscriptSegment(i * 1200, i * 1200 + 900, text)
               for i, text in enumerate(lines)], "drill", 3)
    assert view.rows == [0, 2, 4] and view.row == 2
    view.gloss.click()
    assert "图书馆" in view.prompt.toPlainText()
    view.check.click()
    assert view.mark.missing == 1
    assert view.review.isEnabled()
    view.review.click()
    assert view.rows == [2]
