"""Listen, make room for a spoken response, then repeat or advance."""

from dataclasses import dataclass
from time import monotonic

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from .desk import text


@dataclass
class Rehearsal:
    index: int
    repeats: int
    fixed_seconds: float
    advance: bool
    attempt: int = 1
    deadline: float | None = None

    def wait_for_response(self, duration_ms, rate):
        seconds = self.fixed_seconds or max(1.2, duration_ms / (1000 * rate))
        self.deadline = monotonic() + seconds

    def next(self, total):
        self.deadline = None
        if self.attempt < self.repeats:
            self.attempt += 1
        elif self.advance and self.index + 1 < total:
            self.attempt = 1
            self.index += 1
        else:
            return False
        return True

    def caption(self):
        phase = "听原声" if self.deadline is None else f"轮到你读  {max(0, self.deadline - monotonic()):.1f} 秒"
        return f"{phase}   ·   第 {self.index + 1} 句   ·   {self.attempt} / {self.repeats} 遍"


class RehearsalDialog(QDialog):
    def __init__(self, parent, library, index):
        super().__init__(parent)
        self.setWindowTitle("留白跟读")
        self.library = library
        self.index = index
        layout = QVBoxLayout(self)
        layout.setSpacing(15)
        layout.setContentsMargins(25, 22, 25, 22)
        layout.addWidget(text(f"从第 {index + 1} 句开始跟读", "section"))
        layout.addWidget(text("先听原声，再留出时间自己读。全程不录音。", "muted"))
        form = QFormLayout()
        form.setVerticalSpacing(12)
        self.count = QSpinBox()
        self.count.setRange(1, 20)
        self.count.setValue(int(library.preference("shadow_repeats", "2")))
        self.count.setSuffix(" 遍")
        form.addRow("每句练习", self.count)
        self.pause_time = QDoubleSpinBox()
        self.pause_time.setRange(0.5, 60)
        self.pause_time.setSingleStep(0.5)
        self.pause_time.setDecimals(1)
        self.pause_time.setSuffix(" 秒")
        self.pause_time.setValue(float(library.preference("shadow_seconds", "3")))
        self.adaptive = QCheckBox("按本句实际播放时长留白")
        self.adaptive.setChecked(library.preference("shadow_auto", "1") == "1")
        self.adaptive.toggled.connect(self.pause_time.setDisabled)
        self.pause_time.setDisabled(self.adaptive.isChecked())
        form.addRow("跟读间隔", self.pause_time)
        form.addRow("", self.adaptive)
        self.advance = QCheckBox("练完自动进入下一句")
        self.advance.setChecked(library.preference("shadow_advance", "1") == "1")
        form.addRow("", self.advance)
        layout.addLayout(form)
        row = QHBoxLayout()
        row.addStretch()
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        start = QPushButton("开始跟读", objectName="primary")
        start.setDefault(True)
        start.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(start)
        layout.addLayout(row)
        self.setMinimumWidth(390)

    def session(self):
        for name, value in (
            ("shadow_repeats", self.count.value()),
            ("shadow_seconds", self.pause_time.value()),
            ("shadow_auto", int(self.adaptive.isChecked())),
            ("shadow_advance", int(self.advance.isChecked())),
        ):
            self.library.set_preference(name, str(value))
        return Rehearsal(
            self.index,
            self.count.value(),
            0 if self.adaptive.isChecked() else self.pause_time.value(),
            self.advance.isChecked(),
        )
