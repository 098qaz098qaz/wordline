from __future__ import annotations

import shutil
import sqlite3
import wave
from fractions import Fraction
from pathlib import Path

import av
import numpy as np
import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent, QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from shadowing_player.studio import recognition
from shadowing_player.studio.library import StudyLibrary, media_fingerprint
from shadowing_player.studio.translation import TRANSLATION_MODEL
from shadowing_player.studio.window import FOCUS, FULL_TEXT, PLAYLIST, SUBTITLES, StudioWindow


ROOT = Path(__file__).resolve().parents[2]
SAMPLE = ROOT / "tests" / "fixtures" / "wordline-sample.mp4"
MODEL = ROOT / "models" / recognition.MODEL_NAME
TRANSLATION = ROOT / "models" / TRANSLATION_MODEL


def test_playback_and_recognition_use_the_default_audio_track(qtbot, tmp_path):
    path = tmp_path / "two-tracks.m4a"
    rate = 48_000
    with av.open(str(path), "w") as media:
        silent = media.add_stream("aac", rate=rate, layout="mono")
        audible = media.add_stream("aac", rate=rate, layout="mono")
        audible.disposition = av.stream.Disposition.default.value
        for start in range(0, rate // 2, 1024):
            sine = (0.18 * np.sin(2 * np.pi * 440 * np.arange(start, start + 1024) / rate)).astype("float32")
            for stream, signal in ((silent, np.zeros_like(sine)), (audible, sine)):
                frame = av.AudioFrame.from_ndarray(signal[None, :], format="fltp", layout="mono")
                frame.sample_rate, frame.time_base, frame.pts = rate, Fraction(1, rate), start
                media.mux(stream.encode(frame))
        for stream in (silent, audible):
            media.mux(stream.encode(None))

    track, _ = recognition._audio_track(path)
    assert track == 1
    assert not np.any(recognition._decode_track(path, 0, lambda: False))
    assert np.max(np.abs(recognition._decode_track(path, track, lambda: False))) > 0.1

    library = StudyLibrary(tmp_path / "study.sqlite3")
    library.save_transcript(f"{media_fingerprint(path)}:track:{track}", [])
    window = StudioWindow(library, MODEL, TRANSLATION)
    qtbot.addWidget(window)
    window.open_media(path)
    qtbot.waitUntil(lambda: window.player.isSeekable() and window.worker is None, timeout=5000)
    assert window.player.activeAudioTrack() == track
    assert window.transcript_cached


def test_legacy_playlist_migrates_and_named_lists_keep_their_own_order(tmp_path):
    database = tmp_path / "study.sqlite3"
    source, second = tmp_path / "first.mp3", tmp_path / "second.mp3"
    source.touch()
    second.touch()
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE playlist(path TEXT PRIMARY KEY, sort_order INTEGER)")
        connection.executemany("INSERT INTO playlist VALUES (?, ?)", [(str(source), 0), (str(second), 1)])
    library = StudyLibrary(database)
    default = library.playlists()[0].id
    assert library.playlist(default) == [source, second]
    other = library.save_playlist("错题回听", "四级")
    library.add_to_playlist(other, [second, source, second])
    assert library.playlist(other) == [second, source]
    library.reorder_playlist(other, [source, second])
    library.save_playlist("复习", "英语", other)
    reopened = StudyLibrary(database)
    assert any(item.name == "复习" and item.category == "英语" for item in reopened.playlists())
    assert reopened.playlist(other) == [source, second]
    reopened.delete_playlist(other)
    assert reopened.playlist(default) == [source, second]
    assert source.is_file() and second.is_file()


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
    list_id = window.playlists.selected_id
    qtbot.waitUntil(lambda: window.worker is None, timeout=60_000)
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

    assert window.pages.currentIndex() == FOCUS
    window._show_page(SUBTITLES)
    item_index = transcript.item_for_row[row]
    item = transcript.visualRect(transcript.transcript.index(item_index, 0))
    word_rect = transcript.cards.word_rect(item_index, item.width(), row, column)
    point = item.topLeft() + word_rect.center().toPoint()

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

    window.player.pause()
    window._show_page(FULL_TEXT)
    full = window.full_transcript
    assert len(full.word_ranges) == sum(len(segment.words) for segment in window.timeline.segments)
    assert transcript.translation_at(row) in full.toPlainText()
    window.show_chinese.click()
    assert not any("\u4e00" <= character <= "\u9fff" for character in full.toPlainText())
    window.show_chinese.click()

    cursor = QTextCursor(full.document())
    cursor_start, _ = full.word_ranges[row, column]
    cursor.setPosition(cursor_start + 1)
    point = full.cursorRect(cursor).center()
    assert full.anchorAt(point) == f"word:{row}:{column}"
    QTest.mouseClick(full.viewport(), Qt.MouseButton.RightButton, pos=point)
    assert "已在生词本中" in window.toast.text()
    QTest.mouseClick(full.viewport(), Qt.MouseButton.LeftButton, pos=point)
    qtbot.waitUntil(lambda: window.player.isPlaying() and full.active == (row, column), timeout=5000)
    assert window.player.position() < word.end_ms

    end = window.bookmarks[1].position_ms
    window.play_region.click()
    qtbot.waitUntil(lambda: window.interval is not None and window.player.isPlaying(), timeout=5000)
    window.player.setPosition(end - 50)
    qtbot.waitUntil(lambda: window.interval is None and not window.player.isPlaying(), timeout=5000)
    assert abs(window.player.position() - end) < 150
    window.loop_region.click()
    qtbot.waitUntil(lambda: window.interval is not None and window.player.isPlaying(), timeout=5000)
    window.player.setPosition(end - 50)
    qtbot.waitUntil(lambda: start <= window.player.position() < start + 500, timeout=5000)
    assert window.player.isPlaying() and window.interval.repeat
    window.clear_interval.click()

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
    window.playlists.items.setCurrentRow(1)
    window.playlists.up.click()
    assert library.playlist(list_id) == [renamed, source]
    window.playlists.items.setCurrentRow(1)
    window.playlists.play.click()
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
    window.playlists.items.setCurrentRow(0)
    window.playlists.play.click()
    qtbot.waitUntil(lambda: window.player.isPlaying() and window.player.duration() > 0, timeout=5000)
    window.player.setPosition(window.player.duration() - 100)
    qtbot.waitUntil(lambda: window.media_path == source, timeout=5000)
    qtbot.waitUntil(lambda: window.worker is None, timeout=5000)

    window.playback_mode.setCurrentIndex(window.playback_mode.findData("list_loop"))
    qtbot.waitUntil(lambda: window.player.isPlaying() and window.player.duration() > 0, timeout=5000)
    window.player.setPosition(window.player.duration() - 100)
    qtbot.waitUntil(lambda: window.media_path == renamed, timeout=5000)
    qtbot.waitUntil(lambda: window.worker is None, timeout=5000)

    window.playback_mode.setCurrentIndex(window.playback_mode.findData("item_loop"))
    qtbot.waitUntil(lambda: window.player.isPlaying() and window.player.duration() > 0, timeout=5000)
    window.player.setPosition(window.player.duration() - 100)
    qtbot.waitUntil(lambda: window.player.isPlaying() and window.player.position() < 1500, timeout=5000)
    assert window.media_path == renamed

    window.playback_mode.setCurrentIndex(window.playback_mode.findData("stop"))
    window.player.setPosition(window.player.duration() - 100)
    qtbot.waitUntil(lambda: not window.player.isPlaying(), timeout=5000)
    assert window.media_path == renamed


def test_waveform_covers_unplayed_audio_and_hover_previews_the_seek_target(qtbot, tmp_path):
    rate = 16000
    t = np.arange(rate) / rate
    tone = np.sin(2 * np.pi * 330 * t)
    frames = np.concatenate((np.zeros(rate), tone * 0.01, tone * 0.65, np.zeros(rate)))
    path = tmp_path / "levels.wav"
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, rate, 0, "NONE", ""))
        out.writeframes((frames * 32767).astype("<i2").tobytes())
    library = StudyLibrary(tmp_path / "study.sqlite3")
    library.save_transcript(media_fingerprint(path), [])
    window = StudioWindow(library, MODEL, TRANSLATION)
    qtbot.addWidget(window)
    window.show()
    window.open_media(path)
    qtbot.waitUntil(lambda: bool(window.seek.levels) and window.worker is None)
    seek = window.seek
    levels = seek.levels
    assert not window.player.isPlaying() and window.player.position() == 0
    assert max(levels[10:40]) == max(levels[160:190]) == 0
    assert 0 < max(levels[60:90]) < max(levels[110:140])
    x = round(seek._mark_x(2650))
    position = QPoint(x, seek.height() // 2)
    QApplication.sendEvent(seek, QMouseEvent(
        QEvent.Type.MouseMove, QPointF(position), QPointF(seek.mapToGlobal(position)),
        Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
    ))
    assert seek.time_preview.isVisible() and seek.time_preview.text() == "00:02"
    QTest.mouseClick(seek, Qt.MouseButton.LeftButton, pos=QPoint(x, seek.height() // 2))
    qtbot.waitUntil(lambda: abs(window.player.position() - 2650) < 20)
    assert seek.levels == levels
