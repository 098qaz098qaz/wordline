"""Render and audition a temporary full-length pause edit while the source stays intact."""

from __future__ import annotations

from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
import wave

from PySide6.QtCore import QSignalBlocker, QThread, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QColor, QTextCursor
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QTextBrowser,
    QTextEdit,
)

from shadowing_player.studio.library import Timeline
from shadowing_player.studio.reading import utf16_positions, word_spans
from shadowing_player.studio.seek_slider import SeekSlider
from shadowing_player.studio.theme import colors, icon
from shadowing_player.studio.transcript_view import clock


class PreviewJob(QThread):
    ready = Signal(object)
    failed = Signal(str)

    def __init__(self, draft, path, pauses, value, include_sentences, generation, parent):
        super().__init__(parent)
        self.draft, self.path, self.pauses = draft, path, pauses
        self.value, self.include_sentences, self.generation = value, include_sentences, generation

    def run(self) -> None:
        try:
            pauses = self.draft.editable_pauses() if self.pauses is None else self.pauses
            edits = self.draft.bulk_edits(pauses, self.value, self.include_sentences)
            cues = self.draft.render_preview(self.path, edits)
        except (OSError, ValueError, wave.Error) as exc:
            self.failed.emit(str(exc))
        else:
            self.ready.emit((self.generation, self.path, pauses, edits, cues))


def translate_playhead(position: int, old: Timeline, new: Timeline) -> int:
    row, column = old.locate(position)
    if row < 0:
        return position
    old_cue = old.segments[row]
    new_cue = new.segments[row]
    if column >= 0:
        before, after = old_cue.words[column], new_cue.words[column]
        return after.start_ms + min(position - before.start_ms, after.end_ms - after.start_ms)
    previous = next(
        (i for i in range(len(old_cue.words) - 1, -1, -1) if old_cue.words[i].end_ms <= position), None
    )
    if previous is None:
        return new_cue.start_ms + min(max(0, position - old_cue.start_ms), new_cue.end_ms - new_cue.start_ms)
    before, after = old_cue.words[previous], new_cue.words[previous]
    limit = new_cue.words[previous + 1].start_ms if previous + 1 < len(new_cue.words) else new_cue.end_ms
    return after.end_ms + min(position - before.end_ms, max(0, limit - after.end_ms))


