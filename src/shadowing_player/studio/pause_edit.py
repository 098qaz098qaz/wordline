"""Non-destructive editing of verified silence in a generated WAV."""

from __future__ import annotations

import json
import wave
from bisect import bisect_right
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

import numpy as np
from PySide6.QtCore import Qt, QUrl
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QSpinBox,
    QVBoxLayout,
)

from shadowing_player.studio.theme import colors, icon
from shadowing_player.transcription.postprocessor import TranscriptWord
from shadowing_player.studio.speech_cues import (
    read_script_chunk,
    read_wave_chunk,
    write_speech_cues,
    write_wave_chunk,
)


_GAPS = b"wlg1"
MAX_PAUSE_MS = 10_000


@dataclass(frozen=True)
class Pause:
    address: tuple[int, int]
    first: TranscriptWord
    second: TranscriptWord
    start: int
    end: int
    residual: int


class PauseDraft:
    def __init__(self, path: Path) -> None:
        self.path = path
        chunk = read_script_chunk(path)
        if chunk is None or chunk[1]:
            raise ValueError("请打开新版「文字转语音」生成的 WAV。")
        self.cues = chunk[0]
        self.stamp = self._stamp()
        with wave.open(str(path), "rb") as pcm:
            self.params = pcm.getparams()
        if self.params.comptype != "NONE" or self.params.sampwidth != 2:
            raise ValueError("此 WAV 的音频格式暂不支持调整停顿。")
        self.rate = self.params.framerate
        self.frame_bytes = self.params.nchannels * self.params.sampwidth
        words = [
            ((row, column), word) for row, cue in enumerate(self.cues) for column, word in enumerate(cue.words)
        ]
        self.pairs = {addr: (first, second) for (addr, first), (_, second) in zip(words, words[1:])}
        self.sentence_breaks = {left for (left, _), (right, _) in zip(words, words[1:]) if left[0] != right[0]}
        self.edits: dict[tuple[int, int], tuple[Pause, int]] = {}
        self.manual = set()
        self.bulk_value: int | None = None
        self.include_sentences = False
        self.known = {}
        if chunk := read_wave_chunk(path, (_GAPS,)):
            try:
                for row, column, start, end in json.loads(chunk[1]):
                    if (row, column) in self.pairs and 0 <= start <= end <= self.params.nframes:
                        self.known[row, column] = (int(start), int(end))
            except (ValueError, TypeError):
                self.known.clear()

    def _stamp(self):
        stat = self.path.stat()
        return stat.st_size, stat.st_mtime_ns

    def _check_source(self) -> None:
        if self.stamp != self._stamp():
            raise ValueError("原音频已被外部修改，请重新打开文件。")

    def _frames(self, ms: int) -> int:
        return round(ms * self.rate / 1000)

    def _ms(self, frames: int) -> int:
        return round(frames * 1000 / self.rate)

    def pause_after(self, address: tuple[int, int]) -> Pause:
        self._check_source()
        with wave.open(str(self.path), "rb") as pcm:
            return self._find_pause(address, pcm)

    def _find_pause(self, address, pcm) -> Pause:
        pair = self.pairs.get(address)
        if pair is None:
            raise ValueError("这个词后面没有下一个词。")
        first, second = pair
        left, right = self._frames(first.end_ms), self._frames(second.start_ms)
        start, end = self.known.get(address, (left, right))
        if not 0 <= start <= end <= self.params.nframes or right < left:
            raise ValueError("这两个词的发音有重叠，无法安全缩短停顿。")
        pcm.setpos(start)
        samples = np.frombuffer(pcm.readframes(end - start), dtype="<i2")
        # Embedded word times round to milliseconds. Keep any edge samples
        # within one millisecond of either word, and require silence everywhere else.
        active = np.flatnonzero(samples.reshape(-1, self.params.nchannels).any(axis=1))
        if active.size:
            guard = max(1, self._frames(1))
            size = end - start
            if np.any((active >= guard) & (active < size - guard)):
                raise ValueError("两词之间含有声音。请选择逐词清读里的静音间隙。")
            leading = active[active < size // 2]
            trailing = active[active >= size // 2]
            start += int(leading[-1]) + 1 if leading.size else 0
            end -= size - int(trailing[0]) if trailing.size else 0
        if start > end or (address not in self.known and start == end):
            raise ValueError("这里没有可编辑的静音间隙。")
        residual = max(0, right - left - (end - start))
        return Pause(address, first, second, start, end, residual)

    def milliseconds(self, pause: Pause) -> int:
        count = self.edits[pause.address][1] if pause.address in self.edits else pause.end - pause.start
        return self._ms(count + pause.residual)

    def _new_count(self, pause: Pause, ms: int) -> int:
        if not 0 <= ms <= MAX_PAUSE_MS:
            raise ValueError("停顿须在 0 至 10,000 毫秒之间。")
        if ms == self._ms(pause.end - pause.start + pause.residual):
            return pause.end - pause.start
        return max(0, self._frames(ms) - pause.residual)

    def set_pause(self, pause: Pause, ms: int) -> None:
        self.manual.add(pause.address)
        count = self._new_count(pause, ms)
        if count == pause.end - pause.start:
            self.edits.pop(pause.address, None)
        else:
            self.edits[pause.address] = (pause, count)

    def editable_pauses(self) -> list[Pause]:
        self._check_source()
        pauses = []
        with wave.open(str(self.path), "rb") as pcm:
            for address in self.pairs:
                try:
                    pauses.append(self._find_pause(address, pcm))
                except ValueError:
                    continue
        return pauses

    def bulk_edits(self, pauses, ms: int | None, include_sentences: bool):
        edits = self.edits.copy()
        if ms is not None:
            for pause in pauses:
                address = pause.address
                if address in self.manual or (address in self.sentence_breaks and not include_sentences):
                    continue
                count = self._new_count(pause, ms)
                if count == pause.end - pause.start:
                    edits.pop(address, None)
                else:
                    edits[address] = pause, count
        return edits

    def render_preview(self, output: Path, edits):
        self._check_source()
        ordered = sorted(edits.values(), key=lambda item: item[0].start)
        cues, _ = self._retime(ordered)
        self._write_audio(output, 0, self.params.nframes, ordered)
        return cues

    def preview(self, pause: Pause, ms: int, output: Path) -> None:
        self._check_source()
        start = min(pause.start, max(0, self._frames(pause.first.start_ms - 25)))
        end = max(pause.end, min(self.params.nframes, self._frames(pause.second.end_ms + 25)))
        self._write_audio(output, start, end, [(pause, self._new_count(pause, ms))])

    def export(self, output: Path) -> None:
        self._check_source()
        output = output.resolve()
        if output == self.path.resolve():
            raise ValueError("请选择与原音频不同的文件名。")
        if not self.edits:
            raise ValueError("还没有调整过停顿。")
        edits = sorted(self.edits.values(), key=lambda e: e[0].start)
        cues, known = self._retime(edits)
        with NamedTemporaryFile(
            prefix=".wordline-gap-", suffix=".wav", dir=output.parent, delete=False
        ) as handle:
            temporary = Path(handle.name)
        try:
            self._write_audio(temporary, 0, self.params.nframes, edits)
            write_speech_cues(temporary, cues)
            write_wave_chunk(temporary, _GAPS, json.dumps(known).encode("utf-8"))
            temporary.replace(output)
        finally:
            temporary.unlink(missing_ok=True)

    def _write_audio(self, output: Path, start: int, end: int, edits) -> None:
        with wave.open(str(self.path), "rb") as origin, wave.open(str(output), "wb") as target:
            target.setparams(self.params._replace(nframes=0))
            cursor = start
            for pause, count in edits:
                if not cursor <= pause.start <= pause.end <= end:
                    raise ValueError("停顿范围重叠。请重新打开原文件。")
                self._copy(origin, target, cursor, pause.start)
                target.writeframesraw(bytes(count * self.frame_bytes))
                cursor = pause.end
            self._copy(origin, target, cursor, end)

    @staticmethod
    def _copy(origin, target, start: int, end: int) -> None:
        origin.setpos(start)
        while start < end:
            count = min(65536, end - start)
            target.writeframesraw(origin.readframes(count))
            start += count

    def _retime(self, edits):
        # Prefix shifts let a long recording be re-timed without scanning every
        # earlier edit again for each sentence and saved pause.
        ends = []
        shifts = [0]
        for pause, count in edits:
            ends.append(pause.end)
            shifts.append(shifts[-1] + count - (pause.end - pause.start))

        def map_frames(frame: int) -> int:
            i = bisect_right(ends, frame)
            if i < len(edits):
                pause, count = edits[i]
                if frame >= pause.start:
                    frame = min(frame, pause.start + count)
            return frame + shifts[i]

        edits_by_word = {pause.address: (pause, count) for pause, count in edits}
        cues = []
        drift = 0
        for row, cue in enumerate(self.cues):
            words = []
            for column, word in enumerate(cue.words):
                words.append(
                    replace(
                        word,
                        start_ms=self._ms(self._frames(word.start_ms) + drift),
                        end_ms=self._ms(self._frames(word.end_ms) + drift),
                    )
                )
                if edit := edits_by_word.get((row, column)):
                    pause, count = edit
                    drift += count - (pause.end - pause.start)
            start = self._ms(map_frames(self._frames(cue.start_ms)))
            end = self._ms(map_frames(self._frames(cue.end_ms)))
            if words:
                start = min(start, words[0].start_ms)
                end = max(end, words[-1].end_ms)
            cues.append(replace(cue, start_ms=start, end_ms=end, words=tuple(words)))
        known = {
            address: (map_frames(start), map_frames(end))
            for address, (start, end) in self.known.items()
            if address not in edits_by_word
        }
        drift = 0
        for pause, count in edits:
            start = pause.start + drift
            known[pause.address] = start, start + count
            drift += count - (pause.end - pause.start)
        return cues, [[*address, *bounds] for address, bounds in known.items()]


class PauseDialog(QDialog):
    def __init__(self, parent, draft: PauseDraft, pause: Pause, output: QAudioOutput) -> None:
        super().__init__(parent)
        self.setWindowTitle("调整词后停顿")
        self.setProperty("night", bool(parent and parent.window().property("night")))
        c = colors(self)
        self.draft, self.pause = draft, pause
        self.preview_folder = TemporaryDirectory(prefix="wordline-gap-preview-", ignore_cleanup_errors=True)
        self.player = QMediaPlayer(self)
        self.output = QAudioOutput(output.device(), self)
        self.output.setMuted(output.isMuted())
        self.output.setVolume(output.volume())
        self.player.setAudioOutput(self.output)
        self.sequence = 0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)
        caption = QHBoxLayout()
        lead = QLabel("逐词停顿")
        lead.setObjectName("section")
        caption.addWidget(lead)
        caption.addStretch()
        self.restore = QPushButton(f"恢复 {draft.milliseconds(pause)} 毫秒")
        self.restore.setObjectName("quiet")
        self.restore.clicked.connect(lambda: self.gap.setValue(draft.milliseconds(pause)))
        caption.addWidget(self.restore)
        layout.addLayout(caption)
        card = QFrame()
        card.setObjectName("sheet")
        controls = QVBoxLayout(card)
        controls.setContentsMargins(14, 18, 14, 14)
        controls.setSpacing(12)
        pair = QHBoxLayout()
        for token in (pause.first, pause.second):
            word = QLabel()
            word.setTextFormat(Qt.TextFormat.PlainText)
            word.setStyleSheet(f"font: 600 21px 'Segoe UI', 'Microsoft YaHei UI'; color:{c.ink};")
            word.setAlignment(Qt.AlignmentFlag.AlignCenter)
            word.setText(word.fontMetrics().elidedText(token.text, Qt.TextElideMode.ElideRight, 164))
            word.setToolTip(token.text)
            pair.addWidget(word, 1)
            if token is pause.first:
                self.distance = QLabel()
                self.distance.setAlignment(Qt.AlignmentFlag.AlignCenter)
                self.distance.setObjectName("badge")
                pair.addWidget(self.distance)
        controls.addLayout(pair)
        fields = QHBoxLayout()
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setAccessibleName("词后停顿")
        self.slider.setRange(draft._ms(pause.residual), max(1000, draft.milliseconds(pause)))
        fields.addWidget(self.slider, 1)
        self.gap = QSpinBox()
        self.gap.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.gap.setAccessibleName("词后停顿毫秒数")
        self.gap.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.gap.setRange(draft._ms(pause.residual), MAX_PAUSE_MS)
        self.gap.setSuffix(" 毫秒")
        self.gap.setSingleStep(10)
        self.gap.setValue(draft.milliseconds(pause))
        self.slider.valueChanged.connect(self.gap.setValue)
        self.gap.valueChanged.connect(self._update_meter)
        self._update_meter(self.gap.value())
        fields.addWidget(self.gap)
        controls.addLayout(fields)
        presets = QHBoxLayout()
        for ms in (100, 220, 450, 1000):
            preset = QPushButton(f"{ms} ms")
            preset.clicked.connect(lambda _, value=ms: self.gap.setValue(value))
            presets.addWidget(preset)
        controls.addLayout(presets)
        layout.addWidget(card)
        self.note = QLabel("只调整这两个词之间的静音。整段调整时会保留此处设置。")
        self.note.setObjectName("minor")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        controls = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        controls.button(QDialogButtonBox.StandardButton.Ok).setText("应用")
        controls.button(QDialogButtonBox.StandardButton.Ok).setObjectName("primary")
        controls.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        preview = QPushButton("试听这两个词")
        preview.setIcon(icon("play", c.accent))
        controls.addButton(preview, QDialogButtonBox.ButtonRole.ActionRole)
        preview.clicked.connect(self._listen)
        controls.accepted.connect(self.accept)
        controls.rejected.connect(self.reject)
        layout.addWidget(controls)
        self.resize(465, self.sizeHint().height())

    def _update_meter(self, ms: int):
        if ms > self.slider.maximum():
            self.slider.setMaximum(ms)
        self.slider.setValue(ms)
        self.distance.setText(f"{ms} ms")

    def _listen(self) -> None:
        self.player.stop()
        self.player.setSource(QUrl())
        self.sequence += 1
        path = Path(self.preview_folder.name) / f"{self.sequence}.wav"
        try:
            self.draft.preview(self.pause, self.gap.value(), path)
        except (OSError, ValueError, wave.Error) as exc:
            self.note.setText(str(exc))
            return
        self.player.setSource(QUrl.fromLocalFile(str(path)))
        self.player.play()

    def done(self, result: int) -> None:
        self.player.stop()
        self.player.setSource(QUrl())
        self.preview_folder.cleanup()
        super().done(result)
