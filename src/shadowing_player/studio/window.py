from __future__ import annotations

import sqlite3
from pathlib import Path

from PySide6.QtCore import QPointF, QRect, QSignalBlocker, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPolygonF, QShortcut
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
from PySide6.QtWidgets import (
    QAbstractSpinBox, QCheckBox, QDoubleSpinBox, QFileDialog, QFrame, QHBoxLayout,
    QLabel, QListWidget, QListWidgetItem, QMainWindow, QProgressBar, QPushButton,
    QSizePolicy, QSlider, QStackedWidget, QTabBar, QVBoxLayout, QWidget,
)

from shadowing_player.studio.library import (
    Bookmark, StudyLibrary, Timeline, VocabularyEntry, vocabulary_word,
)
from shadowing_player.studio.recognition import RecognitionJob
from shadowing_player.studio.theme import STYLE, icon
from shadowing_player.studio.transcript_view import TranscriptView, clock


MEDIA_FILTER = "视频文件 (*.mp4 *.m4v *.mov *.webm *.mkv *.avi *.wmv *.mpg *.mpeg *.ts);;所有文件 (*)"
SUBTITLES, BOOKMARKS, VOCABULARY, PLAYLIST = range(4)
LOADED = {
    QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferingMedia,
    QMediaPlayer.MediaStatus.BufferedMedia, QMediaPlayer.MediaStatus.EndOfMedia,
}


def label(text: str, style: str) -> QLabel:
    widget = QLabel(text)
    widget.setObjectName(style)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    return widget


def panel() -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName("panel")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(18, 17, 18, 16)
    layout.setSpacing(13)
    return frame, layout


def action(text: str, name: str, primary: bool = False) -> QPushButton:
    button = QPushButton(text)
    button.setIcon(icon(name, "#ffffff" if primary else "#315941"))
    button.setAccessibleName(text)
    if primary:
        button.setObjectName("primary")
    return button


class VideoSurface(QWidget):
    clicked = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.sink = QVideoSink(self)
        self.sink.videoFrameChanged.connect(self.update)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("点击视频播放或暂停")

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#0c121a"))
        image = self.sink.videoFrame().toImage()
        if image.isNull():
            center = self.rect().center()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#e4f1e4"))
            painter.drawEllipse(center, 26, 26)
            icon("play", "#275e44", 24).paint(painter, center.x() - 12, center.y() - 12, 24, 24)
            return
        size = image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        destination = QRect(
            (self.width() - size.width()) // 2, (self.height() - size.height()) // 2,
            size.width(), size.height(),
        )
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(destination, image)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
        else:
            super().mouseReleaseEvent(event)


class SeekSlider(QSlider):
    bookmark_requested = Signal(int)

    def __init__(self, orientation: Qt.Orientation) -> None:
        super().__init__(orientation)
        self.markers: list[int] = []

    def _position_at(self, event) -> int:
        fraction = (event.position().x() - 6) / max(1, self.width() - 12)
        return round(self.maximum() * min(1.0, max(0.0, fraction)))

    def _mark_x(self, position: int) -> float:
        return 6 + position * max(1, self.width() - 12) / max(1, self.maximum())

    def _target_at(self, event) -> int:
        point = event.position().x()
        nearest = min(self.markers, key=lambda ms: abs(self._mark_x(ms) - point), default=None)
        if nearest is not None and abs(self._mark_x(nearest) - point) <= 5:
            return nearest
        return self._position_at(event)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if not self.maximum() or not self.markers:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#8a5c22"))
        for ms in self.markers:
            x = self._mark_x(ms)
            painter.drawPolygon(QPolygonF([QPointF(x - 4, 2), QPointF(x + 4, 2), QPointF(x, 9)]))

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.setSliderDown(True)
            self.setSliderPosition(self._position_at(event))
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self.isSliderDown():
            self.setSliderPosition(self._position_at(event))
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.isSliderDown():
            self.setSliderPosition(self._target_at(event))
            self.setSliderDown(False)
            event.accept()
        elif event.button() == Qt.MouseButton.RightButton and self.maximum() > 0:
            self.bookmark_requested.emit(self._target_at(event))
            event.accept()
        else:
            super().mouseReleaseEvent(event)


