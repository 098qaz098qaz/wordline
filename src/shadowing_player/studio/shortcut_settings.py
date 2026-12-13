"""Record keyboard sequences and mouse buttons for player actions."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QKeySequenceEdit,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
    QScrollArea,
)


KEYS = {
    "import": ("导入媒体", "Ctrl+O"),
    "bookmarks": ("打开标签", "Ctrl+B"),
    "play": ("播放或暂停", "Space"),
    "previous": ("上一句", "Left"),
    "next": ("下一句", "Right"),
    "speech": ("打开文字转语音", "Ctrl+T"),
    "export_speech": ("生成语音 WAV", "Ctrl+Return"),
    "word": ("复听鼠标下或当前单词", "Ctrl+Shift+P"),
    "pauses": ("进入或退出逐词停顿编辑", "Ctrl+Shift+G"),
    "bulk_pauses": ("打开整段停顿", ""),
    "search": ("搜索字幕", "Ctrl+F"),
    "practice": ("听写训练", "Ctrl+D"),
    "notes": ("随听笔记", "Ctrl+N"),
    "rehearse": ("留白跟读", "Ctrl+R"),
    "immersive": ("专注模式", "F11"),
}
MODIFIERS = {
    "ctrl": ("Ctrl", Qt.KeyboardModifier.ControlModifier),
    "shift": ("Shift", Qt.KeyboardModifier.ShiftModifier),
    "alt": ("Alt", Qt.KeyboardModifier.AltModifier),
    "meta": ("Win", Qt.KeyboardModifier.MetaModifier),
}
BUTTONS = {
    Qt.MouseButton.LeftButton: "左键",
    Qt.MouseButton.RightButton: "右键",
    Qt.MouseButton.MiddleButton: "中键",
    Qt.MouseButton.XButton1: "侧键 1",
    Qt.MouseButton.XButton2: "侧键 2",
}
MODIFIER_MASK = (
    Qt.KeyboardModifier.ControlModifier
    | Qt.KeyboardModifier.ShiftModifier
    | Qt.KeyboardModifier.AltModifier
    | Qt.KeyboardModifier.MetaModifier
)
PORTABLE = QKeySequence.SequenceFormat.PortableText


def mouse_code(button, modifiers) -> str:
    return f"mouse:{button.value}:{(modifiers & MODIFIER_MASK).value}"


def mouse_parts(value: str):
    if value.startswith("mouse:"):
        try:
            _, button, modifiers = value.split(":")
            button = Qt.MouseButton(int(button))
            modifiers = Qt.KeyboardModifier(int(modifiers))
            if button in BUTTONS and modifiers == modifiers & MODIFIER_MASK:
                return button, modifiers
        except ValueError:
            pass
    return None


def caption(value: str) -> str:
    if parts := mouse_parts(value):
        button, modifiers = parts
        labels = [label for label, mod in MODIFIERS.values() if modifiers & mod]
        return " + ".join([*labels, BUTTONS[button]])
    return QKeySequence.fromString(value, PORTABLE).toString()


def shortcut_caption(library, name: str) -> str:
    return caption(library.preference("key_" + name, KEYS[name][1]))


def word_mouse(library) -> str:
    raw = library.preference("word_mouse", "")
    if mouse_parts(raw):
        return raw
    modifiers = Qt.KeyboardModifier.NoModifier
    for name in library.preference("word_click_modifier", "shift").split("+"):
        if name in MODIFIERS:
            modifiers |= MODIFIERS[name][1]
    return mouse_code(Qt.MouseButton.LeftButton, modifiers or Qt.KeyboardModifier.ShiftModifier)


class MouseBinding(QObject):
    """A shortcut scoped to one window, including its nonmodal child controls."""

    def __init__(self, owner, parts, callback):
        super().__init__(owner)
        self.owner = owner
        self.parts = parts
        self.callback = callback
        self.enabled = True
        QApplication.instance().installEventFilter(self)

    def setEnabled(self, enabled) -> None:
        self.enabled = enabled

    def eventFilter(self, receiver, event) -> bool:
        if (
            not self.enabled
            or event.type()
            not in (
                QEvent.Type.MouseButtonPress,
                QEvent.Type.MouseButtonRelease,
                QEvent.Type.MouseButtonDblClick,
            )
            or not isinstance(receiver, QWidget)
            or receiver.window() is not self.owner
        ):
            return False
        if (event.button(), event.modifiers() & MODIFIER_MASK) != self.parts:
            return False
        if event.type() == QEvent.Type.MouseButtonRelease:
            self.callback()
        return True


def shortcut(owner, library, name, callback):
    value = library.preference("key_" + name, KEYS[name][1])
    if parts := mouse_parts(value):
        return MouseBinding(owner, parts, callback)
    key = QKeySequence.fromString(value, PORTABLE)
    binding = QShortcut(owner)
    binding.activated.connect(callback)
    keys = [key]
    if key.toString(PORTABLE) in ("Ctrl+Return", "Ctrl+Enter"):
        keys = [QKeySequence("Ctrl+Return"), QKeySequence("Ctrl+Enter")]
    binding.setKeys(keys)
    binding.setAutoRepeat(name in ("previous", "next"))
    return binding


class CaptureField(QKeySequenceEdit):
    mouse_recorded = Signal(str)
    cancelled = Signal()

    def __init__(self, mouse_only):
        super().__init__()
        self.mouse_only = mouse_only
        self.setMaximumSequenceLength(3)
        self.line_edit = self.findChild(QLineEdit, "qt_keysequenceedit_lineedit")
        if self.line_edit is not None:
            self.line_edit.setPlaceholderText("等待鼠标输入…" if mouse_only else "等待键盘或鼠标输入…")
            self.line_edit.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAccessibleName("等待快捷键输入")

    def mousePressEvent(self, event) -> None:
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() in BUTTONS:
            self.mouse_recorded.emit(mouse_code(event.button(), event.modifiers()))
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape and not event.modifiers():
            self.cancelled.emit()
            event.accept()
        elif self.mouse_only:
            event.accept()
        else:
            super().keyPressEvent(event)


class RecordDialog(QDialog):
    def __init__(self, parent, name, mouse_only=False) -> None:
        super().__init__(parent)
        self.setWindowTitle("录入快捷键")
        self.result_value = None
        self.mouse_only = mouse_only
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(name))
        layout.addWidget(
            QLabel(
                "在下框点击鼠标键，可同时按住修饰键。"
                if mouse_only
                else "按键盘，或在下框点击准备绑定的鼠标键。"
            )
        )
        self.capture = CaptureField(mouse_only)
        self.capture.editingFinished.connect(self._keyboard)
        self.capture.mouse_recorded.connect(self._mouse)
        self.capture.cancelled.connect(self.reject)
        layout.addWidget(self.capture)
        self.note = QLabel()
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        if not mouse_only:
            clear = buttons.addButton("清除绑定", QDialogButtonBox.ButtonRole.ActionRole)
            clear.clicked.connect(lambda: self._record(""))
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(365, self.sizeHint().height())
        self.capture.setFocus()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() in BUTTONS:
            self._mouse(mouse_code(event.button(), event.modifiers()))
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _record(self, value) -> None:
        self.result_value = value
        self.accept()

    def _keyboard(self) -> None:
        value = self.capture.keySequence().toString(PORTABLE)
        if value and not self.mouse_only:
            self._record(value)

    def _mouse(self, value) -> None:
        button, modifiers = mouse_parts(value)
        if not modifiers and (
            button == Qt.MouseButton.LeftButton
            or (button == Qt.MouseButton.RightButton and not self.mouse_only)
        ):
            self.note.setText(
                "普通左键用于点击控件，普通右键用于菜单。可加修饰键，或使用中键和侧键。"
                if not self.mouse_only
                else "普通左键的点读行为可在上一级单独设置。"
            )
            return
        self._record(value)


class ShortcutDialog(QDialog):
    def __init__(self, parent, library) -> None:
        super().__init__(parent)
        self.library = library
        self.setWindowTitle("快捷键设置")
        self.values = {name: library.preference("key_" + name, default) for name, (_, default) in KEYS.items()}
        self.values["word_mouse"] = word_mouse(library)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(10)
        title = QLabel("快捷键")
        title.setObjectName("section")
        layout.addWidget(title)
        layout.addWidget(QLabel("点击当前绑定，再按键盘或鼠标重新录入。"))
        search = QLineEdit()
        search.setPlaceholderText("按功能或快捷键查找")
        search.setClearButtonEnabled(True)
        layout.addWidget(search)
        scroller = QScrollArea()
        scroller.setWidgetResizable(True)
        container = QWidget()
        fields = QFormLayout(container)
        fields.setContentsMargins(2, 4, 10, 4)
        fields.setVerticalSpacing(8)
        self.buttons = {}
        for name, (label, _) in KEYS.items():
            fields.addRow(label, self._button(name, label))
        self.regular = QCheckBox("普通点击只播当前词")
        self.regular.setChecked(library.preference("word_click_default", "jump") == "word")
        fields.addRow(self.regular)
        self.modifier_label = QLabel()
        fields.addRow(self.modifier_label, self._button("word_mouse", "字幕单词的鼠标点读"))
        self.regular.toggled.connect(self._update_modifier_label)
        self._update_modifier_label()
        scroller.setWidget(container)
        container.setAutoFillBackground(False)
        layout.addWidget(scroller, 1)

        def filter_actions(query):
            query = query.strip().casefold()
            for name, button in self.buttons.items():
                title = fields.labelForField(button).text()
                fields.setRowVisible(button, query in (title + button.text()).casefold())
            fields.setRowVisible(self.regular, query in self.regular.text().casefold())

        search.textChanged.connect(filter_actions)
        self.note = QLabel()
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        controls = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.RestoreDefaults
        )
        controls.button(QDialogButtonBox.StandardButton.Save).setText("保存")
        controls.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        controls.button(QDialogButtonBox.StandardButton.RestoreDefaults).setText("恢复默认")
        controls.accepted.connect(self._save)
        controls.rejected.connect(self.reject)
        controls.button(QDialogButtonBox.StandardButton.RestoreDefaults).clicked.connect(self._defaults)
        layout.addWidget(controls)
        self.resize(500, min(660, self.screen().availableGeometry().height() - 70))

    def _button(self, name, label):
        button = QPushButton(caption(self.values[name]) or "未绑定")
        button.setAccessibleName(label)
        button.clicked.connect(lambda: self._capture(name, label))
        self.buttons[name] = button
        return button

    def _capture(self, name, label):
        if name == "word_mouse":
            label = self.modifier_label.text()
        capture = RecordDialog(self, label, name == "word_mouse")
        if capture.exec() == QDialog.DialogCode.Accepted:
            self.values[name] = capture.result_value
            self.buttons[name].setText(caption(self.values[name]) or "未绑定")
            self.note.clear()
        capture.deleteLater()

    def _update_modifier_label(self):
        self.modifier_label.setText("从该词继续播放" if self.regular.isChecked() else "只播放该词")

    def _defaults(self) -> None:
        for name, (_, default) in KEYS.items():
            self.values[name] = default
        self.values["word_mouse"] = mouse_code(Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier)
        self.regular.setChecked(False)
        self.note.clear()
        for name, button in self.buttons.items():
            button.setText(caption(self.values[name]) or "未绑定")

    def _save(self) -> None:
        keyboard = []
        mouse = {self.values["word_mouse"]: "字幕单词的鼠标点读"}
        for name, (label, _) in KEYS.items():
            value = self.values[name]
            if not value:
                continue
            if mouse_parts(value):
                if value in mouse:
                    self.note.setText(f"{label}与{mouse[value]}的鼠标绑定冲突。")
                    return
                mouse[value] = label
                continue
            key = QKeySequence(value.replace("Ctrl+Enter", "Ctrl+Return"))
            for used, other in keyboard:
                if (
                    key.matches(used) != QKeySequence.SequenceMatch.NoMatch
                    or used.matches(key) != QKeySequence.SequenceMatch.NoMatch
                ):
                    self.note.setText(f"{label}与{other}的快捷键冲突。")
                    return
            keyboard.append((key, label))
        for name in KEYS:
            self.library.set_preference("key_" + name, self.values[name])
        self.library.set_preference("word_click_default", "word" if self.regular.isChecked() else "jump")
        self.library.set_preference("word_mouse", self.values["word_mouse"])
        self.accept()
