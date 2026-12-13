from types import SimpleNamespace

from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QFileDialog, QInputDialog

from shadowing_player.studio import speech
from shadowing_player.studio.library import StudyLibrary


def _studio(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(speech, "available", lambda: True)
    dialog = speech.SpeechDialog(None, StudyLibrary(tmp_path / "settings.sqlite3"))
    qtbot.addWidget(dialog)
    return dialog


def test_custom_voice_presets_and_windows_controls(qtbot, tmp_path, monkeypatch):
    dialog = _studio(qtbot, tmp_path, monkeypatch)
    dialog._apply_preset(("am_michael", "separate", .9, 265))
    settings = dialog._options()
    monkeypatch.setattr(QInputDialog, "getText", lambda *_: ("四级听写", True))
    dialog._save_preset()
    reopened = _studio(qtbot, tmp_path, monkeypatch)
    reopened._apply_preset(reopened._presets()["四级听写"])
    assert reopened._options() == settings
    assert reopened.gap_slider.value() == 265
    assert reopened.speed_slider.value() == 90
    reopened.mode.setCurrentIndex(reopened.mode.findData("natural"))
    assert reopened.gap.value() == 0
    reopened.mode.setCurrentIndex(reopened.mode.findData("separate"))
    assert reopened.gap.value() == 265
    reopened.voice.setCurrentIndex(reopened.voice.findData("windows"))
    assert not reopened.gap_slider.isEnabled() and not reopened.mode.isEnabled()
    assert reopened._options() == speech.SpeechOptions("windows", .9, 0, False)
    reopened._delete_preset("四级听写")
    assert not dialog._presets()


def test_export_selection_preserves_paragraphs_and_preview_is_temporary(qtbot, tmp_path, monkeypatch):
    dialog = _studio(qtbot, tmp_path, monkeypatch)
    calls = []
    monkeypatch.setattr(dialog, "_start_job", lambda text, path, options, preview:
                        calls.append(SimpleNamespace(text=text, path=path, preview=preview)))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(tmp_path / "part.wav"), ""))
    target = "Hello world.\n\n这里有中文。"
    dialog.text.setPlainText("Skip. " + target + " Skip.")
    cursor = dialog.text.textCursor()
    cursor.setPosition(6)
    cursor.setPosition(6 + len(target), QTextCursor.MoveMode.KeepAnchor)
    dialog.text.setTextCursor(cursor)
    assert "2 个英文词" in dialog.stats.text()
    assert "5 个汉字" in dialog.stats.text()
    dialog.selection_only.setChecked(True)
    dialog._preview()
    assert calls[-1].text == "Hello world." and calls[-1].preview
    assert calls[-1].path.parent.name.startswith("wordline-voice-")
    dialog._speak()
    assert calls[-1].text == target and not calls[-1].preview
    cursor.clearSelection()
    dialog.text.setTextCursor(cursor)
    assert not dialog.selection_only.isChecked()
    dialog._speak()
    assert calls[-1].text == dialog.text.toPlainText()