class BulkPauseDialog(QDialog):
    def __init__(self, parent, draft, audio: QAudioOutput, position: int, speed: float) -> None:
        super().__init__(parent)
        self.setWindowTitle("整段停顿")
        self.resize(626, 430)
        self.setProperty("night", bool(parent and parent.window().property("night")))
        c = colors(self)
        self.draft = draft
        self.directory = TemporaryDirectory(prefix="wordline-full-preview-", ignore_cleanup_errors=True)
        self.job: PreviewJob | None = None
        self.pauses = None
        self.generation = 0
        self.rendered = -1
        self.close_result = None
        self.changed = False
        self.edits = draft.edits.copy()
        self.timeline = Timeline(draft.cues)
        self.current_path: Path | None = None
        self.want_play = False
        self.pending_position: int | None = position
        self.visible_word = None
        self.original_ms = draft._ms(draft.params.nframes)
        self.player = QMediaPlayer(self)
        self.output = QAudioOutput(audio.device(), self)
        self.output.setVolume(audio.volume())
        self.output.setMuted(audio.isMuted())
        self.player.setAudioOutput(self.output)
        self.player.setPitchCompensation(True)
        self.player.setPlaybackRate(speed)
        self.player.mediaStatusChanged.connect(self._loaded)
        self.player.durationChanged.connect(self._duration)
        self.player.positionChanged.connect(self._position)
        self.player.errorOccurred.connect(self._play_error)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)
        cap = QHBoxLayout()
        heading = QLabel("整段停顿")
        heading.setObjectName("section")
        cap.addWidget(heading)
        cap.addStretch()
        self.delta = QLabel()
        self.delta.setObjectName("muted")
        cap.addWidget(self.delta)
        layout.addLayout(cap)
        form = QFrame()
        form.setObjectName("sheet")
        settings = QVBoxLayout(form)
        settings.setContentsMargins(16, 14, 16, 12)
        settings.setSpacing(10)
        controls = QHBoxLayout()
        controls.addWidget(QLabel("统一词间停顿"))
        self.amount = QSlider(Qt.Orientation.Horizontal)
        self.amount.setRange(0, 1000)
        self.amount.setAccessibleName("统一词间停顿")
        self.amount.setValue(draft.bulk_value if draft.bulk_value is not None else 220)
        controls.addWidget(self.amount, 1)
        self.value = QSpinBox()
        self.value.setRange(0, 1000)
        self.value.setSingleStep(10)
        self.value.setSuffix(" 毫秒")
        self.value.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.value.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.value.setAccessibleName("输入词间停顿毫秒数")
        self.value.setValue(self.amount.value())
        controls.addWidget(self.value)
        settings.addLayout(controls)
        presets = QHBoxLayout()
        for title, ms in (("精听", 100), ("背诵", 220), ("听写", 450)):
            button = QPushButton(f"{title}  {ms} ms")
            button.clicked.connect(lambda _, value=ms: self._preset(value))
            presets.addWidget(button)
        presets.addStretch()
        self.sentences = QCheckBox("同时调整句间停顿")
        self.sentences.setChecked(draft.include_sentences)
        presets.addWidget(self.sentences)
        settings.addLayout(presets)
        self.note = QLabel("正在准备整段试听…")
        self.note.setObjectName("minor")
        self.note.setWordWrap(True)
        settings.addWidget(self.note)
        layout.addWidget(form)

        listening = QFrame()
        listening.setObjectName("sheet")
        audition = QVBoxLayout(listening)
        audition.setContentsMargins(14, 12, 14, 12)
        self.cue = QTextBrowser()
        self.cue.setAccessibleName("试听字幕")
        self.cue.setStyleSheet(
            "font: 18px 'Segoe UI', 'Microsoft YaHei UI'; background: transparent; border: none;"
        )
        self.cue.setMinimumHeight(65)
        audition.addWidget(self.cue, 1)
        row = QHBoxLayout()
        self.play = QPushButton("试听整段")
        self.play.setIcon(icon("play", c.accent))
        self.play.clicked.connect(self._toggle_play)
        row.addWidget(self.play)
        self.seek = SeekSlider(Qt.Orientation.Horizontal)
        self.seek.setMinimumHeight(22)
        self.seek.setRange(0, 0)
        self.seek.setAccessibleName("整段试听进度")
        self.seek.setAccessibleDescription("点击或拖动试听位置")
        self.seek.valueChanged.connect(self.player.setPosition)
        row.addWidget(self.seek, 1)
        self.clock = QLabel("00:00 / 00:00")
        self.clock.setObjectName("clock")
        row.addWidget(self.clock)
        audition.addLayout(row)
        layout.addWidget(listening, 1)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.apply = box.button(QDialogButtonBox.StandardButton.Ok)
        self.apply.setObjectName("primary")
        self.apply.setText("应用到整段")
        box.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        self.apply.setEnabled(False)
        box.accepted.connect(self._apply)
        box.rejected.connect(self.reject)
        footer = QHBoxLayout()
        help_text = QLabel("应用后可另存为新 WAV，保留原文件。")
        help_text.setObjectName("minor")
        footer.addWidget(help_text)
        footer.addStretch()
        footer.addWidget(box)
        layout.addLayout(footer)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)

        self.delay = QTimer(self, singleShot=True, interval=160)
        self.delay.timeout.connect(self._start_render)
        self.value.valueChanged.connect(self._value_changed)
        self.amount.valueChanged.connect(self.value.setValue)
        self.sentences.toggled.connect(self._schedule)
        QTimer.singleShot(0, self, self._start_render)

    def _preset(self, value) -> None:
        if value == self.value.value():
            self._schedule()
        else:
            self.value.setValue(value)

    def _value_changed(self, value) -> None:
        with QSignalBlocker(self.amount):
            self.amount.setValue(value)
        self._schedule()

    def _schedule(self) -> None:
        self.changed = True
        self.generation += 1
        self.apply.setEnabled(False)
        self.note.setText("正在更新整段试听…")
        if not self.delay.isActive():
            self.delay.start()

    def _start_render(self) -> None:
        if self.job is not None or self.close_result is not None:
            return
        path = Path(self.directory.name) / f"preview-{self.generation}.wav"
        value = self.value.value() if self.changed or self.draft.bulk_value is not None else None
        self.job = PreviewJob(
            self.draft, path, self.pauses, value, self.sentences.isChecked(), self.generation, self
        )
        self.job.ready.connect(self._rendered)
        self.job.failed.connect(self._failed)
        self.job.finished.connect(self._finished)
        self.job.start()

    def _rendered(self, data) -> None:
        generation, path, self.pauses, edits, cues = data
        if self.close_result is not None or (generation != self.generation and not self.amount.isSliderDown()):
            path.unlink(missing_ok=True)
            return
        self.edits = edits
        self.rendered = generation
        if not self.changed and self.draft.bulk_value is None and self.pauses:
            value = round(median(self.draft.milliseconds(pause) for pause in self.pauses))
            with QSignalBlocker(self.amount), QSignalBlocker(self.value):
                self.amount.setValue(value)
                self.value.setValue(self.amount.value())
        next_timeline = Timeline(cues)
        position = self.pending_position if self.pending_position is not None else self.player.position()
        # Stopping the old source emits LoadedMedia too. Only the new WAV
        # should consume the seek target and resume playback.
        with QSignalBlocker(self.player):
            self.player.stop()
            self.player.setSource(QUrl())
        self.pending_position = translate_playhead(position, self.timeline, next_timeline)
        self.timeline = next_timeline
        self.visible_word = None
        previous = self.current_path
        self.current_path = path
        self.player.setSource(QUrl.fromLocalFile(str(path)))
        if previous:
            try:
                previous.unlink()
            except OSError:
                pass
        eligible = sum(
            p.address not in self.draft.manual
            and (self.sentences.isChecked() or p.address not in self.draft.sentence_breaks)
            for p in self.pauses
        )
        self.note.setText(
            f"{eligible} 处可统一调整 · {len(self.draft.manual)} 处单独设置已保留"
            if eligible
            else "这份音频没有可统一调整的静音间隙。"
        )
        self.apply.setEnabled(bool(eligible) and self.changed and generation == self.generation)

    def _failed(self, message: str) -> None:
        self.rendered = self.job.generation
        self.note.setText("整段试听生成失败 · " + message)

    def _finished(self) -> None:
        self.job.deleteLater()
        self.job = None
        if self.close_result is not None:
            self.done(self.close_result)
        elif self.rendered != self.generation and not self.delay.isActive():
            self._start_render()

    def _loaded(self, status: QMediaPlayer.MediaStatus) -> None:
        if status == QMediaPlayer.MediaStatus.LoadedMedia and self.pending_position is not None:
            position, self.pending_position = self.pending_position, None
            self.player.setPosition(min(position, self.player.duration()))
            if self.want_play:
                self.player.play()
        elif status == QMediaPlayer.MediaStatus.EndOfMedia:
            self.want_play = False
            self.play.setText("试听整段")
            self.play.setIcon(icon("play", colors(self).accent))

    def _play_error(self, _error, message: str) -> None:
        self.want_play = False
        self.play.setText("试听整段")
        self.play.setIcon(icon("play", colors(self).accent))
        self.note.setText("无法播放试听音频 · " + message)

    def _duration(self, ms: int) -> None:
        if ms > 0:
            change = (ms - self.original_ms) / 1000
            self.delta.setText(f"原时长 {clock(self.original_ms)}   →   {clock(ms)}    {change:+.1f} 秒")
        with QSignalBlocker(self.seek):
            self.seek.setMaximum(ms)
        self._position(self.player.position())

    def _position(self, ms: int) -> None:
        with QSignalBlocker(self.seek):
            if not self.seek.isSliderDown():
                self.seek.setValue(ms)
        self.clock.setText(f"{clock(ms)} / {clock(self.player.duration())}")
        row, column = self.timeline.locate(ms)
        if self.visible_word == (row, column) or not self.timeline.segments:
            return
        if self.visible_word is None or self.visible_word[0] != row:
            cue = self.timeline.segments[max(0, row)]
            self.cue.setPlainText(cue.text.strip())
            offsets = utf16_positions(cue.text)
            trim = offsets[len(cue.text) - len(cue.text.lstrip())]
            self.word_ranges = {
                index: (offsets[i] - trim, offsets[j] - trim) for index, i, j in word_spans(cue)
            }
        self.visible_word = row, column
        if column not in self.word_ranges:
            self.cue.setExtraSelections([])
            return
        start, end = self.word_ranges[column]
        mark = QTextEdit.ExtraSelection()
        mark.cursor = self.cue.textCursor()
        mark.cursor.setPosition(start)
        self.cue.setTextCursor(mark.cursor)
        mark.cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        mark.format.setBackground(QColor(colors(self).word))
        self.cue.setExtraSelections([mark])

    def _toggle_play(self) -> None:
        self.want_play = not self.want_play
        self.play.setIcon(icon("pause" if self.want_play else "play", colors(self).accent))
        self.play.setText("暂停试听" if self.want_play else "试听整段")
        if self.want_play:
            if self.player.isSeekable() and self.pending_position is None:
                self.player.play()
        else:
            self.player.pause()

    def _apply(self) -> None:
        if self.apply.isEnabled() and self.rendered == self.generation:
            self.draft.edits = self.edits
            self.draft.bulk_value = self.value.value()
            self.draft.include_sentences = self.sentences.isChecked()
            self.accept()

    def done(self, result: int) -> None:
        self.delay.stop()
        self.want_play = False
        self.pending_position = None
        self.player.stop()
        self.player.setSource(QUrl())
        if self.job is not None:
            # The preview uses only temporary files. Let the writer close them
            # before removing the directory or returning control to the player.
            self.close_result = result
            self.setEnabled(False)
            return
        self.directory.cleanup()
        super().done(result)

    def closeEvent(self, event) -> None:
        if self.job is not None:
            event.ignore()
            self.reject()
            return
        super().closeEvent(event)
