from __future__ import annotations

import logging
import sqlite3
import wave
from time import monotonic
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QRect, QSignalBlocker, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QCursor, QPainter, QPainterPath
from PySide6.QtMultimedia import QAudioOutput, QMediaDevices, QMediaPlayer, QVideoSink
from PySide6.QtWidgets import (
    QApplication,
    QDialogButtonBox,
    QFormLayout,
    QLineEdit,
    QPlainTextEdit,
    QMenu,
    QWidgetAction,
    QAbstractSpinBox,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from shadowing_player.studio.bulk_pause_dialog import BulkPauseDialog
from shadowing_player.studio.desk import Desk, ClipLabel, Journal, tool
from shadowing_player.studio.practice import PracticeView
from shadowing_player.studio.notes import ListeningNotes
from shadowing_player.studio.rehearsal import RehearsalDialog
from shadowing_player.studio.focus_view import FocusView
from shadowing_player.studio.queue_panel import QueuePanel
from shadowing_player.studio.full_transcript import FullTranscriptView
from shadowing_player.studio.library import (
    Bookmark,
    StudyLibrary,
    Timeline,
    VocabularyEntry,
    media_fingerprint,
    vocabulary_word,
)
from shadowing_player.studio.pause_edit import PauseDialog, PauseDraft
from shadowing_player.studio.playlist_panel import PlaylistPanel
from shadowing_player.studio.reading import correct_spoken_glosses
from shadowing_player.studio.recognition import RecognitionJob
from shadowing_player.studio.seek_slider import SeekSlider
from shadowing_player.studio.shortcut_settings import (
    ShortcutDialog,
    mouse_parts,
    shortcut,
    shortcut_caption,
    word_mouse,
)
from shadowing_player.studio.speech import SpeechDialog
from shadowing_player.studio.theme import Picker, INK, colors, stylesheet, icon
from shadowing_player.studio.transcript_view import TranscriptView, clock
from shadowing_player.studio.waveform import WaveformJob


MEDIA_FILTER = (
    "音频和视频 (*.mp3 *.wav *.m4a *.aac *.flac *.ogg *.opus *.wma "
    "*.mp4 *.m4v *.mov *.webm *.mkv *.avi *.wmv *.mpg *.mpeg *.ts);;所有文件 (*)"
)
LOGGER = logging.getLogger(__name__)
FOCUS, SUBTITLES, FULL_TEXT, BOOKMARKS, VOCABULARY, QUEUE, PLAYLIST = range(7)
PLAYBACK_MODES = (
    ("单播停止", "stop"),
    ("顺序播放", "order"),
    ("列表循环", "list_loop"),
    ("单项循环", "item_loop"),
)
LOADED = {
    QMediaPlayer.MediaStatus.LoadedMedia,
    QMediaPlayer.MediaStatus.BufferingMedia,
    QMediaPlayer.MediaStatus.BufferedMedia,
    QMediaPlayer.MediaStatus.EndOfMedia,
}


@dataclass(frozen=True)
class PlayInterval:
    start_ms: int
    end_ms: int
    repeat: bool
    sentence: bool = False


def bilingual_text(segments, translations, kind):
    def stamp(ms):
        return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"

    blocks = []
    for index, segment in enumerate(segments):
        lines = []
        if kind == "srt":
            lines += [str(index + 1), f"{stamp(segment.start_ms)} --> {stamp(segment.end_ms)}"]
        lines.append(segment.text.strip())
        if index < len(translations) and translations[index]:
            lines.append(translations[index].strip())
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) + "\n"


def label(text: str, style: str) -> QLabel:
    widget = QLabel(text)
    widget.setObjectName(style)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    return widget


def panel(name: str) -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName(name)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(15, 13, 15, 12)
    layout.setSpacing(9)
    return frame, layout