class StudioWindow(QMainWindow):
    def __init__(self, library: StudyLibrary, model_dir: Path, translation_dir: Path) -> None:
        super().__init__()
        self.library = library
        self.model_dir = model_dir
        self.translation_dir = translation_dir
        self.media_path: Path | None = None
        self.fingerprint = ""
        self.bookmarks: list[Bookmark] = []
        self.playlist_items: list[Path] = []
        self.revision = 0
        self.worker: RecognitionJob | None = None
        self.closing = False
        self.timeline = Timeline([])
        self.pending_seek: tuple[int, bool] | None = None
        self.segment_end: int | None = None
        self.advance_at_end = False
        self.translating = False
        self.transcript_cached = False
        self.entries: list[VocabularyEntry] = []
        self.setWindowTitle("逐词 · 英语跟读")
        self.setMinimumSize(920, 570)
        self.resize(1240, 790)
        self.setAcceptDrops(True)
        self.setStyleSheet(STYLE)

        self.audio = QAudioOutput(self)
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.audio)
        self.player.setPitchCompensation(True)
        self._build()
        self.player.setVideoSink(self.video.sink)
        self.player.mediaStatusChanged.connect(self._media_status)
        self.player.seekableChanged.connect(self._apply_pending_seek)
        self.player.playbackStateChanged.connect(self._play_state)
        self.player.durationChanged.connect(self._duration)
        self.player.errorOccurred.connect(self._play_error)
        self.timer = QTimer(self, timerType=Qt.TimerType.PreciseTimer, interval=16)
        self.timer.timeout.connect(self._tick)
        self.timer.start()
        self.toast_timer = QTimer(self, singleShot=True, interval=2500)
        self.toast_timer.timeout.connect(self.toast.clear)
        self._shortcuts()
        self._refresh_book()
        self._refresh_playlist()
        self._refresh_bookmarks()
        if self.playlist_items:
            self._show_page(PLAYLIST)

    def _build(self) -> None:
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        header = QWidget()
        header.setObjectName("topbar")
        top = QHBoxLayout(header)
        top.setContentsMargins(27, 15, 27, 15)
        top.setSpacing(12)
        mark = QLabel()
        mark.setPixmap(icon("brand", size=33).pixmap(QSize(33, 33)))
        top.addWidget(mark)
        top.addWidget(label("逐词", "brand"))
        top.addWidget(label("英语跟读", "muted"))
        top.addStretch()
        open_button = action("导入视频", "folder", primary=True)
        open_button.setToolTip("导入本地视频 · Ctrl+O")
        open_button.clicked.connect(self.choose_media)
        top.addWidget(open_button)
        layout.addWidget(header)

        body = QHBoxLayout()
        body.setContentsMargins(25, 22, 25, 22)
        body.setSpacing(17)
        body.addWidget(self._build_media_panel(), 6)
        body.addWidget(self._build_study_panel(), 4)
        layout.addLayout(body, 1)

    def _build_media_panel(self) -> QWidget:
        frame, layout = panel()
        heading = QHBoxLayout()
        self.title = label("播放器", "title")
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.media_meta = label("", "muted")
        heading.addWidget(self.title, 1)
        heading.addWidget(self.media_meta)
        layout.addLayout(heading)

        self.video_stack = QStackedWidget()
        self.video = VideoSurface()
        self.video.clicked.connect(self.toggle_play)
        self.cover = action("拖入视频，或点击导入", "folder")
        self.cover.setObjectName("emptyScreen")
        self.cover.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.cover.clicked.connect(self.choose_media)
        self.video_stack.addWidget(self.cover)
        self.video_stack.addWidget(self.video)
        layout.addWidget(self.video_stack, 1)

        scrub = QHBoxLayout()
        self.elapsed = label("00:00", "clock")
        self.total = label("00:00", "clock")
        scrub.addWidget(self.elapsed)
        self.seek = SeekSlider(Qt.Orientation.Horizontal)
        self.seek.setAccessibleName("视频进度")
        self.seek.setRange(0, 0)
        self.seek.setFixedHeight(28)
        self.seek.setToolTip("右键在时间轴上设置书签，左键标记可跳转")
        self.seek.sliderMoved.connect(lambda ms: self.elapsed.setText(clock(ms)))
        self.seek.sliderReleased.connect(self._scrub_seek)
        self.seek.bookmark_requested.connect(self._bookmark_at)
        scrub.addWidget(self.seek, 1)
        scrub.addWidget(self.total)
        self.mark_here = action("", "bookmark")
        self.mark_here.setToolTip("在当前播放位置设置书签")
        self.mark_here.setAccessibleName("在当前播放位置设置书签")
        self.mark_here.setFixedWidth(39)
        self.mark_here.clicked.connect(lambda: self._bookmark_at(self.player.position()))
        scrub.addWidget(self.mark_here)
        layout.addLayout(scrub)

        transport = QHBoxLayout()
        transport.setSpacing(8)
        for name, caption, handler in (
            ("previous", "上一段", lambda: self._navigate(-1)),
            ("play", "播放", self.toggle_play),
            ("next", "下一段", lambda: self._navigate(1)),
        ):
            button = action("", name, primary=name == "play")
            button.setToolTip(caption)
            button.setAccessibleName(caption)
            button.setFixedWidth(45)
            button.clicked.connect(handler)
            if name == "play":
                self.play_button = button
            transport.addWidget(button)

        transport.addStretch()
        transport.addWidget(label("倍速", "muted"))
        self.speed_slider = QSlider(Qt.Orientation.Horizontal)
        self.speed_slider.setRange(250, 3000)
        self.speed_slider.setMinimumWidth(76)
        self.speed_slider.setMaximumWidth(135)
        self.speed_slider.setAccessibleName("拖动调整播放倍速")
        self.speed_slider.setToolTip("拖动调整倍速，右侧可输入精确数值")
        transport.addWidget(self.speed_slider, 1)
        self.speed = QDoubleSpinBox()
        self.speed.setRange(0.25, 3.0)
        self.speed.setDecimals(3)
        self.speed.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.speed.setSuffix(" ×")
        self.speed.setKeyboardTracking(False)
        self.speed.setFixedWidth(78)
        self.speed.setAccessibleName("播放倍速")
        transport.addWidget(self.speed)
        self._set_speed(float(self.library.preference("rate", "1")))
        self.speed_slider.valueChanged.connect(lambda value: self._set_speed(value / 1000))
        self.speed.valueChanged.connect(self._set_speed)
        self.speed_slider.sliderReleased.connect(self._save_speed)
        self.speed.editingFinished.connect(self._save_speed)
        layout.addLayout(transport)
        return frame

    def _set_speed(self, rate: float) -> None:
        with QSignalBlocker(self.speed), QSignalBlocker(self.speed_slider):
            self.speed.setValue(rate)
            self.speed_slider.setValue(round(self.speed.value() * 1000))
        self.player.setPlaybackRate(self.speed.value())

    def _save_speed(self) -> None:
        self.library.set_preference("rate", str(self.speed.value()))

    def _build_study_panel(self) -> QWidget:
        frame, layout = panel()
        frame.setMinimumWidth(340)
        heading = QHBoxLayout()
        self.tabs = QTabBar()
        self.tabs.setExpanding(True)
        self.tabs.setDrawBase(False)
        for caption in ("逐句字幕", "书签", "生词本", "播放列表"):
            self.tabs.addTab(caption)
        self.tabs.currentChanged.connect(self._show_page)
        heading.addWidget(self.tabs, 1)
        layout.addLayout(heading)
        subtitle_controls = QHBoxLayout()
        self.hint = label("", "muted")
        self.hint.setWordWrap(True)
        subtitle_controls.addWidget(self.hint, 1)
        self.show_chinese = QCheckBox("显示中文")
        self.show_chinese.setChecked(self.library.preference("show_chinese", "1") == "1")
        subtitle_controls.addWidget(self.show_chinese)
        layout.addLayout(subtitle_controls)

        self.pages = QStackedWidget()
        self.subtitle_panel = QStackedWidget()
        empty = label("导入视频后，字幕会按段显示在这里", "muted")
        empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.subtitle_panel.addWidget(empty)
        self.transcript = TranscriptView()
        self.transcript.show_translation = self.show_chinese.isChecked()
        self.show_chinese.toggled.connect(self._set_chinese_visible)
        self.transcript.play_segment.connect(self._play_segment)
        self.transcript.play_word.connect(self._play_word)
        self.transcript.save_word.connect(self._save_word)
        self.transcript.bookmark_segment.connect(self._bookmark_segment)
        self.subtitle_panel.addWidget(self.transcript)
        self.pages.addWidget(self.subtitle_panel)
        self.pages.addWidget(self._build_bookmarks())
        self.pages.addWidget(self._build_book())
        self.pages.addWidget(self._build_playlist())
        layout.addWidget(self.pages, 1)

        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(4)
        self.progress.hide()
        layout.addWidget(self.progress)
        status_row = QHBoxLayout()
        self.status = label("", "status")
        self.status.setWordWrap(True)
        status_row.addWidget(self.status, 1)
        self.retry = QPushButton("重试")
        self.retry.clicked.connect(self._retry)
        self.retry.hide()
        status_row.addWidget(self.retry)
        layout.addLayout(status_row)
        self.toast = label("", "toast")
        self.toast.setMinimumHeight(18)
        layout.addWidget(self.toast)
        self._show_page(SUBTITLES)
        return frame

    def _list_panel(self) -> tuple[QWidget, QVBoxLayout, QListWidget]:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        items = QListWidget()
        items.setWordWrap(True)
        items.setTextElideMode(Qt.TextElideMode.ElideRight)
        items.setStyleSheet("""
            QListWidget { background: transparent; border: 0; }
            QListWidget::item { margin: 2px 1px; padding: 9px 10px; background: #ffffff;
                border: 1px solid #dce4d9; border-radius: 7px; }
            QListWidget::item:selected { background: #e3efe0; border-color: #95af94; color: #214d34; }
        """)
        layout.addWidget(items, 1)
        return page, layout, items

    def _build_book(self) -> QWidget:
        page, layout, self.book = self._list_panel()
        self.book.itemDoubleClicked.connect(lambda _: self._play_saved())
        self.book.currentRowChanged.connect(self._select_book_row)
        controls = QHBoxLayout()
        self.replay_saved = action("播放词出处", "play")
        self.replay_saved.clicked.connect(self._play_saved)
        self.remove_saved = QPushButton("移除")
        self.remove_saved.clicked.connect(self._remove_saved)
        controls.addWidget(self.replay_saved)
        controls.addWidget(self.remove_saved)
        controls.addStretch()
        layout.addLayout(controls)
        return page

    def _build_bookmarks(self) -> QWidget:
        page, layout, self.bookmark_list = self._list_panel()
        self.bookmark_list.itemDoubleClicked.connect(lambda _: self._jump_to_bookmark())
        controls = QHBoxLayout()
        self.jump_bookmark = action("播放书签", "play")
        self.jump_bookmark.clicked.connect(self._jump_to_bookmark)
        self.remove_bookmark = QPushButton("移除")
        self.remove_bookmark.clicked.connect(self._remove_selected_bookmark)
        controls.addWidget(self.jump_bookmark)
        controls.addWidget(self.remove_bookmark)
        controls.addStretch()
        layout.addLayout(controls)
        self.bookmark_list.currentRowChanged.connect(self._select_bookmark)
        return page

    def _build_playlist(self) -> QWidget:
        page, layout, self.playlist = self._list_panel()
        self.playlist.itemDoubleClicked.connect(lambda _: self._play_playlist_item())
        controls = QHBoxLayout()
        self.play_item = action("播放", "play")
        self.play_item.clicked.connect(self._play_playlist_item)
        self.move_up = QPushButton("上移")
        self.move_up.clicked.connect(lambda: self._move_playlist(-1))
        self.move_down = QPushButton("下移")
        self.move_down.clicked.connect(lambda: self._move_playlist(1))
        self.remove_item = QPushButton("移除")
        self.remove_item.clicked.connect(self._remove_playlist_item)
        for button in (self.play_item, self.move_up, self.move_down, self.remove_item):
            controls.addWidget(button)
        controls.addStretch()
        layout.addLayout(controls)
        self.auto_advance = QCheckBox("播完自动播放下一项")
        self.auto_advance.setChecked(self.library.preference("auto_advance", "1") == "1")
        self.auto_advance.toggled.connect(
            lambda checked: self.library.set_preference("auto_advance", str(int(checked)))
        )
        layout.addWidget(self.auto_advance)
        self.playlist.currentRowChanged.connect(self._select_playlist_item)
        return page

    def _shortcuts(self) -> None:
        for key, callback in (
            ("Ctrl+O", self.choose_media), ("Ctrl+B", lambda: self._show_page(BOOKMARKS)),
            ("Space", self.toggle_play), ("Left", lambda: self._navigate(-1)),
            ("Right", lambda: self._navigate(1)),
        ):
            QShortcut(QKeySequence(key), self, activated=callback)

    def choose_media(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "导入视频", "", MEDIA_FILTER)
        self.import_media([Path(path) for path in paths])

    def import_media(self, paths: list[Path]) -> None:
        paths = [path.resolve() for path in paths if path.is_file()]
        if paths:
            self.library.add_to_playlist(paths)
            self.open_media(paths[0])

    def open_media(self, path: Path, *, start_at: int | None = None) -> None:
        path = path.resolve()
        if not path.is_file():
            self._notify("找不到视频文件。")
            return
        self.revision += 1
        self.media_path = path
        self.fingerprint = ""
        self.translating = self.transcript_cached = False
        if self.worker:
            self.worker.requestInterruption()
        self.segment_end = None
        self.advance_at_end = False
        self._load_segments([])
        self._refresh_playlist(path)
        self._refresh_bookmarks()
        self._show_page(SUBTITLES)
        self.retry.hide()
        self.title.setText(path.stem)
        self.title.setToolTip(str(path))
        self.media_meta.setText(path.suffix.lstrip(".").upper())
        self.video_stack.setCurrentWidget(self.video)
        self.pending_seek = None
        self.player.setSource(QUrl())
        if start_at is not None:
            self.pending_seek = (start_at, True)
        self.player.setSource(QUrl.fromLocalFile(str(path)))
        self._status("检查此视频的本地字幕…", busy=True)
        self._start_job()

    def _start_job(self) -> None:
        if self.worker or self.media_path is None or self.closing:
            return
        self.worker = RecognitionJob(
            self.media_path, self.library, self.model_dir, self.translation_dir, self.revision
        )
        self.worker.identified.connect(self._identified)
        self.worker.step.connect(self._phase)
        self.worker.progress.connect(self._progress)
        self.worker.completed.connect(self._recognized)
        self.worker.failed.connect(self._recognition_error)
        self.worker.translating.connect(self._translation_started)
        self.worker.translation_ready.connect(self._translation_ready)
        self.worker.translation_failed.connect(self._translation_error)
        self.worker.finished.connect(self._job_finished)
        self.worker.start()

    def _is_current_job(self) -> bool:
        worker = self.sender()
        return (isinstance(worker, RecognitionJob) and worker is self.worker
                and worker.revision == self.revision and not self.closing)

    def _identified(self, fingerprint: str) -> None:
        if self._is_current_job():
            self.fingerprint = fingerprint
            self._refresh_bookmarks()

    def _phase(self, phase: str) -> None:
        if self._is_current_job():
            self._status({
                "checking_cache": "检查此视频的本地字幕…",
                "loading_model": "加载内置英文模型…",
                "transcribing": "正在本地识别英文…",
            }.get(phase, "正在处理字幕…"), busy=True)

    def _progress(self, value: int) -> None:
        if self._is_current_job():
            self.progress.setRange(0, 100)
            self.progress.setValue(value)
            task = "正在本地翻译中文" if self.translating else "正在本地识别英文"
            self.status.setText(f"{task} · {value}%")

    def _recognized(self, segments, cached: bool) -> None:
        if self._is_current_job():
            self.transcript_cached = cached
            self._load_segments(segments)
            if segments:
                self._status("已从本地缓存加载" if cached else "识别完成，字幕已保存")
            else:
                self._status("未识别到英文语音 · 已保存结果")

    def _translation_started(self) -> None:
        if self._is_current_job():
            self.translating = True
            self._status("英文字幕已就绪 · 正在本地翻译中文…", busy=True)

    def _translation_ready(self, translations: list[str], cached: bool) -> None:
        if self._is_current_job():
            self.translating = False
            self.transcript.set_translations(translations)
            self._status("已从本地缓存加载双语字幕" if self.transcript_cached and cached else "双语字幕已保存")

    def _translation_error(self, message: str) -> None:
        if self._is_current_job():
            self.translating = False
            self._status("中文翻译失败，英文字幕仍可使用 · " + message, error=True)
            self.retry.show()

    def _set_chinese_visible(self, visible: bool) -> None:
        self.transcript.set_translation_visible(visible)
        self.library.set_preference("show_chinese", str(int(visible)))

    def _recognition_error(self, message: str) -> None:
        if self._is_current_job():
            self._status("识别失败 · " + message, error=True)
            self.retry.show()

    def _job_finished(self) -> None:
        finished = self.worker
        self.worker = None
        stale = finished.revision != self.revision
        finished.deleteLater()
        if self.closing:
            self.close()
        elif stale:
            self._start_job()

    def _status(self, message: str, *, busy: bool = False, error: bool = False) -> None:
        self.status.setObjectName("error" if error else "status")
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        self.status.setText(message)
        self.progress.setVisible(busy)
        if busy:
            self.progress.setRange(0, 0)

    def _retry(self) -> None:
        if self.media_path is not None:
            self.open_media(self.media_path)

    def _load_segments(self, segments) -> None:
        self.timeline = Timeline(segments)
        self.transcript.replace(segments)
        self.subtitle_panel.setCurrentIndex(int(bool(segments)))
        self._refresh_hint()
        self._tick()

    def _duration(self, ms: int) -> None:
        self.seek.setRange(0, ms)
        self.total.setText(clock(ms))
        self.mark_here.setEnabled(ms > 0 and bool(self.fingerprint))

    def _media_status(self, status: QMediaPlayer.MediaStatus) -> None:
        if status == QMediaPlayer.MediaStatus.LoadedMedia and self.player.audioTracks():
            self.player.setActiveAudioTrack(0)
        self._apply_pending_seek()
        if status == QMediaPlayer.MediaStatus.EndOfMedia and self.advance_at_end:
            self.advance_at_end = False
            if self.auto_advance.isChecked():
                revision = self.revision
                QTimer.singleShot(0, lambda: self._play_next_item() if revision == self.revision else None)

    def _play_error(self, _code, message: str) -> None:
        self.pending_seek = None
        self._notify("视频无法播放 · " + message)

    def _play_state(self, state: QMediaPlayer.PlaybackState) -> None:
        playing = state == QMediaPlayer.PlaybackState.PlayingState
        self.play_button.setIcon(icon("pause" if playing else "play", "#ffffff"))
        self.play_button.setAccessibleName("暂停" if playing else "播放")
        self.play_button.setToolTip("暂停" if playing else "播放")
        if playing:
            self.video_stack.setCurrentWidget(self.video)

    def _tick(self) -> None:
        position = self.player.position()
        if self.segment_end is not None and position >= self.segment_end:
            self.segment_end = None
            self.player.pause()
        if not self.seek.isSliderDown():
            self.seek.setValue(position)
            self.elapsed.setText(clock(position))
        row, word = self.timeline.locate(position)
        self.transcript.highlight(row, word, follow=self.pages.currentIndex() == 0)

    def _apply_pending_seek(self, *_event) -> None:
        if self.pending_seek is None or self.player.mediaStatus() not in LOADED:
            return
        position, autoplay = self.pending_seek
        if not self.player.isSeekable():
            if position == 0 and autoplay:
                self.pending_seek = None
                self.advance_at_end = self.segment_end is None
                self.player.play()
            return
        self.pending_seek = None
        self.player.setPosition(position)
        self.advance_at_end = autoplay and self.segment_end is None
        if autoplay:
            self.player.play()
        self._tick()

    def _seek_to(self, position: int, *, autoplay: bool) -> None:
        self.pending_seek = (position, autoplay)
        self._apply_pending_seek()

    def _scrub_seek(self) -> None:
        self.segment_end = None
        self._seek_to(self.seek.sliderPosition(), autoplay=self.player.isPlaying())

    def toggle_play(self) -> None:
        if self.media_path is None:
            self.choose_media()
        elif self.player.isPlaying():
            self.advance_at_end = False
            self.player.pause()
        else:
            self.advance_at_end = self.segment_end is None
            self.player.play()

    def _play_segment(self, row: int) -> None:
        segment = self.timeline.segments[row]
        self.segment_end = segment.end_ms
        self._seek_to(segment.start_ms, autoplay=True)

    def _play_word(self, row: int, column: int) -> None:
        self.segment_end = None
        self._seek_to(self.timeline.segments[row].words[column].start_ms, autoplay=True)

    def _navigate(self, direction: int) -> None:
        if self.timeline.segments:
            self._play_segment(max(0, min(len(self.timeline.segments) - 1,
                                          self.transcript.current_row + direction)))

    def _notify(self, message: str) -> None:
        self.toast.setText(message)
        self.toast_timer.start()

    def _save_word(self, row: int, column: int) -> None:
        segment = self.timeline.segments[row]
        word = segment.words[column]
        spelling = vocabulary_word(word.text)
        if not spelling or self.media_path is None:
            return
        try:
            saved = self.library.save_word(VocabularyEntry(
                spelling, segment.text, str(self.media_path),
                self.title.text(), word.start_ms,
            ))
            self._refresh_book()
        except sqlite3.Error:
            self._notify("保存生词失败，请重试。")
            return
        self._notify(f"{spelling} {'已加入生词本' if saved else '已在生词本中'}")

    def _refresh_book(self) -> None:
        self.entries = self.library.vocabulary()
        self.book.clear()
        self.transcript.saved_words = {entry.word for entry in self.entries}
        self.transcript.viewport().update()
        for entry in self.entries:
            item = QListWidgetItem(f"{entry.word}\n{entry.context}\n{entry.media_title}  ·  {clock(entry.position_ms)}")
            item.setToolTip(entry.context)
            self.book.addItem(item)
        self._select_book_row(self.book.currentRow())
        self._refresh_hint()

    def _select_book_row(self, row: int) -> None:
        self.replay_saved.setEnabled(row >= 0 and not self.entries[row].demo)
        self.remove_saved.setEnabled(row >= 0)

    def _show_page(self, page: int) -> None:
        with QSignalBlocker(self.tabs):
            self.tabs.setCurrentIndex(page)
        self.pages.setCurrentIndex(page)
        self.show_chinese.setVisible(page == SUBTITLES)
        self._refresh_hint()

    def _refresh_hint(self) -> None:
        messages = (
            "左键跳播 · 右键收词" if self.timeline.segments else "",
            (f"本视频 · {len(self.bookmarks)} 个书签" if self.bookmarks
             else "点击字幕卡片上的书签图标，或右键时间轴"),
            f"{len(self.entries)} 个单词" if self.entries else "右键字幕中的单词即可收藏",
            (f"{len(self.playlist_items)} 个视频 · 双击播放" if self.playlist_items
             else "导入多个视频即可添加到列表"),
        )
        self.hint.setText(messages[self.pages.currentIndex()])

    def _play_saved(self) -> None:
        if self.book.currentRow() < 0:
            return
        entry = self.entries[self.book.currentRow()]
        if entry.demo:
            return
        path = Path(entry.media_path)
        if self.media_path == path:
            self.segment_end = None
            self._seek_to(entry.position_ms, autoplay=True)
            self._show_page(SUBTITLES)
        else:
            self.open_media(path, start_at=entry.position_ms)

    def _remove_saved(self) -> None:
        if self.book.currentRow() < 0:
            return
        entry = self.entries[self.book.currentRow()]
        try:
            self.library.remove_word(entry.word)
            self._refresh_book()
        except sqlite3.Error:
            self._notify("移除失败，请重试。")

    def _bookmark_segment(self, row: int) -> None:
        segment = self.timeline.segments[row]
        self._bookmark_at(segment.start_ms, segment.text)

    def _bookmark_at(self, position: int, title: str = "") -> None:
        if not self.fingerprint:
            self._notify("请等待视频读取完成")
            return
        if not title and self.timeline.segments:
            row, _ = self.timeline.locate(position)
            if row >= 0 and position <= self.timeline.segments[row].end_ms:
                title = self.timeline.segments[row].text
        try:
            saved = self.library.toggle_bookmark(self.fingerprint, Bookmark(position, title or "时间轴书签"))
            self._refresh_bookmarks()
            self._notify(f"{clock(position)} {'已添加书签' if saved else '已移除书签'}")
        except sqlite3.Error:
            self._notify("更新书签失败，请重试。")

    def _refresh_bookmarks(self) -> None:
        self.bookmarks = self.library.bookmarks(self.fingerprint) if self.fingerprint else []
        self.bookmark_list.clear()
        for mark in self.bookmarks:
            item = QListWidgetItem(f"{clock(mark.position_ms)}   {mark.title}")
            item.setToolTip(mark.title)
            self.bookmark_list.addItem(item)
        self.seek.markers = [mark.position_ms for mark in self.bookmarks]
        self.seek.update()
        self.mark_here.setEnabled(bool(self.fingerprint) and self.seek.maximum() > 0)
        self.transcript.bookmark_positions = set(self.seek.markers)
        self.transcript.viewport().update()
        self._select_bookmark(-1)
        self._refresh_hint()

    def _select_bookmark(self, row: int) -> None:
        self.jump_bookmark.setEnabled(row >= 0)
        self.remove_bookmark.setEnabled(row >= 0)

    def _jump_to_bookmark(self) -> None:
        row = self.bookmark_list.currentRow()
        if row >= 0:
            self.segment_end = None
            self._seek_to(self.bookmarks[row].position_ms, autoplay=True)
            self._show_page(SUBTITLES)

    def _remove_selected_bookmark(self) -> None:
        row = self.bookmark_list.currentRow()
        if row >= 0:
            self._bookmark_at(self.bookmarks[row].position_ms)

    def _refresh_playlist(self, selected: Path | None = None) -> None:
        self.playlist_items = self.library.playlist()
        self.playlist.clear()
        for path in self.playlist_items:
            title = f"▶  {path.stem}" if path == self.media_path else path.stem
            item = QListWidgetItem(title)
            item.setToolTip(str(path))
            self.playlist.addItem(item)
        if selected in self.playlist_items:
            self.playlist.setCurrentRow(self.playlist_items.index(selected))
        self._select_playlist_item(self.playlist.currentRow())
        self._refresh_hint()

    def _select_playlist_item(self, row: int) -> None:
        self.play_item.setEnabled(row >= 0)
        self.remove_item.setEnabled(row >= 0)
        self.move_up.setEnabled(row > 0)
        self.move_down.setEnabled(0 <= row < len(self.playlist_items) - 1)

    def _play_playlist_item(self) -> None:
        row = self.playlist.currentRow()
        if row >= 0:
            self.open_media(self.playlist_items[row], start_at=0)

    def _play_next_item(self) -> None:
        if self.media_path not in self.playlist_items:
            return
        row = self.playlist_items.index(self.media_path)
        for path in self.playlist_items[row + 1:]:
            if path.is_file():
                self.open_media(path, start_at=0)
                return

    def _move_playlist(self, direction: int) -> None:
        row = self.playlist.currentRow()
        if row >= 0:
            path = self.playlist_items[row]
            self.library.move_playlist_item(path, direction)
            self._refresh_playlist(path)

    def _remove_playlist_item(self) -> None:
        row = self.playlist.currentRow()
        if row >= 0:
            self.library.remove_from_playlist(self.playlist_items[row])
            self._refresh_playlist()
            self.playlist.setCurrentRow(min(row, len(self.playlist_items) - 1))

    def dragEnterEvent(self, event) -> None:
        if any(url.isLocalFile() and Path(url.toLocalFile()).is_file() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            self.import_media(paths)
            event.acceptProposedAction()

    def closeEvent(self, event) -> None:
        if self.worker is not None and self.worker.isRunning():
            self.closing = True
            self.worker.requestInterruption()
            self.player.stop()
            self._status("正在结束当前识别…", busy=True)
            event.ignore()
            return
        self.player.stop()
        self._save_speed()
        super().closeEvent(event)
