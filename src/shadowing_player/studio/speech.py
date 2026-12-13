from __future__ import annotations

import base64
import json
import math
import os
import re
import subprocess
import wave
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from pypdf import PdfReader
from pypdf.errors import PdfReadError
from PySide6.QtCore import Qt, QThread, QUrl, Signal
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from shadowing_player.studio.neural_speech import (
    SAMPLE_RATE,
    VOICE_NAMES,
    SpeechOptions,
    available,
    english_voice,
    model_folder,
)
from shadowing_player.studio.shortcut_settings import shortcut, shortcut_caption
from shadowing_player.studio.speech_cues import script_cues, timed_words, voice_runs, write_speech_cues
from shadowing_player.studio.theme import Picker, colors, icon
from shadowing_player.transcription.postprocessor import TranscriptSegment, TranscriptWord


_WORD_XML = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_SPEECH_SCRIPT = r"""
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
Add-Type -ReferencedAssemblies ([System.Speech.Synthesis.SpeechSynthesizer].Assembly.Location) -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Speech.AudioFormat;
using System.Speech.Synthesis;

public static class WordlineSpeech {
    public static string[] Read(SpeechSynthesizer voice, string text, string file) {
        var positions = new List<string>();
        EventHandler<SpeakProgressEventArgs> capture = (sender, e) =>
            positions.Add(e.CharacterPosition + "," + (int)e.AudioPosition.TotalMilliseconds);
        voice.SpeakProgress += capture;
        try {
            voice.SetOutputToWaveFile(file, new SpeechAudioFormatInfo(SAMPLE_RATE_HZ, AudioBitsPerSample.Sixteen, AudioChannel.Mono));
            voice.Speak(text);
        } finally {
            voice.SetOutputToNull();
            voice.SpeakProgress -= capture;
        }
        return positions.ToArray();
    }
}
'@
$reader = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
    $voices = @{}
    foreach ($voice in $reader.GetInstalledVoices()) {
        $info = $voice.VoiceInfo
        $language = $info.Culture.TwoLetterISOLanguageName
        if ($voice.Enabled -and -not $voices.ContainsKey($language)) { $voices[$language] = $info.Name }
    }
    $segments = [IO.File]::ReadAllText($env:WORDLINE_TTS_INPUT, [Text.Encoding]::UTF8) | ConvertFrom-Json
    $reader.Rate = [int]$env:WORDLINE_TTS_RATE
    $currentVoice = ''
    foreach ($segment in $segments) {
        $voiceName = $voices[$segment.language]
        if (-not $voiceName) { throw ('Missing Windows voice: ' + $segment.language) }
        if ($currentVoice -ne $voiceName) {
            $reader.SelectVoice($voiceName)
            $currentVoice = $voiceName
        }
        $path = [IO.Path]::Combine($env:WORDLINE_TTS_DIRECTORY, [string]$segment.index)
        $events = [WordlineSpeech]::Read($reader, $segment.text, $path + '.wav')
        [IO.File]::WriteAllLines($path + '.csv', $events)
    }
} finally {
    $reader.Dispose()
}
"""


