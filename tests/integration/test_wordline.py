from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest

from shadowing_player.studio import recognition
from shadowing_player.studio.library import StudyLibrary
from shadowing_player.studio.translation import TRANSLATION_MODEL
from shadowing_player.studio.window import PLAYLIST, StudioWindow


ROOT = Path(__file__).resolve().parents[2]
SAMPLE = ROOT / "tests" / "fixtures" / "wordline-sample.mp4"
MODEL = ROOT / "models" / recognition.MODEL_NAME
TRANSLATION = ROOT / "models" / TRANSLATION_MODEL


@pytest.mark.skipif(
    not ((MODEL / "model.bin").is_file() and (TRANSLATION / "model" / "model.bin").is_file()),
    reason="Requires both bundled models",
)
def test_bilingual_playback_and_persistent_study_tools(qtbot, tmp_path, monkeypatch):
    source = tmp_path / "海岸练习.mp4"
    renamed = tmp_path / "重命名的同一个视频.mp4"
    shutil.copy2(SAMPLE, source)
    shutil.copy2(source, renamed)
    library = StudyLibrary(tmp_path / "study.sqlite3")
    window = StudioWindow(library, MODEL, TRANSLATION)
    qtbot.addWidget(window)
    window.show()
    assert window.media_path is None
    window.import_media([source, renamed])
    qtbot.waitUntil(lambda: window.worker is None, timeout=30_000)
    assert window.status.text() == "双语字幕已保存"
    qtbot.waitUntil(window.player.isSeekable, timeout=5000)

    row, column, word = next(
        (row, column, word)
        for row, segment in enumerate(window.timeline.segments)
        for column, word in enumerate(segment.words)
        if word.text == "for"
    )
    transcript = window.transcript
    assert any("\u4e00" <= character <= "\u9fff" for character in transcript.translation_at(row))
    window.show_chinese.click()
    assert not transcript.translation_at(row)
    window.show_chinese.click()
    assert transcript.translation_at(row)
    window.speed.setValue(1.137)
    assert window.speed_slider.value() == 1137 and window.player.playbackRate() == pytest.approx(1.137)
    window.speed_slider.setValue(873)
    assert window.speed.value() == pytest.approx(0.873)

    item = transcript.visualRect(transcript.transcript.index(row, 0))
    boxes, _ = transcript.cards.geometry(row, item.width())
    x, y, width = boxes[column]
    point = item.topLeft() + QPoint(round(x + width / 2), round(y + 10))

    for _ in range(2):
        QTest.mouseClick(transcript.viewport(), Qt.MouseButton.RightButton, pos=point)
    entries = StudyLibrary(library.path).vocabulary()
    assert [(entry.word, entry.position_ms) for entry in entries] == [("for", word.start_ms)]
    assert window.player.position() == 0

    bookmark_button = item.topLeft() + QPoint(item.width() - 22, 20)
    QTest.mouseClick(transcript.viewport(), Qt.MouseButton.LeftButton, pos=bookmark_button)
    start = window.timeline.segments[row].start_ms
    assert window.seek.markers == [start]
    slider = window.seek
    QTest.mouseClick(slider, Qt.MouseButton.RightButton,
                     pos=QPoint(slider.width() // 2, slider.height() // 2))
    assert len(window.bookmarks) == 2
    assert window.bookmark_list.count() == 2
    assert transcript.bookmark_positions == set(slider.markers)

    QTest.mouseClick(transcript.viewport(), Qt.MouseButton.LeftButton, pos=point)
    qtbot.waitUntil(lambda: window.player.isPlaying() and window.player.position() >= word.start_ms,
                    timeout=5000)
    assert window.player.position() < word.end_ms
    assert (transcript.current_row, transcript.current_word) == (row, column)
    qtbot.waitUntil(lambda: not window.video.sink.videoFrame().toImage().isNull(), timeout=5000)
    qtbot.waitUntil(lambda: transcript.current_word != column, timeout=3000)

    def unexpected_recognition(*args, **kwargs):
        raise AssertionError("Cached media triggered recognition again")

    monkeypatch.setattr(recognition, "recognize_media", unexpected_recognition)
    # Older installations can already have an English transcript without a translation.
    with library.connection() as database:
        database.execute("DELETE FROM translations")
    window.open_media(renamed)
    qtbot.waitUntil(lambda: window.worker is None, timeout=5000)
    assert window.status.text() == "双语字幕已保存"
    assert window.timeline.segments[row].words[column] == word
    assert len(window.bookmarks) == 2

    monkeypatch.setattr(recognition, "translate_segments", unexpected_recognition)
    window._show_page(PLAYLIST)
    window.playlist.setCurrentRow(1)
    window.move_up.click()
    assert library.playlist() == [renamed, source]
    window.playlist.setCurrentRow(1)
    window.play_item.click()
    qtbot.waitUntil(lambda: window.worker is None, timeout=5000)
    assert window.status.text() == "已从本地缓存加载双语字幕"
    assert window.media_path == source

    qtbot.waitUntil(window.player.isSeekable, timeout=5000)
    window.player.pause()
    QTest.mouseClick(slider, Qt.MouseButton.LeftButton,
                     pos=QPoint(round(slider.width() * 0.7), slider.height() // 2))
    qtbot.waitUntil(lambda: window.player.position() > 0, timeout=5000)
    assert not slider.isSliderDown()
    assert abs(window.player.position() - window.player.duration() * 0.7) < 300

    window._show_page(PLAYLIST)
    window.playlist.setCurrentRow(0)
    window.play_item.click()
    qtbot.waitUntil(lambda: window.player.isPlaying() and window.player.duration() > 0, timeout=5000)
    window.player.setPosition(window.player.duration() - 100)
    qtbot.waitUntil(lambda: window.media_path == source, timeout=5000)
    qtbot.waitUntil(lambda: window.worker is None, timeout=5000)