def action(text: str, name: str, primary: bool = False) -> QPushButton:
    button = QPushButton(text)
    button.setProperty("iconName", name)
    button.setIcon(icon(name, "#fffdfa" if primary else INK))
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
        self.playing = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("点击播放或暂停")

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rounded = QPainterPath()
        rounded.addRoundedRect(self.rect().toRectF(), 15, 15)
        painter.setClipPath(rounded)
        painter.fillRect(self.rect(), QColor("#12242c"))
        image = self.sink.videoFrame().toImage()
        if image.isNull():
            center = self.rect().center()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#f0e4d6"))
            painter.drawEllipse(center, 26, 26)
            name = "pause" if self.playing else "play"
            icon(name, INK, 24).paint(painter, center.x() - 12, center.y() - 12, 24, 24)
            return
        size = image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        destination = QRect(
            (self.width() - size.width()) // 2,
            (self.height() - size.height()) // 2,
            size.width(),
            size.height(),
        )
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(destination, image)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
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
        self.pause_drafts: dict[Path, PauseDraft] = {}
        self.pause_draft: PauseDraft | None = None
        self.pause_source = False
        self.key_bindings = []
        self.bookmarks: list[Bookmark] = []
        self.playback_playlist_id: int | None = None
        self.revision = 0
        self.worker: RecognitionJob | None = None
        self.waveform_job: WaveformJob | None = None
        self.waveform_key = None
        self.waveform_cache = OrderedDict()
        self.closing = False
        self.timeline = Timeline([])
        self.pending_seek: tuple[int, bool] | None = None
        self.segment_end: int | None = None
        self.word_to_repeat: tuple[int, int] | None = None
        self.interval: PlayInterval | None = None
        self.rehearsal = None
        self.review_target = None
        self.practice_pending = False
        self.advance_at_end = False
        self.translating = False
        self.transcript_cached = False
        self.entries: list[VocabularyEntry] = []
        self.setWindowTitle("逐词 · 英语跟读")
        self.setMinimumSize(920, 570)
        self.resize(1240, 790)
        self.setAcceptDrops(True)

        self.media_devices = QMediaDevices(self)
        self.audio = QAudioOutput(QMediaDevices.defaultAudioOutput(), self)
        self.media_devices.audioOutputsChanged.connect(self._sync_audio_output)
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.audio)
        self.player.setPitchCompensation(True)
        self._build()
        self.player.setVideoSink(self.video.sink)
        self.player.mediaStatusChanged.connect(self._media_status)
        self.player.seekableChanged.connect(self._apply_pending_seek)
        self.player.seekableChanged.connect(self._select_interval)
        self.player.playbackStateChanged.connect(self._play_state)
        self.player.durationChanged.connect(self._duration)
        self.player.activeTracksChanged.connect(self._request_waveform)
        self.player.hasVideoChanged.connect(self._update_media_layout)
        self.player.errorOccurred.connect(self._play_error)
        self.timer = QTimer(self, timerType=Qt.TimerType.PreciseTimer, interval=16)
        self.timer.timeout.connect(self._tick)
        self.timer.start()
        self.toast_timer = QTimer(self, singleShot=True, interval=2500)
        self.toast_timer.timeout.connect(self.toast.hide)
        self._shortcuts()
        self._refresh_book()
        self._refresh_bookmarks()
        QApplication.styleHints().colorSchemeChanged.connect(self._apply_theme)
        self._apply_theme()

    def _build(self) -> None:
        self.journal = Journal(self.library)
        self.immersive = False
        self.force_wide = False
        self.folded = self.library.preference("folded", "0") == "1"
        self.root = QWidget()
        self.root.setObjectName("root")
        self.setCentralWidget(self.root)
        layout = QVBoxLayout(self.root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        shell = QHBoxLayout()
        shell.setSpacing(0)
        layout.addLayout(shell, 1)
        shell.addWidget(self._build_rail())
        self.workspace = QWidget()
        shell.addWidget(self.workspace, 1)
        self.work_layout = QVBoxLayout(self.workspace)
        self.work_layout.setContentsMargins(22, 0, 22, 16)
        self.work_layout.setSpacing(0)
        self.header = QWidget()
        self.header.setFixedHeight(74)
        top = QHBoxLayout(self.header)
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(10)
        self.title = ClipLabel("学习首页", "title")
        self.media_meta = label("", "badge")
        self.media_meta.setFixedHeight(25)
        self.media_meta.hide()
        top.addWidget(self.title, 1)
        top.addWidget(self.media_meta)
        self.speech_button = tool(" 文字转语音", "bars", self._open_speech, "")
        self.speech_button.setAccessibleName("文字转语音")
        top.addWidget(self.speech_button)
        self.import_button = tool(" 导入媒体", "add", self.choose_media, "primary")
        self.import_button.setAccessibleName("导入媒体")
        top.addWidget(self.import_button)
        self.work_layout.addWidget(self.header)

        self.stack = QStackedWidget()
        self.work_layout.addWidget(self.stack, 1)
        self.desk = Desk(self.journal)
        self.desk.import_requested.connect(self.choose_media)
        self.desk.speech_requested.connect(self._open_speech)
        self.desk.open_requested.connect(self._resume)
        self.desk.manage.connect(lambda: self._show_page(PLAYLIST))
        self.desk.review.connect(lambda: self._show_page(VOCABULARY))
        self.stack.addWidget(self.desk)
        self.studio = QWidget()
        self.body = QHBoxLayout(self.studio)
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(14)
        self.video = VideoSurface()
        self.video.clicked.connect(self.toggle_play)
        self.video_column = QWidget()
        self.video_column.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        visual = QVBoxLayout(self.video_column)
        visual.setContentsMargins(0, 0, 0, 0)
        visual.setSpacing(12)
        visual.addWidget(self.video)
        self.notes = ListeningNotes(self.library, self.player)
        self.notes.message.connect(self._notify)
        self.notes.body.jump.connect(self._jump_note)
        visual.addWidget(self.notes, 1)
        self.body.addWidget(self.video_column, 4)
        self.video_column.hide()
        self.video.hide()
        self.video.sink.videoSizeChanged.connect(self._fit_video)
        self.reading = self._build_study_panel()
        self.body.addWidget(self.reading, 6)
        self.stack.addWidget(self.studio)
        practice_frame, practice_layout = panel("reading")
        self.practice = PracticeView(self.library)
        self.practice.play_segment.connect(self._play_segment)
        self.practice.audition_word.connect(self._audition_word)
        self.practice.exit_requested.connect(self._listen)
        practice_layout.addWidget(self.practice)
        self.stack.addWidget(practice_frame)

        self.shade = QFrame(self.root)
        self.shade.setStyleSheet("background:rgba(18,46,51,30);")
        self.shade.mousePressEvent = lambda event: self._close_drawer()
        self.shade.hide()
        self.drawer, drawer_layout = panel("drawer")
        self.drawer.setParent(self.root)
        self.drawer.setAutoFillBackground(True)
        drawer_head = QHBoxLayout()
        self.drawer_title = label("", "section")
        drawer_head.addWidget(self.drawer_title, 1)
        close = tool("", "close", self._close_drawer)
        close.setAccessibleName("收起")
        drawer_head.addWidget(close)
        drawer_layout.addLayout(drawer_head)
        self.drawer_pages = QStackedWidget()
        self.drawer_pages.addWidget(self._build_bookmarks())
        self.drawer_pages.addWidget(self._build_book())
        self.queue = QueuePanel(self.library)
        self.queue.play_file.connect(
            lambda path, list_id: self.open_media(path, start_at=0, playlist_id=list_id)
        )
        self.queue.manage.connect(lambda: self._show_page(PLAYLIST))
        self.queue.message.connect(self._notify)
        self.drawer_pages.addWidget(self.queue)
        self.drawer_pages.addWidget(self._build_playlist())
        self.queue.saved.connect(self.playlists.refresh_lists)
        self.playlists.changed.connect(self._sync_queue)
        drawer_layout.addWidget(self.drawer_pages)
        self.drawer.hide()
        self.footer = self._build_footer()
        layout.addWidget(self.footer)
        self.footer.hide()
        self.toast = label("", "toast")
        self.toast.setParent(self.root)
        self.toast.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.toast.hide()
        self._sync_queue()
        self._show_page(FOCUS)
        self._home()
        self.session_timer = QTimer(self, interval=12000)
        self.session_timer.timeout.connect(self._checkpoint)
        self.session_timer.start()
        QApplication.instance().focusChanged.connect(self._guard_shortcuts)

    def _build_rail(self):
        self.rail = QFrame()
        self.rail.setObjectName("rail")
        col = QVBoxLayout(self.rail)
        col.setContentsMargins(12, 0, 12, 16)
        col.setSpacing(5)
        identity = QHBoxLayout()
        self.logo = QPushButton()
        self.logo.setObjectName("flat")
        self.logo.setIcon(icon("brand", size=32))
        self.logo.setIconSize(QSize(32, 32))
        self.logo.setFixedSize(42, 44)
        self.logo.setToolTip("展开或收起侧栏")
        self.logo.clicked.connect(self._fold)
        identity.addWidget(self.logo)
        self.brand = label("逐词", "brand")
        identity.addWidget(self.brand, 1)
        self.collapse = tool("", "sidebar", self._fold)
        self.collapse.setAccessibleName("收起侧栏")
        identity.addWidget(self.collapse)
        col.addSpacing(12)
        col.addLayout(identity)
        col.addSpacing(14)
        self.rail_buttons = []
        self.routes = []
        for title, name, callback in (
            ("学习首页", "home", self._home),
            ("精听跟读", "headphones", self._listen),
            ("听写训练", "pen", self._practice),
            ("生词本", "book", lambda: self._toggle_drawer(VOCABULARY)),
            ("播放列表", "queue", lambda: self._toggle_drawer(PLAYLIST)),
            ("随听笔记", "file", self._toggle_notes),
        ):
            btn = self._nav(title, name, callback)
            btn.setCheckable(True)
            self.routes.append(btn)
            col.addWidget(btn)
        col.addSpacing(12)
        divider = QFrame()
        divider.setObjectName("rule")
        divider.setFixedHeight(1)
        col.addWidget(divider)
        self.collections = QWidget()
        lists = QVBoxLayout(self.collections)
        lists.setContentsMargins(0, 4, 0, 0)
        lists.setSpacing(1)
        heading = QHBoxLayout()
        heading.addSpacing(10)
        heading.addWidget(label("我的列表", "minor"), 1)
        add = tool("", "add", lambda: self.playlists._edit_list(create=True))
        add.setToolTip("新建播放列表")
        add.setAccessibleName("新建播放列表")
        heading.addWidget(add)
        lists.addLayout(heading)
        self.list_links = QListWidget()
        self.list_links.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list_links.itemClicked.connect(self._open_list)
        self.list_links.setObjectName("collections")
        lists.addWidget(self.list_links, 1)
        col.addWidget(self.collections, 1)
        self.spacer = QWidget()
        col.addWidget(self.spacer, 1)
        self.appearance = Picker()
        self.appearance.setAccessibleName("外观主题")
        for caption, value in (("浅色", "light"), ("深色", "dark"), ("跟随系统", "system")):
            self.appearance.addItem(caption, value)
        self.appearance.setCurrentIndex(
            max(0, self.appearance.findData(self.library.preference("theme", "light")))
        )
        self.appearance.currentIndexChanged.connect(self._choose_theme)
        self.theme_btn = self._nav("外观主题", "sun", self._theme_menu)
        col.addWidget(self.theme_btn)
        col.addWidget(self._nav("快捷键", "key", self._open_shortcut_settings))
        return self.rail

    def _nav(self, title, name, handler):
        btn = tool(title, name, handler, "nav")
        btn.setAccessibleName(title)
        btn.setToolTip(title)
        btn.setIconSize(QSize(19, 19))
        self.rail_buttons.append(btn)
        return btn

    def _theme_menu(self):
        menu = QMenu(self)
        for i in range(self.appearance.count()):
            opt = menu.addAction(self.appearance.itemText(i))
            opt.setCheckable(True)
            opt.setChecked(self.appearance.currentIndex() == i)
            opt.triggered.connect(lambda checked=False, selected=i: self.appearance.setCurrentIndex(selected))
        menu.exec(self.theme_btn.mapToGlobal(self.theme_btn.rect().topRight()))
        menu.deleteLater()

    def _fold(self):
        self.folded = self.rail.width() > 100
        self.force_wide = not self.folded
        self.library.set_preference("folded", str(int(self.folded)))
        self._fit()

    def _fit(self):
        narrow = self.folded or (
            not self.force_wide
            and (
                self.width() < 1080
                or (self.player.hasVideo() and self.width() < 1300 and self.stack.currentIndex() == 1)
            )
        )
        self.rail.setFixedWidth(68 if narrow else 188)
        for w in (self.brand, self.collapse, self.collections):
            w.setVisible(not narrow)
        self.spacer.setVisible(narrow)
        for btn in self.rail_buttons:
            btn.setText("" if narrow else "  " + btn.accessibleName())
            if btn.property("folded") != narrow:
                btn.setProperty("folded", narrow)
                btn.style().unpolish(btn)
                btn.style().polish(btn)
        self.speed_slider.setVisible(self.width() >= 1080)
        self.header.setFixedHeight(60 if self.height() < 685 else 74)
        self._position_drawer()
        self._fit_reading()
        QTimer.singleShot(0, self, self._fit_video)

    def _fit_video(self):
        if self.video.isHidden():
            return
        size = self.video.sink.videoSize()
        w, h = self.video_column.width(), self.video_column.height()
        aspect = size.height() / size.width() if size.width() > 0 else 9 / 16
        limit = h - 161 if not self.notes.isHidden() else h
        self.video.setFixedHeight(min(max(100, limit), round(w * aspect)) if not self.notes.isHidden() else h)

    def _toggle_notes(self):
        self._close_drawer()
        if self.media_path is None:
            self._refresh_routes()
            self._notify("请先打开一份音频或视频")
            return
        if self.stack.currentIndex() != 1:
            self._listen()
            visible = True
        else:
            visible = self.notes.isHidden() or self.video_column.isHidden()
        self.notes.setVisible(visible)
        self.video_column.setVisible(visible or self.player.hasVideo())
        self._refresh_routes()
        if visible:
            self.notes.body.setFocus()
        QTimer.singleShot(0, self, self._fit_video)
        QTimer.singleShot(0, self, self._fit_reading)

    def _jump_note(self, ms):
        self._stop_training()
        self._clear_interval()
        self.segment_end = None
        self._seek_to(min(ms, self.player.duration()), autoplay=True)

    def _fit_reading(self):
        compact = self.reading.width() < 670
        self.hint.setVisible(not compact)
        self.tabs.setTabText(0, "聚焦" if compact else "跟读聚焦")
        for btn in (self.replay, self.repeat_btn, self.tag, self.train):
            btn.setText("" if compact else " " + btn.accessibleName())
        self.pause_edit_button.setVisible(self.pause_source and not compact)
        self.bulk_pause_button.setVisible(self.pause_source and not compact)
        self.pause_menu.setVisible(self.pause_source and compact)
        self.pause_export_button.setText("另存" if compact else "另存 WAV")
        self.counter.setVisible(not compact)

    def _position_drawer(self):
        height = self.root.height() - (0 if self.footer.isHidden() else self.footer.height())
        self.shade.setGeometry(self.workspace.x(), 0, self.workspace.width(), height)
        self.shade.raise_()
        self.drawer.setGeometry(self.root.width() - self.drawer.width(), 0, self.drawer.width(), height)
        self.drawer.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "footer"):
            self._fit()
            QTimer.singleShot(0, self, self._fit_reading)

    def _open_list(self, item):
        list_id = item.data(Qt.ItemDataRole.UserRole)
        with QSignalBlocker(self.playlists.categories), QSignalBlocker(self.playlists.list_search):
            self.playlists.list_search.clear()
            self.playlists.categories.setCurrentIndex(0)
        self.playlists.item_search.clear()
        self.playlists.refresh_lists(list_id)
        self._show_page(PLAYLIST)

    def _refresh_routes(self):
        current = self.stack.currentIndex()
        if not self.drawer.isHidden():
            current = {VOCABULARY: 3, PLAYLIST: 4}.get(self.drawer_pages.currentIndex() + BOOKMARKS, current)
        for i, btn in enumerate(self.routes):
            btn.setChecked(i == current or (i == 5 and self.notes.isVisible()))
            btn.setIcon(
                icon(btn.property("iconName"), colors(self).accent if i == current else colors(self).muted, 19)
            )

    def _home(self):
        self._stop_training()
        self._checkpoint()
        self._set_immersive(False)
        self.stack.setCurrentIndex(0)
        self._close_drawer()
        self.title.setText("学习首页")
        self.title.setToolTip("")
        self.media_meta.hide()
        self._refresh_desk()
        self._guard_shortcuts()
        self._fit()

    def _refresh_desk(self):
        chosen = self.playlists.selected_id
        self.desk.refresh(chosen, self.library.playlist(chosen), self.entries)

    def _resume(self, path, list_id, position):
        if not path.is_file():
            self.journal.remove(path)
            self._refresh_desk()
            self._notify("找不到文件，请重新导入媒体")
            return
        if list_id is not None and path not in self.library.playlist(list_id):
            list_id = None
        if path == self.media_path:
            self._listen()
            self._clear_interval()
            self.segment_end = None
            if position and self.player.position() < self.player.duration() - 1000:
                position = self.player.position()
            self._seek_to(position, autoplay=True)
        else:
            self.open_media(path, start_at=position, playlist_id=list_id)

    def _checkpoint(self):
        if not self.media_path or self.closing:
            return
        self.journal.checkpoint(
            self.media_path, self.playback_playlist_id, self.player.position(), self.player.duration()
        )
        if self.stack.currentIndex() == 0:
            self.desk.update_stats()

    def _listen(self):
        if self.media_path is None:
            self._refresh_routes()
            self.choose_media()
            return
        self.stack.setCurrentIndex(1)
        self._close_drawer()
        self.title.setText(self.media_path.stem)
        self.title.setToolTip(str(self.media_path))
        self.media_meta.setText(self.media_path.suffix.lstrip(".").upper())
        self.media_meta.show()
        self.footer.show()
        self._guard_shortcuts()
        self._fit()

    def _practice(self):
        if not self.timeline.segments:
            self._refresh_routes()
            if self.media_path is None:
                self.choose_media()
                self.practice_pending = self.media_path is not None
                return
            self._notify("请先打开素材，字幕就绪后即可听写")
            return
        if self.stack.currentIndex() == 2:
            self._close_drawer()
            self.practice.focus_input()
            return
        self._set_immersive(False)
        self.player.pause()
        self._clear_interval()
        self.stack.setCurrentIndex(2)
        self._close_drawer()
        self.title.setText("听写训练   /   " + self.media_path.stem)
        self.media_meta.hide()
        row = max(0, self.timeline.locate(self.player.position())[0])
        self.practice.load(self.timeline.segments, self.fingerprint, row)
        self.practice.set_translations(self.transcript.translations)
        self._guard_shortcuts()
        self.practice.focus_input()
        self.practice.replay()

    def _guard_shortcuts(self, *_args):
        focus = QApplication.focusWidget()
        writing = isinstance(focus, (QLineEdit, QAbstractSpinBox, QPlainTextEdit))
        practicing = self.stack.currentIndex() == 2
        for btn in self.skip_buttons:
            btn.setVisible(not practicing)
        self.seek.setEnabled(not practicing)
        for binding in self.key_bindings:
            binding.setEnabled(not practicing and not writing)

    def _set_immersive(self, active):
        self.immersive = active
        self.header.setVisible(not active)
        self.rail.setVisible(not active)
        self.expand.setProperty("iconName", "collapse" if active else "expand")
        self.expand.setIcon(icon(self.expand.property("iconName"), colors(self).ink))
        self.expand.setToolTip("退出专注模式" if active else "专注模式")
        self.work_layout.setContentsMargins(15 if active else 22, 14 if active else 0, 15 if active else 22, 14)
        QTimer.singleShot(0, self, self._fit_reading)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            if not self.drawer.isHidden():
                self._close_drawer()
            elif not self.search_line.isHidden():
                self._toggle_search()
            elif self.immersive:
                self._set_immersive(False)
            elif self.stack.currentIndex() == 2:
                self._listen()
            else:
                super().keyPressEvent(event)
            return
        super().keyPressEvent(event)

    def _build_footer(self) -> QWidget:
        frame, layout = panel("footer")
        layout.setContentsMargins(22, 2, 22, 10)
        layout.setSpacing(3)
        scrub = QHBoxLayout()
        self.elapsed = label("00:00", "clock")
        self.total = label("00:00", "clock")
        self.seek = SeekSlider(Qt.Orientation.Horizontal)
        self.seek.setAccessibleName("播放进度")
        self.seek.setRange(0, 0)
        self.seek.setFixedHeight(40)
        self.seek.sliderMoved.connect(lambda ms: self.elapsed.setText(clock(ms)))
        self.seek.sliderReleased.connect(self._scrub_seek)
        self.seek.bookmark_requested.connect(self._bookmark_at)
        scrub.addWidget(self.elapsed)
        scrub.addWidget(self.seek, 1)
        scrub.addWidget(self.total)
        layout.addLayout(scrub)
        transport = QHBoxLayout()
        transport.setSpacing(0)
        left = QHBoxLayout()
        left.setSpacing(8)
        self.speed_slider = QSlider(Qt.Orientation.Horizontal)
        self.speed_slider.setRange(250, 3000)
        self.speed_slider.setFixedWidth(78)
        self.speed_slider.setAccessibleName("拖动调整倍速")
        left.addWidget(self.speed_slider)
        self.speed = QDoubleSpinBox()
        self.speed.setRange(0.25, 3.0)
        self.speed.setDecimals(3)
        self.speed.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.speed.setSuffix(" ×")
        self.speed.setKeyboardTracking(False)
        self.speed.setFixedWidth(80)
        self.speed.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.speed.setAccessibleName("播放倍速")
        left.addWidget(self.speed)
        self._set_speed(float(self.library.preference("rate", "1")))
        self.speed_slider.valueChanged.connect(lambda value: self._set_speed(value / 1000))
        self.speed.valueChanged.connect(self._set_speed)
        self.speed_slider.sliderReleased.connect(self._save_speed)
        self.speed.editingFinished.connect(self._save_speed)
        self.playback_mode = Picker()
        for caption, mode in PLAYBACK_MODES:
            self.playback_mode.addItem(caption, mode)
        self.playback_mode.setAccessibleName("播放模式")
        previous = "order" if self.library.preference("auto_advance", "1") == "1" else "stop"
        self.playback_mode.setCurrentIndex(
            max(0, self.playback_mode.findData(self.library.preference("playback_mode", previous)))
        )
        self.playback_mode.currentIndexChanged.connect(
            lambda _: self.library.set_preference("playback_mode", self.playback_mode.currentData())
        )
        mode_button = tool(" " + self.playback_mode.currentText(), "repeat", lambda: None, "flat")
        mode_menu = QMenu(mode_button)
        for i, (caption, _) in enumerate(PLAYBACK_MODES):
            choice = mode_menu.addAction(caption)
            choice.triggered.connect(lambda _, index=i: self.playback_mode.setCurrentIndex(index))
        self.playback_mode.currentTextChanged.connect(lambda value: mode_button.setText(" " + value))
        mode_button.setMenu(mode_menu)
        mode_button.setToolTip("播放模式")
        left.addWidget(mode_button)
        left.addStretch()
        transport.addLayout(left, 1)
        center = QHBoxLayout()
        center.setSpacing(9)
        self.skip_buttons = []
        for name, caption, handler in (
            ("replay", "后退 5 秒", lambda: self._skip(-5000)),
            ("previous", "上一句", lambda: self._navigate(-1)),
            ("play", "播放", self.toggle_play),
            ("next", "下一句", lambda: self._navigate(1)),
            ("jump", "前进 5 秒", lambda: self._skip(5000)),
        ):
            button = tool("", name, handler, "transport" if name == "play" else "flat")
            button.setToolTip(caption)
            button.setAccessibleName(caption)
            if name in ("replay", "jump"):
                self.skip_buttons.append(button)
            if name == "play":
                button.setFixedSize(44, 44)
                button.setIconSize(QSize(24, 24))
                self.play_button = button
            else:
                button.setFixedWidth(36)
                button.setIconSize(QSize(20, 20))
            center.addWidget(button)
        transport.addLayout(center)
        right = QHBoxLayout()
        right.setSpacing(8)
        right.addStretch()
        self.tags_button = tool(" 标签", "bookmark", lambda: self._toggle_drawer(BOOKMARKS), "flat")
        right.addWidget(self.tags_button)
        self.volume_button = tool("100%", "sound", lambda: None, "flat")
        self.volume_button.setAccessibleName("播放器音量")
        right.addWidget(self.volume_button)
        self._build_volume()
        self.queue_button = tool(" 播放队列", "queue", lambda: self._toggle_drawer(QUEUE), "flat")
        self.queue_button.setAccessibleName("播放队列")
        right.addWidget(self.queue_button)
        transport.addLayout(right, 1)
        layout.addLayout(transport)
        return frame

    def _skip(self, delta):
        self.segment_end = None
        self._clear_interval()
        self.segment_end = None
        self._seek_to(
            max(0, min(self.player.duration(), self.player.position() + delta)),
            autoplay=self.player.isPlaying(),
        )

    def _build_volume(self) -> None:
        menu = QMenu(self.volume_button)
        box = QWidget()
        layout = QVBoxLayout(box)
        layout.addWidget(label("播放器音量", "section"))
        row = QHBoxLayout()
        self.mute = QPushButton("静音")
        self.mute.clicked.connect(self._toggle_mute)
        row.addWidget(self.mute)
        self.volume = QSlider(Qt.Orientation.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setFixedWidth(155)
        self.volume.setAccessibleName("播放器音量百分比")
        row.addWidget(self.volume)
        layout.addLayout(row)
        self.device_label = label("", "muted")
        layout.addWidget(self.device_label)
        widget = QWidgetAction(menu)
        widget.setDefaultWidget(box)
        menu.addAction(widget)
        menu.aboutToShow.connect(self._refresh_volume)
        self.volume_button.setMenu(menu)
        self.audio.setVolume(float(self.library.preference("volume", "1")))
        self.audio.setMuted(self.library.preference("muted", "0") == "1")
        self.volume.valueChanged.connect(self._set_volume)
        self.audio.volumeChanged.connect(self._refresh_volume)
        self.audio.mutedChanged.connect(self._refresh_volume)
        self._refresh_volume()

    def _set_volume(self, value: int) -> None:
        if value == 0 and self.audio.volume() > 0:
            self.library.set_preference("last_volume", str(max(1, round(self.audio.volume() * 100))))
        self.audio.setMuted(False)
        self.audio.setVolume(value / 100)
        self.library.set_preference("volume", str(self.audio.volume()))
        self.library.set_preference("muted", "0")

    def _toggle_mute(self) -> None:
        if not self.audio.volume():
            self._set_volume(int(self.library.preference("last_volume", "65")))
        else:
            self.audio.setMuted(not self.audio.isMuted())
            self.library.set_preference("muted", str(int(self.audio.isMuted())))

    def _refresh_volume(self, *_args) -> None:
        gain = round(self.audio.volume() * 100)
        muted = self.audio.isMuted() or not gain
        self.mute.setText("恢复" if muted else "静音")
        self.volume_button.setProperty("iconName", "mute" if muted else "sound")
        self.volume_button.setIcon(icon("mute" if muted else "sound", colors(self).ink))
        self.volume_button.setText("静音" if muted else f"{gain}%")
        with QSignalBlocker(self.volume):
            self.volume.setValue(0 if muted else gain)
        self.device_label.setText("系统输出 · " + (self.audio.device().description() or "无可用设备"))

    def _choose_theme(self) -> None:
        self.library.set_preference("theme", self.appearance.currentData())
        self._apply_theme()

    def _apply_theme(self, *_args) -> None:
        theme = self.appearance.currentData()
        dark = theme == "dark" or (
            theme == "system" and QApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
        )
        self.setProperty("night", dark)
        self.theme_btn.setProperty("iconName", "moon" if dark else "sun")
        c = colors(self)
        self.setStyleSheet(stylesheet(c))
        for button in self.findChildren(QPushButton):
            if name := button.property("iconName"):
                size = max(button.iconSize().width(), 18)
                button.setIcon(
                    icon(
                        name,
                        "#ffffff" if button.objectName() in ("primary", "transport", "begin") else c.ink,
                        size,
                    )
                )
        self._refresh_routes()
        self.practice.refresh_theme()
        self.desk.hero.update()
        self.notes.highlighter.rehighlight()
        self.desk.chart.update()
        self.desk.ring.update()
        self.transcript.cards.refresh_icons()
        self.transcript.viewport().update()
        self.full_transcript._render()
        self.focus._render()
        self.seek.update()

    def _set_speed(self, rate: float) -> None:
        with QSignalBlocker(self.speed), QSignalBlocker(self.speed_slider):
            self.speed.setValue(rate)
            self.speed_slider.setValue(round(self.speed.value() * 1000))
        self.player.setPlaybackRate(self.speed.value())

    def _save_speed(self) -> None:
        self.library.set_preference("rate", str(self.speed.value()))

    def _build_study_panel(self) -> QWidget:
        frame, layout = panel("reading")
        layout.setContentsMargins(18, 14, 18, 12)
        layout.setSpacing(8)
        heading = QHBoxLayout()
        heading.setSpacing(5)
        self.tabs = QTabBar()
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        for caption in ("跟读聚焦", "逐句", "全文"):
            self.tabs.addTab(caption)
        self.tabs.currentChanged.connect(self._show_page)
        heading.addWidget(self.tabs)
        heading.addStretch()
        self.show_chinese = QCheckBox("译文")
        self.show_chinese.setToolTip("显示或隐藏机器译文，原声中文始终可以点读")
        self.show_chinese.setChecked(self.library.preference("show_chinese", "1") == "1")
        heading.addWidget(self.show_chinese)
        self.find_button = tool("", "search", self._toggle_search)
        self.find_button.setAccessibleName("搜索字幕")
        self.find_button.setToolTip("搜索字幕")
        heading.addWidget(self.find_button)
        self.text_menu = tool("Aa", "", self._reading_menu, "flat")
        self.text_menu.setToolTip("阅读字号与字幕导出")
        self.text_menu.setAccessibleName("阅读设置")
        self.text_menu.setStyleSheet("font:600 16px Georgia;")
        heading.addWidget(self.text_menu)
        self.expand = tool("", "expand", lambda: self._set_immersive(not self.immersive))
        self.expand.setAccessibleName("专注模式")
        heading.addWidget(self.expand)
        layout.addLayout(heading)
        self.search_line = QWidget()
        search = QHBoxLayout(self.search_line)
        search.setContentsMargins(0, 0, 0, 0)
        self.query = QLineEdit()
        self.query.setPlaceholderText("搜索原文或译文，回车跳转")
        self.query.setClearButtonEnabled(True)
        self.query.textChanged.connect(self._matches)
        self.query.returnPressed.connect(lambda: self._find(1))
        self.matches = []
        self.match = -1
        search.addWidget(self.query, 1)
        self.results = label("", "muted")
        search.addWidget(self.results)
        for name, hint, fn in (
            ("back", "上一处", lambda: self._find(-1)),
            ("forward", "下一处", lambda: self._find(1)),
            ("close", "关闭搜索", self._toggle_search),
        ):
            btn = tool("", name, fn)
            btn.setAccessibleName(hint)
            search.addWidget(btn)
        self.search_line.hide()
        layout.addWidget(self.search_line)
        self.pages = QStackedWidget()
        self.transcript = TranscriptView()
        self.full_transcript = FullTranscriptView()
        self.focus = FocusView(self.transcript)
        focus_page = QWidget()
        reading = QVBoxLayout(focus_page)
        reading.setContentsMargins(8, 6, 8, 6)
        reading.addStretch(1)
        reading.addWidget(self.focus, 12)
        self.focus_actions = QWidget()
        actions = QHBoxLayout(self.focus_actions)
        actions.setContentsMargins(0, 12, 0, 4)
        self.replay = tool("重听本句", "replay", lambda: self._play_segment(self.focus.current_row()), "")
        self.repeat_btn = tool("单句循环", "repeat", self._loop_sentence, "")
        self.repeat_btn.setCheckable(True)
        self.tag = tool("本句标签", "bookmark", lambda: self._bookmark_segment(self.focus.current_row()), "")
        self.train = tool("留白跟读", "headphones", self._begin_training, "primary")
        self.train.setIcon(icon("headphones", "#ffffff"))
        for btn in (self.replay, self.repeat_btn, self.tag, self.train):
            btn.setAccessibleName(btn.text())
            btn.setToolTip(btn.text())
            actions.addWidget(btn)
        reading.addWidget(self.focus_actions, 0, Qt.AlignmentFlag.AlignHCenter)
        reading.addStretch(1)
        self.focus.hide()
        self.focus_actions.hide()
        self.pages.addWidget(focus_page)
        self.subtitle_panel = QStackedWidget()
        empty = label("字幕就绪后会显示在这里", "muted")
        empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.subtitle_panel.addWidget(empty)
        self.subtitle_panel.addWidget(self.transcript)
        self.pages.addWidget(self.subtitle_panel)
        self.pages.addWidget(self.full_transcript)
        self.font_size = max(12, min(23, int(self.library.preference("reading_size", "16"))))
        for view in (self.focus, self.transcript, self.full_transcript):
            view.show_translation = self.show_chinese.isChecked()
            view.set_reading_size(self.font_size)
            view.play_word.connect(self._play_word)
            view.audition_word.connect(self._audition_word)
            view.save_word.connect(self._save_word)
        self.show_chinese.toggled.connect(self._set_chinese_visible)
        self.transcript.play_segment.connect(self._play_segment)
        self.transcript.pause_requested.connect(self._edit_pause)
        self.transcript.bookmark_segment.connect(self._bookmark_segment)
        layout.addWidget(self.pages, 1)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(3)
        self.progress.hide()
        layout.addWidget(self.progress)
        self.interval_row = QWidget()
        interval = QHBoxLayout(self.interval_row)
        interval.setContentsMargins(0, 0, 0, 0)
        self.interval_label = label("", "muted")
        interval.addWidget(self.interval_label)
        self.clear_interval = QPushButton("退出区间")
        self.clear_interval.clicked.connect(self._clear_interval)
        interval.addWidget(self.clear_interval)
        self.interval_row.hide()
        layout.addWidget(self.interval_row)
        foot = QHBoxLayout()
        self.status = ClipLabel("", "status")
        foot.addWidget(self.status, 1)
        self.retry = QPushButton("重试")
        self.retry.clicked.connect(self._retry)
        self.retry.hide()
        foot.addWidget(self.retry)
        self.counter = label("", "minor")
        foot.addWidget(self.counter)
        self.hint = label("", "minor")
        foot.addWidget(self.hint)
        self.bulk_pause_button = tool("整段停顿", "bars", self._open_bulk_pauses)
        self.bulk_pause_button.setAccessibleName("整段停顿")
        self.pause_edit_button = tool("逐词停顿", "", self._toggle_pause_editor)
        self.pause_edit_button.setCheckable(True)
        self.pause_menu = tool("停顿", "bars", self._pause_menu)
        self.pause_export_button = tool("另存 WAV", "save", self._export_pauses, "primary")
        for button in (
            self.bulk_pause_button,
            self.pause_edit_button,
            self.pause_menu,
            self.pause_export_button,
        ):
            foot.addWidget(button)
            button.hide()
        layout.addLayout(foot)
        return frame

    def _pause_menu(self):
        menu = QMenu(self)
        menu.addAction("整段停顿", self._open_bulk_pauses)
        menu.addAction("退出逐词调整" if self.transcript.edit_pauses else "逐词停顿", self._toggle_pause_editor)
        menu.exec(self.pause_menu.mapToGlobal(self.pause_menu.rect().topLeft()))
        menu.deleteLater()

    def _begin_training(self):
        index = self.focus.block_index
        if not self.transcript.transcript.blocks:
            self._notify("请等待字幕就绪")
            return
        self._close_drawer()
        self._show_page(FOCUS)
        self._stop_training()
        self.player.pause()
        dialog = RehearsalDialog(self, self.library, index)
        if dialog.exec():
            self._clear_interval()
            self.rehearsal = dialog.session()
            self.interval_row.show()
            self.clear_interval.setText("结束跟读")
            self.clear_interval.show()
            self.focus_actions.hide()
            self._start_drill()
        dialog.deleteLater()

    def _start_drill(self):
        drill = self.rehearsal
        blocks = self.transcript.transcript.blocks
        if not 0 <= drill.index < len(blocks):
            self._stop_training()
            return
        cue = self.timeline.segments[blocks[drill.index].primary]
        self.interval_label.setText(drill.caption())
        self.segment_end = cue.end_ms
        self._seek_to(cue.start_ms, autoplay=True)

    def _wait_drill(self):
        drill = self.rehearsal
        if not drill or drill.deadline is not None:
            return
        row = self.transcript.transcript.blocks[drill.index].primary
        cue = self.timeline.segments[row]
        self.segment_end = None
        self.player.pause()
        drill.wait_for_response(cue.end_ms - cue.start_ms, self.player.playbackRate())
        self.player.setPosition(max(cue.start_ms, cue.end_ms - 25))
        self.play_button.setToolTip("跳过本次留白")

    def _next_drill(self):
        if self.rehearsal.next(len(self.transcript.transcript.blocks)):
            self._start_drill()
        else:
            self._stop_training()
            self._notify("本轮跟读完成")

    def _stop_training(self):
        if self.rehearsal is None:
            return
        self.rehearsal = None
        self.segment_end = None
        self.player.pause()
        self.play_button.setToolTip("播放")
        self.interval_row.hide()
        self.clear_interval.setText("退出区间")
        self.focus_actions.setVisible(bool(self.timeline.segments))

    def _loop_sentence(self):
        if not self.repeat_btn.isChecked():
            self._clear_interval()
            return
        row = self.focus.current_row()
        if row < 0:
            self.repeat_btn.setChecked(False)
            return
        self.segment_end = None
        block = self.transcript.transcript.blocks[self.transcript.item_for_row[row]]
        start = self.timeline.segments[row].start_ms
        end = self.timeline.segments[block.spoken[-1] if block.spoken else row].end_ms
        self.interval = PlayInterval(start, end, True, True)
        self._update_interval()
        self._seek_to(start, autoplay=True)

    def _toggle_search(self):
        self._close_drawer()
        if self.stack.currentIndex() == 0:
            if self.desk.search.isVisible():
                self.desk.search.setFocus()
            return
        if self.search_line.isHidden():
            self.search_line.show()
            self.query.setFocus()
            self.query.selectAll()
        else:
            self.search_line.hide()
            self.query.clear()
            self.pages.setFocus()

    def _matches(self):
        query = self.query.text().casefold().strip()
        for view in (self.focus, self.transcript, self.full_transcript):
            view.set_query(query)
        translations = self.transcript.translations
        self.matches = (
            [
                i
                for i, s in enumerate(self.timeline.segments)
                if query in s.text.casefold() or (i < len(translations) and query in translations[i].casefold())
            ]
            if query
            else []
        )
        self.match = -1
        self.results.setText(f"{len(self.matches)} 句" if query else "")

    def _find(self, direction):
        if not self.matches:
            return
        self.match = (
            (self.match + direction) % len(self.matches)
            if self.match >= 0
            else (0 if direction > 0 else len(self.matches) - 1)
        )
        self.results.setText(f"{self.match + 1} / {len(self.matches)}")
        row = self.matches[self.match]
        self.player.pause()
        self._clear_interval()
        self.segment_end = None
        self._seek_to(self.timeline.segments[row].start_ms, autoplay=False)
        if self.pages.currentIndex() == SUBTITLES:
            self.transcript.reveal_row(row)
        elif self.pages.currentIndex() == FULL_TEXT:
            self.full_transcript.reveal_row(row)

    def _reading_menu(self):
        menu = QMenu(self)
        box = QWidget()
        line = QHBoxLayout(box)
        line.addWidget(label("正文字号", "muted"))
        size = QSlider(Qt.Orientation.Horizontal)
        size.setFixedWidth(115)
        size.setRange(12, 23)
        size.setValue(self.font_size)
        amount = label(str(self.font_size), "muted")
        line.addWidget(size)
        line.addWidget(amount)
        size.valueChanged.connect(lambda n: amount.setText(str(n)))
        size.valueChanged.connect(self._set_size)
        action = QWidgetAction(menu)
        action.setDefaultWidget(box)
        menu.addAction(action)
        menu.addAction("恢复默认字号", lambda: self._set_size(16))
        menu.addSeparator()
        menu.addAction("导出双语字幕  ·  SRT", lambda: self._export_text("srt"))
        menu.addAction("导出双语讲义  ·  TXT", lambda: self._export_text("txt"))
        menu.exec(self.text_menu.mapToGlobal(self.text_menu.rect().bottomLeft()))
        menu.deleteLater()

    def _set_size(self, size):
        self.font_size = size
        for view in (self.focus, self.full_transcript, self.transcript):
            view.set_reading_size(size)
        self.library.set_preference("reading_size", str(size))

    def _export_text(self, kind):
        if not self.timeline.segments:
            self._notify("请等待字幕就绪")
            return
        target, _ = QFileDialog.getSaveFileName(
            self, "导出双语字幕", str(self.media_path.with_suffix("." + kind)), f"{kind.upper()} (*.{kind})"
        )
        if target:
            if Path(target).resolve() == self.media_path:
                self._notify("请选择与原媒体不同的文件名")
                return
            try:
                Path(target).write_text(
                    bilingual_text(self.timeline.segments, self.transcript.translations, kind),
                    encoding="utf-8-sig",
                )
                self._notify("已导出双语字幕")
            except OSError as exc:
                self._notify(str(exc))

    def _list_panel(self) -> tuple[QWidget, QVBoxLayout, QListWidget]:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        items = QListWidget()
        items.setWordWrap(True)
        items.setTextElideMode(Qt.TextElideMode.ElideRight)
        layout.addWidget(items, 1)
        return page, layout, items

    def _build_book(self) -> QWidget:
        page, layout, self.book = self._list_panel()
        self.book_query = QLineEdit()
        self.book_query.setPlaceholderText("查找单词、例句或出处")
        self.book_query.setClearButtonEnabled(True)
        self.book_query.textChanged.connect(self._filter_book)
        layout.insertWidget(0, self.book_query)
        self.book_hint = label("", "muted")
        layout.insertWidget(1, self.book_hint)
        self.book.itemDoubleClicked.connect(lambda _: self._play_saved())
        self.book.currentRowChanged.connect(self._select_book_row)
        controls = QHBoxLayout()
        self.replay_saved = action("播放词出处", "play")
        self.replay_saved.clicked.connect(self._play_saved)
        self.remove_saved = QPushButton("移除")
        self.remove_saved.clicked.connect(self._remove_saved)
        self.cards_button = tool("复习", "book", self._review_words, "primary")
        controls.addWidget(self.cards_button)
        controls.addWidget(self.replay_saved)
        controls.addWidget(self.remove_saved)
        controls.addStretch()
        layout.addLayout(controls)
        return page

    def _filter_book(self):
        query = self.book_query.text().strip().casefold()
        count = 0
        for row, entry in enumerate(self.entries):
            visible = query in f"{entry.word} {entry.context} {entry.media_title}".casefold()
            self.book.item(row).setHidden(not visible)
            count += int(visible)
        if self.book.currentItem() and self.book.currentItem().isHidden():
            self.book.setCurrentRow(-1)
        self.cards_button.setEnabled(bool(count))
        self.book_hint.setText(f"{count} 个词" if self.entries else "在字幕上右键点词，即可加入生词本。")

    def _review_words(self):
        from .flashcards import ReviewDialog

        entries = [e for i, e in enumerate(self.entries) if not self.book.item(i).isHidden()]
        dialog = ReviewDialog(self, self.library, entries)
        self._stop_training()
        self.player.pause()
        dialog.play_source.connect(self._review_source)
        dialog.exec()
        self.review_target = None
        self.player.pause()
        dialog.deleteLater()

    def _review_source(self, entry):
        path = Path(entry.media_path)
        if not path.is_file():
            self._notify("原文件已移动，无法播放")
            return
        if self.media_path != path:
            self.open_media(path)
        if not self.timeline.segments:
            self.review_target = entry
            return
        row, column = self.timeline.locate(entry.position_ms)
        if column >= 0:
            self._audition_word(row, column)
        elif row >= 0:
            self._play_segment(row)

    def _build_bookmarks(self) -> QWidget:
        page, layout, self.bookmark_list = self._list_panel()
        self.mark_hint = label("在时间轴上右键标记两处，即可选择 A–B 区间。", "muted")
        self.mark_hint.setWordWrap(True)
        layout.insertWidget(0, self.mark_hint)
        self.bookmark_list.itemDoubleClicked.connect(lambda _: self._jump_to_bookmark())
        controls = QHBoxLayout()
        self.jump_bookmark = action("播放书签", "play")
        self.jump_bookmark.clicked.connect(self._jump_to_bookmark)
        self.remove_bookmark = QPushButton("移除")
        self.remove_bookmark.clicked.connect(self._remove_selected_bookmark)
        self.rename_bookmark = QPushButton("编辑标签")
        self.rename_bookmark.clicked.connect(self._rename_selected_bookmark)
        self.mark_here = QPushButton("标记当前位置")
        self.mark_here.clicked.connect(lambda: self._bookmark_at(self.player.position()))
        layout.addWidget(self.mark_here)
        controls.addWidget(self.jump_bookmark)
        controls.addWidget(self.rename_bookmark)
        controls.addWidget(self.remove_bookmark)
        controls.addStretch()
        layout.addLayout(controls)
        interval_row = QHBoxLayout()
        self.start_mark = Picker()
        self.end_mark = Picker()
        for caption, combo in (("A 起点", self.start_mark), ("B 终点", self.end_mark)):
            combo.setAccessibleName(caption + "书签")
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(5)
            combo.currentIndexChanged.connect(self._select_interval)
            interval_row.addWidget(label(caption, "muted"))
            interval_row.addWidget(combo, 1)
        layout.addLayout(interval_row)
        interval_buttons = QHBoxLayout()
        self.play_region = QPushButton("区间播一次")
        self.play_region.clicked.connect(lambda: self._play_interval(repeat=False))
        self.loop_region = QPushButton("区间循环")
        self.loop_region.clicked.connect(lambda: self._play_interval(repeat=True))
        interval_buttons.addWidget(self.play_region)
        interval_buttons.addWidget(self.loop_region)
        interval_buttons.addStretch()
        layout.addLayout(interval_buttons)
        self.bookmark_list.currentRowChanged.connect(self._select_bookmark)
        return page

    def _build_playlist(self) -> QWidget:
        self.playlists = PlaylistPanel(self.library)
        self.playlists.add_media.connect(self._add_media_to_list)
        self.playlists.play_media.connect(self._play_list_media)

        self.playlists.message.connect(self._notify)
        return self.playlists

    def _shortcuts(self) -> None:
        for binding in self.key_bindings:
            binding.setEnabled(False)
            binding.deleteLater()
        actions = {
            "import": self.choose_media,
            "search": self._toggle_search,
            "practice": self._practice,
            "notes": self._toggle_notes,
            "rehearse": self._begin_training,
            "immersive": lambda: (
                self._set_immersive(not self.immersive) if self.stack.currentIndex() == 1 else None
            ),
            "bookmarks": lambda: self._show_page(BOOKMARKS),
            "speech": self._open_speech,
            "word": self._audition_current_word,
            "pauses": self._toggle_pause_editor,
            "bulk_pauses": self._open_bulk_pauses,
            "play": self.toggle_play,
            "previous": lambda: self._navigate(-1),
            "next": lambda: self._navigate(1),
        }
        self.key_bindings = [shortcut(self, self.library, name, handler) for name, handler in actions.items()]
        self._guard_shortcuts()
        gesture = mouse_parts(word_mouse(self.library))
        single = self.library.preference("word_click_default", "jump") == "word"
        for view in (self.transcript, self.focus, self.full_transcript):
            view.word_click_gesture = gesture
            view.single_word_click = single
        key = shortcut_caption(self.library, "speech")
        self.speech_button.setToolTip(f"文字转语音（{key}）" if key else "文字转语音")
        self._refresh_hint()

    def _open_shortcut_settings(self) -> None:
        if ShortcutDialog(self, self.library).exec() == QDialog.DialogCode.Accepted:
            self._shortcuts()

    def _sync_pause_controls(self) -> None:
        edit = self.transcript.edit_pauses
        self.pause_edit_button.setChecked(edit)
        self.pause_edit_button.setVisible(self.pause_source)
        self.bulk_pause_button.setVisible(self.pause_source)
        count = len(self.pause_draft.edits) if self.pause_draft else 0
        self.pause_export_button.setText(f"另存 WAV · {count}" if count else "另存 WAV")
        self.pause_export_button.setVisible(self.pause_source and bool(count))
        self.pause_export_button.setToolTip(f"另存 WAV，共 {count} 处调整")
        self._fit_reading()

    def _prepare_pause_draft(self) -> bool:
        if not self.pause_source or self.media_path is None:
            self._notify("请打开「文字转语音」生成的 WAV。")
            return False
        try:
            self.pause_draft = (
                self.pause_drafts.get(self.media_path) or self.pause_draft or PauseDraft(self.media_path)
            )
        except (OSError, ValueError, wave.Error) as exc:
            self._sync_pause_controls()
            self._notify(str(exc))
            return False
        return True

    def _open_bulk_pauses(self) -> None:
        if not self._prepare_pause_draft():
            return
        self._stop_training()
        self.player.pause()
        draft = self.pause_draft
        dialog = BulkPauseDialog(self, draft, self.audio, self.player.position(), self.player.playbackRate())
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.pause_drafts[draft.path] = draft
            self.transcript.edit_pauses = False
            self._show_page(SUBTITLES)
            self._sync_pause_controls()
            self._notify("整段停顿已应用，可以另存 WAV")

    def _toggle_pause_editor(self) -> None:
        if not self.pause_source or self.media_path is None:
            self._notify("请打开「文字转语音」生成的 WAV。")
            return
        if self.transcript.edit_pauses and self.pages.currentIndex() == SUBTITLES:
            self.transcript.edit_pauses = False
        else:
            if not self._prepare_pause_draft():
                return
            self._stop_training()
            self.player.pause()
            self.transcript.edit_pauses = True
            self._show_page(SUBTITLES)
        self._sync_pause_controls()
        self._refresh_hint()

    def _edit_pause(self, row: int, column: int) -> None:
        draft = self.pause_draft
        if draft is None:
            return
        try:
            pause = draft.pause_after((row, column))
        except (OSError, ValueError, wave.Error) as exc:
            self._notify(str(exc))
            return
        self.player.pause()
        dialog = PauseDialog(self, draft, pause, self.audio)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            draft.set_pause(pause, dialog.gap.value())
            if draft.edits:
                self.pause_drafts[draft.path] = draft
            else:
                self.pause_drafts.pop(draft.path, None)
            self._sync_pause_controls()

    def _export_pauses(self) -> None:
        draft = self.pause_draft
        if draft is None or not draft.edits:
            return
        output, _ = QFileDialog.getSaveFileName(
            self,
            "另存调整后的音频",
            str(draft.path.with_stem(draft.path.stem + " - 停顿调整")),
            "WAV 音频 (*.wav)",
        )
        if not output:
            return
        destination = Path(output)
        if destination.suffix.lower() != ".wav":
            destination = destination.with_suffix(".wav")
        try:
            draft.export(destination)
            if translations := self.transcript.translations:
                self.library.save_translation(media_fingerprint(destination), translations)
        except (OSError, ValueError, wave.Error, sqlite3.Error) as exc:
            self._notify(str(exc))
            return
        self.pause_drafts.pop(draft.path, None)
        self.open_media(destination)
        self._show_page(SUBTITLES)
        self._notify("已另存音频与逐词时间戳")

    def choose_media(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "导入音频或视频", "", MEDIA_FILTER)
        self.import_media([Path(path) for path in paths])

    def _open_speech(self) -> None:
        self._stop_training()
        self.player.pause()
        dialog = SpeechDialog(self, self.library)
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.output is None:
            return
        if dialog.add_to_playlist.isChecked():
            playlist_id = self.playlists.selected_id
            self.library.add_to_playlist(playlist_id, [dialog.output])
        else:
            playlist_id = None
        self.open_media(dialog.output, playlist_id=playlist_id)
        self._notify(f"已生成 {dialog.output.name}")

    def import_media(self, paths: list[Path], *, autoplay: bool = False) -> None:
        paths = [path.resolve() for path in paths if path.is_file()]
        if paths:
            playlist_id = self.playlists.selected_id
            self.library.add_to_playlist(playlist_id, paths)
            self.open_media(paths[0], start_at=0 if autoplay else None, playlist_id=playlist_id)

    def _add_media_to_list(self, playlist_id: int) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "添加到播放列表", "", MEDIA_FILTER)
        if paths:
            self.library.add_to_playlist(playlist_id, [Path(path).resolve() for path in paths])
            self.playlists.refresh_items()

    def _play_list_media(self, path: Path, playlist_id: int) -> None:
        self.open_media(path, start_at=0, playlist_id=playlist_id)

    def open_media(
        self,
        path: Path,
        *,
        start_at: int | None = None,
        playlist_id: int | None = None,
    ) -> None:
        path = path.resolve()
        if not path.is_file():
            self._notify("找不到音频或视频文件。")
            return
        self._stop_training()
        self._checkpoint()
        self.journal.playing(False)
        self.review_target = None
        self.practice_pending = False
        self.revision += 1
        self.transcript.edit_pauses = False
        self.pause_source = False
        self.pause_draft = self.pause_drafts.get(path)
        self._sync_pause_controls()
        self.media_path = path
        self.notes.load("", path)
        self.video_column.hide()
        self._listen()
        self.query.clear()
        self.search_line.hide()
        self.playback_playlist_id = playlist_id
        self.fingerprint = ""
        self.translating = self.transcript_cached = False
        if self.worker:
            self.worker.requestInterruption()
        self.segment_end = None
        self._clear_interval()
        self.advance_at_end = False
        self._load_segments([])
        self.playlists.set_playing(path, playlist_id)
        self._refresh_bookmarks()
        self._close_drawer()
        self.retry.hide()
        self.title.setText(path.stem)
        self.title.setToolTip(str(path))
        self.media_meta.setText(path.suffix.lstrip(".").upper())
        self.waveform_key = None
        self.seek.set_waveform(())
        if self.waveform_job is not None:
            self.waveform_job.requestInterruption()
        self.pending_seek = None
        self.player.setSource(QUrl())
        if start_at is not None:
            self.pending_seek = (start_at, True)
        self.player.setSource(QUrl.fromLocalFile(str(path)))
        self._status("检查本地字幕…", busy=True)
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
        self.worker.script_ready.connect(self._speech_script_ready)
        self.worker.failed.connect(self._recognition_error)
        self.worker.translating.connect(self._translation_started)
        self.worker.translation_ready.connect(self._translation_ready)
        self.worker.translation_failed.connect(self._translation_error)
        self.worker.finished.connect(self._job_finished)
        self.worker.start()

    def _is_current_job(self) -> bool:
        worker = self.sender()
        return (
            isinstance(worker, RecognitionJob)
            and worker is self.worker
            and worker.revision == self.revision
            and not self.closing
        )

    def _identified(self, fingerprint: str) -> None:
        if self._is_current_job():
            self.fingerprint = fingerprint
            self.notes.load(fingerprint, self.media_path)
            self._refresh_bookmarks()

    def _phase(self, phase: str) -> None:
        if self._is_current_job():
            self._status(
                {
                    "checking_cache": "检查本地字幕…",
                    "aligning_script": "正在校准旧版朗读音频的逐词时间…",
                    "analyzing_audio": "分析语音停顿…",
                    "loading_model": "加载内置语音模型…",
                    "transcribing": "正在本地识别语音…",
                }.get(phase, "正在处理字幕…"),
                busy=True,
            )

    def _progress(self, value: int) -> None:
        if self._is_current_job():
            self.progress.setRange(0, 100)
            self.progress.setValue(value)
            task = "正在本地翻译中文" if self.translating else "正在本地识别语音"
            self.status.setText(f"{task} · {value}%")

    def _recognized(self, segments, cached: bool) -> None:
        if self._is_current_job():
            self.transcript_cached = cached
            self._load_segments(segments)
            if segments:
                self._status("已从本地缓存加载" if cached else "识别完成，字幕已保存")
            else:
                self._status("未识别到语音 · 已保存结果")

    def _translation_started(self) -> None:
        if self._is_current_job():
            self.translating = True
            self._status("原文字幕已就绪 · 正在本地翻译中文…", busy=True)

    def _speech_script_ready(self, segments) -> None:
        if self._is_current_job():
            self._load_segments(segments, source_text=True)
            self.pause_source = bool(segments)
            self._sync_pause_controls()
            self._status("已从朗读音频加载原文")

    def _translation_ready(self, translations: list[str], cached: bool) -> None:
        if self._is_current_job():
            self.translating = False
            if not self.full_transcript.source_text:
                original = self.timeline.segments
                corrected = correct_spoken_glosses(original, translations)
                if corrected != original:
                    views = (self.transcript, self.full_transcript)
                    scroll = [view.verticalScrollBar().value() for view in views]
                    self._load_segments(corrected)
                    for view, position in zip(views, scroll):
                        view.verticalScrollBar().setValue(position)
            self.transcript.set_translations(translations)
            self.full_transcript.set_translations(translations)
            self.focus.set_translations(translations)
            self._matches()
            if self.stack.currentIndex() == 2:
                self.practice.set_translations(translations)
            self._status("已从本地缓存加载双语字幕" if self.transcript_cached and cached else "双语字幕已保存")

    def _translation_error(self, message: str) -> None:
        if self._is_current_job():
            self.translating = False
            self._status("中文翻译失败，原文字幕仍可使用 · " + message, error=True)
            self.retry.show()

    def _set_chinese_visible(self, visible: bool) -> None:
        self.transcript.set_translation_visible(visible)
        self.full_transcript.set_translation_visible(visible)
        self.focus.set_translation_visible(visible)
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
        self.status.setToolTip(message)
        self.progress.setVisible(busy)
        if busy:
            self.progress.setRange(0, 0)

    def _retry(self) -> None:
        if self.media_path is not None:
            self.open_media(self.media_path, playlist_id=self.playback_playlist_id)

    def _load_segments(self, segments, *, source_text: bool = False) -> None:
        self.word_to_repeat = None
        self.timeline = Timeline(segments)
        self.transcript.replace(segments, source_text=source_text)
        self.full_transcript.replace(segments, source_text=source_text)
        self.focus.replace(segments, source_text=source_text)
        self.focus_actions.setVisible(bool(segments))
        self.counter.setText(f"{len(segments)} 句" if segments else "")
        self._matches()
        self.focus.setVisible(self.media_path is not None or bool(segments))
        self.subtitle_panel.setCurrentIndex(int(bool(segments)))
        self._refresh_hint()
        if self.stack.currentIndex() == 2 and segments:
            self.practice.load(segments, self.fingerprint, self.practice.row)
        self._tick()
        if segments and self.review_target is not None:
            entry, self.review_target = self.review_target, None
            self._review_source(entry)
        if segments and self.practice_pending:
            self.practice_pending = False
            self._practice()

    def _duration(self, ms: int) -> None:
        self.seek.setRange(0, ms)
        self.total.setText(clock(ms))
        self._request_waveform()
        self.mark_here.setEnabled(ms > 0 and bool(self.fingerprint))
        self._select_interval()

    def _media_status(self, status: QMediaPlayer.MediaStatus) -> None:
        if status == QMediaPlayer.MediaStatus.LoadedMedia:
            self._sync_audio_output()
            if self.player.activeAudioTrack() < 0 and self.player.audioTracks():
                self.player.setActiveAudioTrack(0)
            self._request_waveform()
        self._apply_pending_seek()
        if status == QMediaPlayer.MediaStatus.EndOfMedia:
            if self.rehearsal:
                self._wait_drill()
                return
            interval = self.interval
            if interval is not None:
                QTimer.singleShot(
                    0, self, lambda: self._finish_interval() if self.interval is interval else None
                )
            elif self.advance_at_end:
                self.advance_at_end = False
                revision = self.revision
                QTimer.singleShot(
                    0, self, lambda: self._play_next_item() if revision == self.revision else None
                )

    def _request_waveform(self) -> None:
        duration, track = self.player.duration(), self.player.activeAudioTrack()
        key = None
        if (
            self.media_path
            and duration > 0
            and track >= 0
            and self.player.source() == QUrl.fromLocalFile(str(self.media_path))
        ):
            try:
                stamp = self.media_path.stat()
            except OSError:
                pass
            else:
                key = (self.media_path, stamp.st_size, stamp.st_mtime_ns, track, duration)
        if key == self.waveform_key:
            return
        self.waveform_key = key
        self.seek.set_waveform(())
        if self.waveform_job is not None:
            self.waveform_job.requestInterruption()
        else:
            self._start_waveform()

    def _start_waveform(self) -> None:
        key = self.waveform_key
        if self.closing or key is None:
            return
        if key in self.waveform_cache:
            self.waveform_cache.move_to_end(key)
            self.seek.set_waveform(self.waveform_cache[key])
            return
        self.waveform_job = WaveformJob(key, self)
        self.waveform_job.ready.connect(self._waveform_ready)
        self.waveform_job.finished.connect(self._waveform_finished)
        self.waveform_job.start()

    def _waveform_ready(self, key, levels: tuple[float, ...]) -> None:
        self.waveform_cache[key] = levels
        self.waveform_cache.move_to_end(key)
        if len(self.waveform_cache) > 6:
            self.waveform_cache.popitem(last=False)
        if key == self.waveform_key:
            self.seek.set_waveform(levels)

    def _waveform_finished(self) -> None:
        job = self.waveform_job
        self.waveform_job = None
        job.deleteLater()
        if self.closing:
            self.close()
        elif job.key != self.waveform_key or job.key not in self.waveform_cache:
            self._start_waveform()

    def _play_error(self, _code, message: str) -> None:
        self._stop_training()
        self.pending_seek = None
        self._notify("无法播放 · " + message)

    def _sync_audio_output(self) -> None:
        endpoint = QMediaDevices.defaultAudioOutput()
        if endpoint != self.audio.device():
            self.audio.setDevice(endpoint)
            LOGGER.info("Playback audio endpoint: %s", endpoint.description() or "(unavailable)")

    def _update_media_layout(self, *_event) -> None:
        self.video.setVisible(self.player.hasVideo())
        self.video_column.setVisible(self.player.hasVideo())
        self.notes.show()
        self._refresh_routes()
        self._fit()
        QTimer.singleShot(0, self, self._fit_reading)

    def _play_state(self, state: QMediaPlayer.PlaybackState) -> None:
        playing = state == QMediaPlayer.PlaybackState.PlayingState
        self.journal.playing(playing)
        if not playing and self.stack.currentIndex() == 0 and self.media_path and not self.closing:
            self._checkpoint()
            self._refresh_desk()
        self.video.playing = playing
        self.video.update()
        self.play_button.setIcon(icon("pause" if playing else "play", "#ffffff"))
        self.play_button.setAccessibleName("暂停" if playing else "播放")
        self.play_button.setToolTip("暂停" if playing else "播放")
        self.play_button.setProperty("iconName", "pause" if playing else "play")

    def _tick(self) -> None:
        position = self.player.position()
        if self.rehearsal:
            if self.rehearsal.deadline is not None:
                if monotonic() >= self.rehearsal.deadline:
                    self._next_drill()
                else:
                    self.interval_label.setText(self.rehearsal.caption())
                return
            if self.segment_end is not None and self.pending_seek is None and position >= self.segment_end:
                self._wait_drill()
                return
        if (
            self.interval is not None
            and self.pending_seek is None
            and self.player.isPlaying()
            and position >= self.interval.end_ms
        ):
            self._finish_interval()
            position = self.player.position()
        if self.segment_end is not None and self.pending_seek is None and position >= self.segment_end:
            self.segment_end = None
            self.player.pause()
        self._update_position(position)

    def _update_position(self, position: int) -> None:
        if not self.seek.isSliderDown():
            self.seek.setValue(position)
            self.elapsed.setText(clock(position))
        row, word = self.timeline.locate(position)
        self.transcript.highlight(row, word, follow=self.pages.currentIndex() == SUBTITLES)
        self.focus.highlight(row, word, follow=self.pages.currentIndex() == FOCUS)
        self.full_transcript.highlight(row, word, follow=self.pages.currentIndex() == FULL_TEXT)

    def _apply_pending_seek(self, *_event) -> None:
        if self.pending_seek is None or self.player.mediaStatus() not in LOADED:
            return
        position, autoplay = self.pending_seek
        if not self.player.isSeekable():
            if position == 0 and autoplay:
                self.pending_seek = None
                self.advance_at_end = self.segment_end is None and self.interval is None
                self._start_playback()
            return
        self.pending_seek = None
        self.player.setPosition(position)
        self.advance_at_end = autoplay and self.segment_end is None and self.interval is None
        if autoplay:
            self._start_playback()
        self._update_position(self.player.position())

    def _seek_to(self, position: int, *, autoplay: bool) -> None:
        self.pending_seek = (position, autoplay)
        self._apply_pending_seek()

    def _scrub_seek(self) -> None:
        self._stop_training()
        self.segment_end = None
        position = self.seek.sliderPosition()
        if self.interval and not (self.interval.start_ms <= position < self.interval.end_ms):
            self._clear_interval()
        self._seek_to(position, autoplay=self.player.isPlaying())

    def toggle_play(self) -> None:
        if self.stack.currentIndex() == 2 and not self.player.isPlaying() and self.segment_end is None:
            self.practice.replay()
            return
        if self.rehearsal is not None:
            if self.rehearsal.deadline is not None:
                self._next_drill()
            elif self.player.isPlaying():
                self.player.pause()
            else:
                self._start_playback()
            return
        if self.media_path is None:
            self.choose_media()
        elif self.player.isPlaying():
            self.advance_at_end = False
            self.player.pause()
        else:
            self.advance_at_end = self.segment_end is None and self.interval is None
            self._start_playback()

    def _start_playback(self) -> None:
        self._sync_audio_output()
        if self.player.hasAudio() and self.audio.device().isNull():
            self._notify("Windows 未检测到音频输出设备")
        self.player.play()

    def _play_segment(self, row: int) -> None:
        if not 0 <= row < len(self.timeline.segments):
            return
        self._clear_interval()
        segment = self.timeline.segments[row]
        item = self.transcript.item_for_row[row]
        block = self.transcript.transcript.blocks[item]
        self.segment_end = (
            self.timeline.segments[block.spoken[-1]].end_ms
            if block.spoken and self.stack.currentIndex() != 2
            else segment.end_ms
        )
        self._seek_to(segment.start_ms, autoplay=True)

    def _play_word(self, row: int, column: int) -> None:
        self.word_to_repeat = (row, column)
        self._clear_interval()
        self.segment_end = None
        self._seek_to(self.timeline.segments[row].words[column].start_ms, autoplay=True)

    def _audition_word(self, row: int, column: int) -> None:
        word = self.timeline.segments[row].words[column]
        self._clear_interval()
        self.segment_end = word.end_ms
        self.word_to_repeat = (row, column)
        self._seek_to(word.start_ms, autoplay=True)

    def _audition_current_word(self) -> None:
        page = self.pages.currentIndex()
        address = None
        if page == SUBTITLES:
            if self.transcript.viewport().underMouse() and self.transcript.hovered_word[1] >= 0:
                address = self.transcript.hovered_word
        elif page in (FOCUS, FULL_TEXT):
            view = self.focus if page == FOCUS else self.full_transcript
            if view.viewport().underMouse():
                address = view._word_address(view.anchorAt(view.viewport().mapFromGlobal(QCursor.pos())))
        if address is None:
            row, column = self.timeline.locate(self.player.position())
            address = (row, column) if column >= 0 else self.word_to_repeat
        if address is not None:
            self._audition_word(*address)
        else:
            self._notify("先把鼠标移到字幕单词上，或点击一个单词。")

    def _navigate(self, direction: int) -> None:
        if self.stack.currentIndex() == 2:
            (self.practice.previous if direction < 0 else self.practice.next).click()
            return
        blocks = self.transcript.transcript.blocks
        if blocks:
            current = self.transcript.item_for_row.get(self.transcript.current_row, -1)
            self._play_segment(blocks[max(0, min(len(blocks) - 1, current + direction))].primary)

    def _notify(self, message: str) -> None:
        self.toast.setText(
            self.fontMetrics().elidedText(message, Qt.TextElideMode.ElideRight, self.width() - 90)
        )
        self.toast.adjustSize()
        self.toast.move(
            (self.width() - self.toast.width()) // 2,
            self.height() - (65 if self.footer.isHidden() else self.footer.height() + 52),
        )
        self.toast.show()
        self.toast.raise_()
        self.toast_timer.start()

    def _save_word(self, row: int, column: int) -> None:
        segment = self.timeline.segments[row]
        word = segment.words[column]
        spelling = vocabulary_word(word.text)
        if not spelling or self.media_path is None:
            return
        try:
            saved = self.library.save_word(
                VocabularyEntry(
                    spelling,
                    segment.text,
                    str(self.media_path),
                    self.media_path.stem,
                    word.start_ms,
                )
            )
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
        self.full_transcript.set_saved_words(self.transcript.saved_words)
        self.focus.set_saved_words(self.transcript.saved_words)
        for entry in self.entries:
            item = QListWidgetItem(
                f"{entry.word}\n{entry.context}\n{entry.media_title}  ·  {clock(entry.position_ms)}"
            )
            item.setToolTip(entry.context)
            self.book.addItem(item)
        self._select_book_row(self.book.currentRow())
        self._filter_book()
        if self.stack.currentIndex() == 0:
            self.desk.review_button.setText(f"生词本   ·   {len(self.entries)} 词")
        self._refresh_hint()

    def _select_book_row(self, row: int) -> None:
        self.replay_saved.setEnabled(row >= 0 and not self.entries[row].demo)
        self.remove_saved.setEnabled(row >= 0)

    def _sync_queue(self) -> None:
        list_id = self.playback_playlist_id if self.media_path else self.playlists.selected_id
        self.queue.sync(list_id, self.media_path, self.playlists.lists)
        self.list_links.clear()
        for i, entry in enumerate(self.playlists.lists):
            tint = ("#339c8e", "#cc8b51", "#8386c2", "#7d9d65")[i % 4]
            link = QListWidgetItem(icon("folder", tint, 17), " " + entry.name)
            link.setToolTip(" · ".join(filter(None, [entry.category, entry.name])))
            link.setData(Qt.ItemDataRole.UserRole, entry.id)
            self.list_links.addItem(link)
            if entry.id == self.playlists.selected_id:
                self.list_links.setCurrentItem(link)
        if self.stack.currentIndex() == 0:
            self._refresh_desk()

    def _close_drawer(self) -> None:
        self.shade.hide()
        self.drawer.hide()
        self._refresh_routes()

    def _toggle_drawer(self, page: int) -> None:
        if self.drawer.isVisible() and self.drawer_pages.currentIndex() == page - BOOKMARKS:
            self._close_drawer()
        else:
            self._show_page(page)

    def _show_page(self, page: int) -> None:
        if page >= BOOKMARKS:
            if page in (QUEUE, PLAYLIST):
                self._checkpoint()
                rows = self.queue.items if page == QUEUE else self.playlists.items
                rows.load_history(self.library)
                if page == QUEUE:
                    self.queue._render(self.media_path)
                else:
                    self.playlists._render_items(self.playlists._selected_path())
            names = ("本文件标签", "生词本", "播放队列", "播放列表管理")
            self.drawer_title.setText(names[page - BOOKMARKS])
            self.drawer_pages.setCurrentIndex(page - BOOKMARKS)
            self.drawer.setFixedWidth(490 if page == PLAYLIST else 390)
            self.shade.show()
            self.drawer.show()
            self._position_drawer()
            self._refresh_routes()
            return
        if self.media_path and self.stack.currentIndex() != 1:
            self._listen()
        with QSignalBlocker(self.tabs):
            self.tabs.setCurrentIndex(page)
        self.pages.setCurrentIndex(page)
        if page == FULL_TEXT:
            self.full_transcript.scroll_to_active()
        self._refresh_hint()

    def _refresh_hint(self) -> None:
        if not self.timeline.segments:
            hint = ""
        elif self.transcript.edit_pauses and self.pages.currentIndex() == SUBTITLES:
            hint = "点击单词调整它后面的停顿"
        else:
            hint = "左键点读   ·   右键收词"
        self.hint.setText(hint)

    def _play_saved(self) -> None:
        if self.book.currentRow() < 0:
            return
        self._play_entry(self.entries[self.book.currentRow()])

    def _play_entry(self, entry):
        self._close_drawer()
        if entry.demo:
            return
        path = Path(entry.media_path)
        if self.media_path == path:
            self.segment_end = None
            self._clear_interval()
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
            self._notify("请等待文件读取完成")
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
        selected_start = self.start_mark.currentData()
        selected_end = self.end_mark.currentData()
        if selected_end == selected_start:
            selected_end = None
        self.bookmarks = self.library.bookmarks(self.fingerprint) if self.fingerprint else []
        self.bookmark_list.clear()
        self.mark_hint.setVisible(len(self.bookmarks) < 2)
        for mark in self.bookmarks:
            prefix = f"〔{mark.category}〕" if mark.category else ""
            item = QListWidgetItem(f"{clock(mark.position_ms)}   {prefix}{mark.title}")
            item.setToolTip(mark.title)
            self.bookmark_list.addItem(item)
        self.seek.markers = [mark.position_ms for mark in self.bookmarks]
        self.seek.update()
        self.mark_here.setEnabled(bool(self.fingerprint) and self.seek.maximum() > 0)
        self.transcript.bookmark_positions = set(self.seek.markers)
        self.transcript.viewport().update()
        with QSignalBlocker(self.start_mark), QSignalBlocker(self.end_mark):
            for combo, previous, default in (
                (self.start_mark, selected_start, 0),
                (self.end_mark, selected_end, len(self.bookmarks) - 1),
            ):
                combo.clear()
                for mark in self.bookmarks:
                    title = mark.title[:22] + "…" if len(mark.title) > 22 else mark.title
                    combo.addItem(f"{clock(mark.position_ms)}  {title}", mark.position_ms)
                index = combo.findData(previous)
                combo.setCurrentIndex(index if index >= 0 else default)
        if (
            self.interval
            and not self.interval.sentence
            and not {self.interval.start_ms, self.interval.end_ms} <= set(self.seek.markers)
        ):
            self._clear_interval()
        self._select_interval()
        self._select_bookmark(-1)
        self._refresh_hint()

    def _select_bookmark(self, row: int) -> None:
        self.jump_bookmark.setEnabled(row >= 0)
        self.remove_bookmark.setEnabled(row >= 0)
        self.rename_bookmark.setEnabled(row >= 0)

    def _jump_to_bookmark(self) -> None:
        row = self.bookmark_list.currentRow()
        if row >= 0:
            self._close_drawer()
            self.segment_end = None
            self._clear_interval()
            self._seek_to(self.bookmarks[row].position_ms, autoplay=True)
            self._show_page(SUBTITLES)

    def _remove_selected_bookmark(self) -> None:
        row = self.bookmark_list.currentRow()
        if row >= 0:
            self._bookmark_at(self.bookmarks[row].position_ms)

    def _rename_selected_bookmark(self) -> None:
        row = self.bookmark_list.currentRow()
        if row >= 0:
            mark = self.bookmarks[row]
            editor = QDialog(self)
            editor.setWindowTitle("编辑时间标签")
            form = QFormLayout(editor)
            name = QLineEdit(mark.title)
            kind = Picker()
            kind.setEditable(True)
            kind.addItems(["", "待复听", "连读", "重点表达"])
            kind.setCurrentText(mark.category)
            form.addRow("时间", QLabel(clock(mark.position_ms)))
            form.addRow("名称", name)
            form.addRow("分类", kind)
            buttons = QDialogButtonBox(
                QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
            )
            buttons.accepted.connect(editor.accept)
            buttons.rejected.connect(editor.reject)
            form.addRow(buttons)
            if editor.exec() and name.text().strip():
                self.library.edit_bookmark(
                    self.fingerprint,
                    Bookmark(mark.position_ms, name.text().strip(), kind.currentText().strip()),
                )
                self._refresh_bookmarks()
                self.bookmark_list.setCurrentRow(row)

    def _select_interval(self, *_event) -> None:
        start, end = self.start_mark.currentData(), self.end_mark.currentData()
        enabled = (
            start is not None
            and end is not None
            and start < end <= self.player.duration()
            and self.player.isSeekable()
        )
        self.play_region.setEnabled(enabled)
        self.loop_region.setEnabled(enabled)

    def _play_interval(self, *, repeat: bool) -> None:
        if self.play_region.isEnabled():
            self._stop_training()
            self.segment_end = None
            self.interval = PlayInterval(self.start_mark.currentData(), self.end_mark.currentData(), repeat)
            self._update_interval()
            self._seek_to(self.interval.start_ms, autoplay=True)

    def _update_interval(self) -> None:
        self.repeat_btn.setChecked(self.interval is not None and self.interval.sentence)
        self.interval_row.setVisible(self.interval is not None)
        self.seek.interval = self.interval
        self.seek.update()
        self.clear_interval.setVisible(self.interval is not None)
        self.interval_label.setText(
            (
                f"{'区间循环' if self.interval.repeat else '区间播放'} · "
                f"{clock(self.interval.start_ms)}–{clock(self.interval.end_ms)}"
            )
            if self.interval
            else ""
        )

    def _clear_interval(self) -> None:
        self._stop_training()
        if self.interval is not None:
            self.interval = None
            self._update_interval()
            self.advance_at_end = self.player.isPlaying() and self.segment_end is None

    def _finish_interval(self) -> None:
        interval = self.interval
        if interval is None:
            return
        if interval.repeat:
            self._seek_to(interval.start_ms, autoplay=True)
        else:
            self._clear_interval()
            self.player.pause()
            self._seek_to(interval.end_ms, autoplay=False)

    def _play_next_item(self) -> None:
        mode = self.playback_mode.currentData()
        if mode == "item_loop":
            self._seek_to(0, autoplay=True)
            return
        if mode == "stop" or self.playback_playlist_id is None:
            return
        paths = self.queue.paths
        if self.media_path not in paths:
            return
        row = paths.index(self.media_path)
        remaining = paths[row + 1 :]
        if mode == "list_loop":
            remaining += paths[: row + 1]
        for path in remaining:
            if path.is_file():
                self.open_media(path, start_at=0, playlist_id=self.playback_playlist_id)
                return

    def dragEnterEvent(self, event) -> None:
        if any(url.isLocalFile() and Path(url.toLocalFile()).is_file() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            self.import_media(paths)
            event.acceptProposedAction()

    def closeEvent(self, event) -> None:
        self.notes.save()
        self._stop_training()
        self._checkpoint()
        self.closing = True
        pending = [job for job in (self.worker, self.waveform_job) if job is not None]
        if pending:
            for job in pending:
                job.requestInterruption()
            self.player.stop()
            self._status("正在结束音频处理…", busy=True)
            event.ignore()
            return
        self.player.stop()
        self._save_speed()
        super().closeEvent(event)