def read_speech_text(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".docx":
        with ZipFile(path) as document:
            body = ElementTree.fromstring(document.read("word/document.xml"))
        text = "\n".join(
            "".join(node.text or "" for node in paragraph.iter(f"{_WORD_XML}t"))
            for paragraph in body.iter(f"{_WORD_XML}p")
        )
    elif suffix == ".pdf":
        text = "\n\n".join(page.extract_text() for page in PdfReader(path).pages)
    elif suffix in (".txt", ".md"):
        raw = path.read_bytes()
        try:
            text = (
                raw.decode("utf-16") if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else raw.decode("utf-8-sig")
            )
        except UnicodeDecodeError:
            text = raw.decode("gb18030")
        if suffix == ".md":
            text = re.sub(r"!?\[([^\]]*)\]\([^)]+\)", r"\1", text)
            text = re.sub(r"(?m)^\s{0,3}(#{1,6}\s+|[-*]\s+|>\s*)", "", text)
            text = text.replace("```", "").replace("**", "").replace("`", "")
    else:
        raise ValueError("请导入 TXT、Markdown、DOCX 或含可选中文本的 PDF。")
    if not text.strip():
        raise ValueError("没有读到文字。扫描版 PDF 需要先提取文字。")
    return text.strip()


def synthesize(text: str, output: Path, options: SpeechOptions = SpeechOptions()) -> None:
    if options.voice not in ("windows", *(voice for voice, _ in VOICE_NAMES)):
        raise ValueError("请选择可用的朗读音色。")
    if not 0.65 <= options.speed <= 1.25 or not 0 <= options.word_gap_ms <= 600:
        raise ValueError("语速或词间停顿超出范围。")
    _render_speech(text, output, SAMPLE_RATE if options.voice != "windows" else 16_000, options)


def _render_speech(
    text: str,
    output: Path,
    sample_rate: int,
    options: SpeechOptions = SpeechOptions(),
) -> list[TranscriptSegment]:
    if not text.strip():
        raise ValueError("请先输入或导入文字。")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    cues = [(cue, voice_runs(cue)) for cue in script_cues(text)]
    runs = [run for _, runs in cues for run in runs]
    system_runs = [
        {**run, "index": index}
        for index, run in enumerate(runs)
        if options.voice == "windows" or run["language"] == "zh"
    ]
    output = output.resolve()
    script = _SPEECH_SCRIPT.replace("SAMPLE_RATE_HZ", str(sample_rate))
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    with TemporaryDirectory(prefix="wordline-tts-") as directory:
        request = Path(directory) / "speech.json"
        request.write_text(json.dumps(system_runs, ensure_ascii=False), encoding="utf-8")
        with NamedTemporaryFile(prefix=".wordline-", suffix=".wav", dir=output.parent, delete=False) as staged:
            temporary = Path(staged.name)
        try:
            if system_runs:
                completed = subprocess.run(
                    ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                    env={
                        **os.environ,
                        "WORDLINE_TTS_INPUT": str(request),
                        "WORDLINE_TTS_DIRECTORY": directory,
                        "WORDLINE_TTS_RATE": str(round(math.log(options.speed) / math.log(1.12))),
                    },
                    capture_output=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                if completed.returncode:
                    if "Missing Windows voice:" in completed.stderr:
                        language = "中文" if "Missing Windows voice: zh" in completed.stderr else "英文"
                        raise RuntimeError(f"Windows 缺少可用的{language}朗读音色。")
                    raise RuntimeError("Windows 语音合成失败，请确认已安装可用的系统音色。")
            segments = _assemble_speech(cues, Path(directory), temporary, sample_rate, options)
            write_speech_cues(temporary, segments)
            temporary.replace(output)
            return segments
        finally:
            temporary.unlink(missing_ok=True)


def _assemble_speech(
    cues,
    directory: Path,
    output: Path,
    sample_rate: int,
    options: SpeechOptions = SpeechOptions(),
) -> list[TranscriptSegment]:
    segments = []
    frames = run_index = 0
    total_runs = sum(len(runs) for _, runs in cues)
    with wave.open(str(output), "wb") as audio:
        audio.setparams((1, 2, sample_rate, 0, "NONE", "not compressed"))
        for source, runs in cues:
            words = []
            start = round(frames * 1000 / sample_rate)
            end = start
            for run in runs:
                if options.voice != "windows" and run["language"] == "en":
                    pcm, words_in_run = english_voice(model_folder()).render(run["text"], options)
                    audio.writeframesraw(pcm)
                    words.extend(
                        TranscriptWord(end + word.start_ms, end + word.end_ms, word.text)
                        for word in words_in_run
                    )
                    frames += len(pcm) // 2
                    if options.separate_words and run_index + 1 < total_runs:
                        padding = round(sample_rate * max(300, options.word_gap_ms) / 1000)
                        audio.writeframesraw(bytes(padding * 2))
                        frames += padding
                else:
                    with wave.open(str(directory / f"{run_index}.wav"), "rb") as part:
                        count = part.getnframes()
                        audio.writeframesraw(part.readframes(count))
                    if count:
                        frames += count
                        next_end = round(frames * 1000 / sample_rate)
                        events = [
                            list(map(int, line.split(",")))
                            for line in (directory / f"{run_index}.csv").read_text().splitlines()
                        ]
                        # System.Speech reports progress in 16 kHz clock units.
                        events = [(offset, round(ms * 16_000 / sample_rate)) for offset, ms in events]
                        words.extend(timed_words(run["text"], events, end, next_end))
                end = round(frames * 1000 / sample_rate)
                run_index += 1
            segments.append(TranscriptSegment(start, end, source, tuple(words)))
    if not frames:
        raise ValueError("没有可朗读的内容。")
    return segments


class SpeechJob(QThread):
    failed = Signal(str)
    generated = Signal(object)

    def __init__(self, text: str, output: Path, options: SpeechOptions, parent) -> None:
        super().__init__(parent)
        self.text, self.output, self.options = text, output, options

    def run(self) -> None:
        try:
            synthesize(self.text, self.output, self.options)
        except Exception as exc:
            self.failed.emit(str(exc))
        else:
            self.generated.emit(self.output)


def _speech_stats(text: str) -> str:
    english = len(re.findall(r"[A-Za-z]+(?:['’][A-Za-z]+)*", text))
    chinese = len(re.findall(r"[\u3400-\u9fff]", text))
    parts = [f"{len(script_cues(text))} 句"]
    if english:
        parts.append(f"{english} 个英文词")
    if chinese:
        parts.append(f"{chinese} 个汉字")
    return "  ·  ".join(parts)


def _sample(text: str) -> str:
    """Limit the local voice check to one short, complete phrase if possible."""
    first = next(iter(script_cues(text.strip())), "").strip()
    if len(first) <= 88:
        return first
    cut = first[:88]
    if first[88].isascii() and first[88].isalnum():
        cut = re.sub(r"[A-Za-z0-9’']+$", "", cut) or cut
    return cut.rstrip()


def _label(text: str, role: str = "muted") -> QLabel:
    widget = QLabel(text)
    widget.setObjectName(role)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    return widget


class SpeechDialog(QDialog):
    def __init__(self, parent, library) -> None:
        super().__init__(parent)
        self.library = library
        self.setWindowTitle("文字转语音")
        self.setProperty("night", bool(parent and parent.window().property("night")))
        self.resize(880, 565)
        self.output: Path | None = None
        self.job: SpeechJob | None = None
        self.source_name = "朗读音频"
        self.preview_folder = TemporaryDirectory(prefix="wordline-voice-", ignore_cleanup_errors=True)
        self.player = QMediaPlayer(self)
        main_audio = getattr(parent, "audio", None)
        self.audio = QAudioOutput(main_audio.device(), self) if main_audio else QAudioOutput(self)
        if main_audio:
            self.audio.setVolume(main_audio.volume())
            self.audio.setMuted(main_audio.isMuted())
        self.player.setAudioOutput(self.audio)
        self.player.playbackStateChanged.connect(self._playback_state)
        self.player.errorOccurred.connect(self._playback_error)
        self.preview_pending = False
        self.preview_path: Path | None = None
        self.preview_key = None

        c = colors(self)
        self.setStyleSheet(f"""
            QFrame#speechPage, QFrame#speechSettings {{
                background: {c.surface}; border: 1px solid {c.rule}; border-radius: 13px; }}
            QPlainTextEdit#script {{
                font: 17px 'Segoe UI', 'Microsoft YaHei UI'; border: none; padding: 7px 3px;
                color: {c.ink}; background: {c.surface}; selection-background-color: {c.soft};
                selection-color: {c.accent}; }}
            QScrollArea#speechOptions, QWidget#options {{ background: transparent; border: none; }}
            QFrame#speechSettings QSpinBox, QFrame#speechSettings QDoubleSpinBox {{
                min-height: 28px; min-width: 94px; background: {c.base}; border: 1px solid {c.rule};
                border-radius: 6px; padding-left: 8px; }}
            QLabel#voiceHint {{ font-size: 12px; color: {c.muted}; }}
            QLabel#scriptTitle {{ color: {c.ink}; font-size: 15px; font-weight: 600; }}
            QLabel#voiceStats {{ color: {c.accent}; font-size: 12px; }}
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)
        header = QHBoxLayout()
        mark = QLabel()
        mark.setPixmap(icon("brand", c.accent, 24).pixmap(24, 24))
        header.addWidget(mark)
        header.addWidget(_label("朗读工作室", "section"))
        header.addStretch()
        self.import_document = QPushButton("导入文字文件")
        self.import_document.setIcon(icon("folder", c.accent))
        self.import_document.clicked.connect(self._import)
        header.addWidget(self.import_document)
        layout.addLayout(header)
        body = QHBoxLayout()
        body.setSpacing(14)
        paper = QFrame()
        paper.setObjectName("speechPage")
        page = QVBoxLayout(paper)
        page.setContentsMargins(16, 14, 16, 14)
        self.document_name = _label("朗读原文", "scriptTitle")
        self.document_name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        page.addWidget(self.document_name)
        self.text = QPlainTextEdit()
        self.text.setObjectName("script")
        self.text.setAccessibleName("朗读原文")
        self.text.setPlaceholderText(
            "在这里输入或粘贴原文…\n\n支持中英文混排，也可导入 TXT、Markdown、DOCX 或有文字层的 PDF。"
        )
        self.text.setTabChangesFocus(True)
        page.addWidget(self.text, 1)
        self.stats = _label("", "voiceStats")
        self.stats.setWordWrap(True)
        page.addWidget(self.stats)
        local = QHBoxLayout()
        self.preview = QPushButton("试听首句")
        self.preview.setIcon(icon("play", c.accent))
        self.preview.clicked.connect(self._preview)
        self.preview.setToolTip("选中文字可试听片段，每次最多试听首句的 88 个字符。")
        local.addWidget(self.preview)
        local.addStretch()
        self.selection_only = QCheckBox("仅导出选区")
        self.selection_only.toggled.connect(self._update_stats)
        local.addWidget(self.selection_only)
        page.addLayout(local)
        body.addWidget(paper, 1)

        self.settings = QFrame()
        self.settings.setObjectName("speechSettings")
        self.settings.setFixedWidth(280)
        frame = QVBoxLayout(self.settings)
        frame.setContentsMargins(10, 12, 10, 12)
        cap = QHBoxLayout()
        cap.setContentsMargins(5, 0, 4, 0)
        cap.addWidget(_label("朗读设置", "scriptTitle"))
        cap.addStretch()
        self.preset = QPushButton("使用方案")
        self.preset.setIcon(icon("bars", c.accent, 16))
        self.preset_menu = QMenu(self)
        self.preset_menu.aboutToShow.connect(self._preset_menu)
        self.preset.setMenu(self.preset_menu)
        cap.addWidget(self.preset)
        frame.addLayout(cap)
        scroll = QScrollArea()
        scroll.setObjectName("speechOptions")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        options = QWidget()
        options.setObjectName("options")
        scroll.setWidget(options)
        frame.addWidget(scroll)
        panel = QVBoxLayout(options)
        panel.setContentsMargins(6, 3, 6, 2)
        panel.setSpacing(8)
        self.voice = Picker()
        self.voice.setAccessibleName("英文音色")
        if available():
            for voice, caption in VOICE_NAMES:
                self.voice.addItem(caption, voice)
        self.voice.addItem("Windows 系统音色", "windows")
        voice = library.preference("speech_voice", "af_heart")
        self.voice.setCurrentIndex(max(0, self.voice.findData(voice)))
        panel.addWidget(_label("英文音色"))
        panel.addWidget(self.voice)
        self.mode = Picker()
        self.mode.setAccessibleName("朗读方式")
        self.mode.addItem("逐词清读（背诵）", "separate")
        self.mode.addItem("自然朗读", "natural")
        self.mode.setCurrentIndex(max(0, self.mode.findData(library.preference("speech_mode", "separate"))))
        panel.addWidget(_label("朗读方式"))
        panel.addWidget(self.mode)
        self.speed = QDoubleSpinBox()
        self.speed.setRange(0.65, 1.25)
        self.speed.setSingleStep(0.05)
        self.speed.setSuffix(" ×")
        self.speed.setValue(float(library.preference("speech_speed", ".85")))
        self.speed_slider = self._adjustment(panel, _label("朗读语速"), self.speed, 100)
        self.gap = QSpinBox()
        self.gap.setRange(0, 600)
        self.gap.setSingleStep(25)
        self.gap.setSuffix(" 毫秒")
        self.separate_gap = int(library.preference("speech_separate_gap", "220"))
        self.natural_gap = int(library.preference("speech_word_gap", "0"))
        self.previous_mode = None
        self.gap_label = _label("词间停顿")
        self.gap_slider = self._adjustment(panel, self.gap_label, self.gap, 1)
        self.hint = _label("", "voiceHint")
        self.hint.setWordWrap(True)
        panel.addWidget(self.hint)
        panel.addStretch()
        body.addWidget(self.settings)
        layout.addLayout(body, 1)
        self.voice.currentIndexChanged.connect(self._update_voice_controls)
        self.mode.currentIndexChanged.connect(self._update_voice_controls)
        self._update_voice_controls()
        self.status = _label("")
        self.status.setWordWrap(True)
        self.status.hide()
        layout.addWidget(self.status)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(3)
        self.progress.setRange(0, 0)
        self.progress.hide()
        layout.addWidget(self.progress)
        controls = QHBoxLayout()
        self.add_to_playlist = QCheckBox("生成后加入当前播放列表")
        self.add_to_playlist.setChecked(library.preference("speech_playlist", "1") == "1")
        controls.addWidget(self.add_to_playlist)
        controls.addStretch()
        self.cancel = QPushButton("取消")
        self.cancel.clicked.connect(self.reject)
        controls.addWidget(self.cancel)
        self.generate = QPushButton("生成 WAV")
        self.generate.setObjectName("primary")
        self.generate.clicked.connect(self._speak)
        key = shortcut_caption(self.library, "export_speech")
        self.generate.setToolTip(f"生成朗读音频（{key}）" if key else "生成朗读音频")
        self.generate_shortcut = shortcut(self, self.library, "export_speech", self._speak)
        controls.addWidget(self.generate)
        layout.addLayout(controls)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
        self.text.textChanged.connect(self._update_stats)
        self.text.selectionChanged.connect(self._update_stats)
        self._update_stats()
        self.text.setFocus()

    @staticmethod
    def _adjustment(panel, label, spin, scale):
        row = QHBoxLayout()
        row.addWidget(label)
        row.addStretch()
        spin.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        spin.setFixedWidth(110)
        row.addWidget(spin)
        panel.addLayout(row)
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(round(spin.minimum() * scale), round(spin.maximum() * scale))
        slider.setValue(round(spin.value() * scale))
        slider.valueChanged.connect(lambda value: spin.setValue(value / scale if scale > 1 else value))
        spin.valueChanged.connect(lambda value: slider.setValue(round(value * scale)))
        slider.setAccessibleName(label.text())
        spin.setAccessibleName(label.text())
        panel.addWidget(slider)
        return slider

    def _selection(self) -> str:
        return self.text.textCursor().selectedText().replace("\u2029", "\n")

    def _update_stats(self) -> None:
        selection = self._selection()
        selected = bool(selection.strip())
        if not selected:
            self.selection_only.setChecked(False)
        self.selection_only.setEnabled(selected and self.job is None)
        self.stats.setText(
            ("选区  ·  " + _speech_stats(selection)) if selected else _speech_stats(self.text.toPlainText())
        )
        self.generate.setText("生成选区 WAV" if self.selection_only.isChecked() else "生成 WAV")
        if not self.player.isPlaying():
            self.preview.setText("试听选区" if selected else "试听首句")

    def _presets(self) -> dict:
        try:
            data = json.loads(self.library.preference("speech_presets", "{}"))
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def _preset_menu(self) -> None:
        menu = self.preset_menu
        menu.clear()
        for name, mode, speed, gap in (
            ("自然精听", "natural", 1.0, 0),
            ("逐词背诵", "separate", 0.85, 220),
            ("慢速听写", "separate", 0.75, 450),
        ):
            action = menu.addAction(f"{name}   {speed:.2f} ×")
            action.setEnabled(self.voice.count() > 1)
            action.triggered.connect(lambda _, data=(None, mode, speed, gap): self._apply_preset(data))
        presets = self._presets()
        if presets:
            menu.addSeparator()
            for name, data in presets.items():
                menu.addAction(name.replace("&", "&&")).triggered.connect(
                    lambda _, item=data: self._apply_preset(item)
                )
        menu.addSeparator()
        menu.addAction("保存当前方案…").triggered.connect(self._save_preset)
        if presets:
            remove = menu.addMenu("删除方案")
            for name in presets:
                remove.addAction(name.replace("&", "&&")).triggered.connect(
                    lambda _, key=name: self._delete_preset(key)
                )

    def _apply_preset(self, data) -> None:
        voice, mode, speed, gap = data
        if voice is None:
            voice = self.voice.currentData() if self.voice.currentData() != "windows" else VOICE_NAMES[0][0]
        index = self.voice.findData(voice)
        if index < 0:
            self._message("此方案所需的音色暂不可用。")
            return
        self.voice.setCurrentIndex(index)
        self.mode.setCurrentIndex(self.mode.findData(mode))
        self.speed.setValue(speed)
        self.gap.setValue(gap)
        self._message("")

    def _save_preset(self):
        name, confirmed = QInputDialog.getText(self, "保存朗读方案", "方案名称")
        name = name.strip()
        if not confirmed or not name:
            return
        presets = self._presets()
        if (
            name in presets
            and QMessageBox.question(self, "保存朗读方案", "是否替换同名方案？")
            != QMessageBox.StandardButton.Yes
        ):
            return
        presets[name] = [
            self.voice.currentData(),
            self.mode.currentData(),
            self.speed.value(),
            self.gap.value(),
        ]
        self.library.set_preference("speech_presets", json.dumps(presets, ensure_ascii=False))
        self._message(f"已保存方案「{name}」")

    def _delete_preset(self, name):
        presets = self._presets()
        presets.pop(name, None)
        self.library.set_preference("speech_presets", json.dumps(presets, ensure_ascii=False))
        self._message(f"已删除方案「{name}」")

    def _message(self, message: str) -> None:
        self.status.setText(message)
        self.status.setVisible(bool(message))

    def _import(self) -> None:
        name, _ = QFileDialog.getOpenFileName(self, "导入文字文件", "", "文字文档 (*.txt *.md *.docx *.pdf)")
        if not name:
            return
        path = Path(name)
        try:
            self.text.setPlainText(read_speech_text(path))
        except (OSError, ValueError, KeyError, BadZipFile, ElementTree.ParseError, PdfReadError) as exc:
            self._message("读取文件失败 · " + str(exc))
        else:
            self.source_name = path.stem
            self.document_name.setText(path.name)
            self.document_name.setToolTip(str(path))
            self._message("")

    def _remember_gap(self) -> None:
        if self.previous_mode == "separate":
            self.separate_gap = self.gap.value()
        elif self.previous_mode == "natural":
            self.natural_gap = self.gap.value()

    def _update_voice_controls(self) -> None:
        neural = self.voice.currentData() != "windows"
        mode = self.mode.currentData()
        separate = mode == "separate"
        self.mode.setEnabled(neural)
        self.gap.setEnabled(neural)
        self.gap_slider.setEnabled(neural)
        self.hint.setText(
            "英文独立发音，生成后可逐词调整停顿。中文使用系统音色。"
            if neural and separate
            else "英文连续朗读，保留语调。中文使用系统音色。"
            if neural
            else "使用系统中英文音色，仅可调整语速。"
        )
        self.gap_label.setText("词间停顿" if separate else "额外词间停顿")
        self.gap.setSpecialValueText("" if separate else "自然停顿")
        self.gap.setToolTip("两个独立发音之间的停顿。" if separate else "在连续朗读的单词间加留白。")
        if mode != self.previous_mode:
            self._remember_gap()
            self.gap.setValue(self.separate_gap if separate else self.natural_gap)
            self.previous_mode = mode

    def _options(self) -> SpeechOptions:
        voice = self.voice.currentData()
        return SpeechOptions(
            voice=voice,
            speed=self.speed.value(),
            word_gap_ms=self.gap.value() if voice != "windows" else 0,
            separate_words=voice != "windows" and self.mode.currentData() == "separate",
        )

    def _speak(self) -> None:
        if self.job is not None:
            return
        self.player.stop()
        selected = self.selection_only.isChecked()
        text = self._selection() if selected else self.text.toPlainText()
        if not text.strip():
            self._message("请先输入文字或导入文件。")
            return
        filename = self.source_name + (" - 选区" if selected else "") + ".wav"
        output, _ = QFileDialog.getSaveFileName(self, "保存朗读音频", filename, "WAV 音频 (*.wav)")
        if not output:
            return
        if not output.lower().endswith(".wav"):
            output += ".wav"
        self._remember_gap()
        options = self._options()
        self.library.set_preference("speech_voice", options.voice)
        self.library.set_preference("speech_speed", str(options.speed))
        self.library.set_preference("speech_mode", self.mode.currentData())
        self.library.set_preference("speech_word_gap", str(self.natural_gap))
        self.library.set_preference("speech_separate_gap", str(self.separate_gap))
        self.library.set_preference("speech_playlist", "1" if self.add_to_playlist.isChecked() else "0")
        self._start_job(text, Path(output), options, preview=False)

    def _preview(self) -> None:
        if self.job is not None:
            return
        if self.player.isPlaying():
            self.player.stop()
            self._message("")
            return
        sample = _sample(self._selection().strip() or self.text.toPlainText())
        if not sample:
            self._message("请先输入文字或导入文件。")
            return
        options = self._options()
        if (sample, options) == self.preview_key and self.preview_path:
            self._play_sample()
            return
        self.player.stop()
        self.player.setSource(QUrl())
        self.preview_key = None
        self.preview_path = None
        path = Path(self.preview_folder.name) / "sample.wav"
        self._start_job(sample, path, options, preview=True)

    def _start_job(self, text: str, path: Path, options: SpeechOptions, *, preview: bool) -> None:
        self.preview_pending = preview
        self.job = SpeechJob(text, path, options, self)
        self.job.generated.connect(self._generated)
        self.job.failed.connect(self._failed)
        self.job.finished.connect(self._finished)
        self._busy(True)
        self._message("正在合成试听片段…" if preview else "正在本地生成朗读音频…")
        self.job.start()

    def _busy(self, active: bool) -> None:
        for control in (
            self.generate,
            self.cancel,
            self.preview,
            self.import_document,
            self.settings,
            self.add_to_playlist,
        ):
            control.setEnabled(not active)
        self.text.setReadOnly(active)
        self.selection_only.setEnabled(not active and bool(self._selection().strip()))
        self.progress.setVisible(active)

    def _generated(self, path: Path) -> None:
        if self.preview_pending:
            self.preview_path = path
            self.preview_key = self.job.text, self.job.options
        else:
            self.output = path

    def _failed(self, message: str) -> None:
        self._message(message)

    def _finished(self) -> None:
        self.job.deleteLater()
        self.job = None
        if self.output is not None:
            self.accept()
            return
        self._busy(False)
        if self.preview_pending and self.preview_path:
            self._play_sample()
        self.preview_pending = False

    def _play_sample(self) -> None:
        if self.parent() is not None and hasattr(self.parent(), "player"):
            self.parent().player.pause()
        self.player.setSource(QUrl.fromLocalFile(str(self.preview_path)))
        self._message("试听  ·  " + self.preview_key[0])
        self.player.play()

    def _playback_state(self, state) -> None:
        playing = state == QMediaPlayer.PlaybackState.PlayingState
        self.preview.setIcon(icon("pause" if playing else "play", colors(self).accent))
        if playing:
            self.preview.setText("停止试听")
        else:
            self._update_stats()
            if self.status.text().startswith("试听  ·"):
                self._message("")

    def _playback_error(self, _error, message: str) -> None:
        self._message("无法试听 · " + message)

    def done(self, result: int) -> None:
        if self.job is not None:
            return
        self.player.stop()
        self.player.setSource(QUrl())
        self.preview_folder.cleanup()
        super().done(result)


def reproduce_legacy_timings(path: Path, cues: list[TranscriptSegment]) -> list[TranscriptSegment] | None:
    """Trust voice events only when the installed voices reproduce the original PCM exactly."""
    with TemporaryDirectory(prefix="wordline-align-") as directory:
        candidate = Path(directory) / "reference.wav"
        try:
            aligned = _render_speech("".join(cue.text for cue in cues), candidate, 22_050)
        except (RuntimeError, OSError, ValueError):
            return None
        if [(c.start_ms, c.end_ms, c.text) for c in aligned] != [(c.start_ms, c.end_ms, c.text) for c in cues]:
            return None
        with wave.open(str(path), "rb") as original, wave.open(str(candidate), "rb") as reference:
            if original.getparams() != reference.getparams():
                return None
            while data := original.readframes(65536):
                if data != reference.readframes(65536):
                    return None
        return aligned
