from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from PySide6.QtCore import QRect, QSize, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QCompleter,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from shadowing_player.studio.coast import cover_art
from shadowing_player.studio.desk import text, tool
from shadowing_player.studio.library import Playlist, StudyLibrary
from shadowing_player.studio.theme import colors, icon, Picker
from shadowing_player.studio.transcript_view import clock


_ACTIVE = Qt.ItemDataRole.UserRole + 1
_HISTORY = Qt.ItemDataRole.UserRole + 2
_VIDEO = {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".m4v", ".mpg", ".mpeg", ".ts"}


def playlist_details(parent, heading, playlists, current=None):
    dialog = QDialog(parent)
    dialog.setWindowTitle(heading)
    dialog.setMinimumWidth(340)
    layout = QFormLayout(dialog)
    title = QLineEdit(current.name if current else "")
    title.setPlaceholderText("列表名称")
    title.selectAll()
    category = QLineEdit(current.category if current else "")
    category.setPlaceholderText("输入分类，或留空")
    choices = sorted({p.category for p in playlists if p.category}, key=str.casefold)
    if choices:
        completer = QCompleter(choices, category)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        category.setCompleter(completer)
    layout.addRow("名称", title)
    layout.addRow("分类", category)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
    save = buttons.button(QDialogButtonBox.StandardButton.Save)
    save.setText("保存")
    buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
    save.setEnabled(bool(title.text().strip()))
    title.textChanged.connect(lambda value: save.setEnabled(bool(value.strip())))
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addRow(buttons)
    result = dialog.exec()
    dialog.deleteLater()
    if result == QDialog.DialogCode.Accepted and title.text().strip():
        return title.text().strip(), category.text().strip()
    return None


class _FileRow(QStyledItemDelegate):
    """Draw just the visible rows. File information comes from the local listening journal."""

    def __init__(self, view):
        super().__init__(view)
        self.view = view
        self.covers = [cover_art(i, 40) for i in range(3)]

    def sizeHint(self, option, index):
        return QSize(120, 58)

    def paint(self, painter, option, index):
        c = colors(self.view)
        raw_path = index.data(Qt.ItemDataRole.UserRole)
        if not raw_path:
            return super().paint(painter, option, index)
        path, active = Path(raw_path), index.data(_ACTIVE)
        rect = option.rect.adjusted(0, 1, -2, -1)
        selected = option.state & QStyle.StateFlag.State_Selected
        hover = option.state & QStyle.StateFlag.State_MouseOver
        painter.save()
        painter.setClipRect(rect)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.setPen(Qt.PenStyle.NoPen)
        if active or selected or hover:
            painter.setBrush(QColor(c.soft if active or selected else c.base))
            painter.drawRoundedRect(rect, 9, 9)
        if selected:
            painter.setBrush(QColor(c.accent))
            painter.drawRoundedRect(rect.left(), rect.top() + 12, 3, 32, 1, 1)
        x, y = rect.left() + 5, rect.top()
        font = painter.font()
        font.setPixelSize(11)
        painter.setFont(font)
        painter.setPen(QColor(c.muted))
        if active:
            icon("bars", c.accent, 16).paint(painter, x + 5, y + 20, 16, 16)
        else:
            painter.drawText(QRect(x, y, 26, 56), Qt.AlignmentFlag.AlignCenter, str(index.row() + 1))
        x += 30
        painter.drawPixmap(x, y + 8, self.covers[index.row() % 3])
        x += 51
        duration = index.data(_HISTORY)
        right = rect.right() - 34
        if duration:
            pos, total = duration
            value = clock(total)
            d_width = painter.fontMetrics().horizontalAdvance(value)
            painter.drawText(QRect(right - d_width, y + 9, d_width, 19), Qt.AlignmentFlag.AlignCenter, value)
            right -= d_width + 12
            if pos > 0:
                painter.fillRect(x - 47, y + 42, 32, 3, QColor("#f4faf8"))
                painter.fillRect(x - 47, y + 42, min(32, round(32 * pos / total)), 3, QColor("#128474"))
        font.setPixelSize(14)
        font.setWeight(font.Weight.DemiBold if active else font.Weight.Medium)
        painter.setFont(font)
        painter.setPen(QColor(c.accent if active else c.ink))
        width = max(1, right - x)
        painter.drawText(
            QRect(x, y + 6, width, 23),
            Qt.AlignmentFlag.AlignVCenter,
            painter.fontMetrics().elidedText(path.stem, Qt.TextElideMode.ElideRight, width),
        )
        font.setPixelSize(11)
        font.setWeight(font.Weight.Normal)
        painter.setFont(font)
        painter.setPen(QColor(c.muted))
        ext = path.suffix[1:].upper()
        name = "video" if path.suffix.lower() in _VIDEO else "audio"
        icon(name, c.muted, 13).paint(painter, x, y + 33, 13, 13)
        caption = "   ·   ".join(filter(None, [ext, path.parent.name]))
        width = max(1, rect.right() - x - 53)
        painter.drawText(
            QRect(x + 18, y + 29, width, 20),
            Qt.AlignmentFlag.AlignVCenter,
            painter.fontMetrics().elidedText(caption, Qt.TextElideMode.ElideRight, width),
        )
        icon("more", c.accent if hover else c.muted).paint(painter, rect.right() - 25, y + 19, 18, 18)
        painter.restore()


class PlaylistItems(QListWidget):
    order_changed = Signal(list)
    menu_requested = Signal(object, object)

    def __init__(self):
        super().__init__()
        self.setItemDelegate(_FileRow(self))
        self.setUniformItemSizes(True)
        self.setMouseTracking(True)
        self.setDragDropOverwriteMode(False)
        self.setDropIndicatorShown(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)
        self.history = {}
        self.empty = ""

    def load_history(self, library):
        try:
            with library.connection() as db:
                self.history = {
                    Path(path): (pos, total)
                    for path, pos, total in db.execute(
                        "SELECT path, position, duration FROM study_recent WHERE duration > 0 ORDER BY touched DESC LIMIT 250"
                    )
                }
        except sqlite3.OperationalError:
            # The app creates the journal separately. This panel is usable without it.
            self.history = {}

    def add_file(self, path, active):
        item = QListWidgetItem(path.name)
        item.setData(Qt.ItemDataRole.UserRole, str(path))
        item.setData(_ACTIVE, active)
        history = self.history.get(path)
        info = f"\n上次听到 {clock(history[0])} / {clock(history[1])}" if history else ""
        if history:
            item.setData(_HISTORY, history)
        item.setToolTip(str(path) + info)
        self.addItem(item)
        return item

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.empty:
            painter = QPainter(self.viewport())
            c = colors(self)
            rect = self.viewport().rect()
            if rect.height() >= 96:
                icon("queue", c.accent, 24).paint(
                    painter, rect.center().x() - 12, rect.center().y() - 38, 24, 24
                )
                rect.adjust(0, 24, 0, 0)
            painter.setPen(QColor(c.muted))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self.empty)
            painter.end()

    def _menu(self, point):
        item = self.itemAt(point)
        if item:
            self.setCurrentItem(item)
            self.menu_requested.emit(
                Path(item.data(Qt.ItemDataRole.UserRole)), self.viewport().mapToGlobal(point)
            )

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton and event.position().x() >= self.viewport().width() - 34:
            self._menu(event.position().toPoint())

    def dropEvent(self, event) -> None:
        super().dropEvent(event)
        if event.isAccepted():
            self.order_changed.emit(
                [Path(self.item(row).data(Qt.ItemDataRole.UserRole)) for row in range(self.count())]
            )


class PlaylistPanel(QWidget):
    add_media = Signal(int)
    play_media = Signal(object, int)
    changed = Signal()
    message = Signal(str)

    def __init__(self, library: StudyLibrary) -> None:
        super().__init__()
        self.library = library
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.active_media: Path | None = None
        self.active_queue: int | None = None
        self.lists: list[Playlist] = []
        self.paths: list[Path] = []
        saved = library.preference("selected_playlist", "")
        self.selected_id = int(saved) if saved.isdigit() else 0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(9)
        selector_row = QHBoxLayout()
        self.categories = Picker()
        self.categories.setAccessibleName("按分类筛选播放列表")
        self.categories.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.categories.setMinimumContentsLength(6)
        selector_row.addWidget(self.categories)
        self.list_search = QLineEdit()
        self.list_search.setPlaceholderText("搜索列表名称")
        self.list_search.setClearButtonEnabled(True)
        selector_row.addWidget(self.list_search, 1)
        layout.addLayout(selector_row)

        self.list_picker = Picker()
        self.list_picker.setAccessibleName("选择播放列表")
        self.list_picker.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        manage = QHBoxLayout()
        manage.addWidget(self.list_picker, 1)
        create = tool("新建", "add", lambda: self._edit_list(create=True), "")
        self.edit = tool("编辑", "", self._edit_list)
        self.delete = tool("删除", "", self._delete_list)
        self.edit.setToolTip("修改列表名称与分类")
        self.delete.setToolTip("删除列表，保留本地文件")
        for button in (create, self.edit, self.delete):
            manage.addWidget(button)
        layout.addLayout(manage)

        files = QHBoxLayout()
        self.item_search = QLineEdit()
        self.item_search.setPlaceholderText("搜索文件或文件夹")
        self.item_search.setClearButtonEnabled(True)
        files.addWidget(self.item_search, 1)
        self.total = text("", "minor")
        files.addWidget(self.total)
        self.sort = tool("排序", "tune", self._sort_menu)
        self.sort.setToolTip("按文件名排序或反转顺序")
        files.addWidget(self.sort)
        layout.addLayout(files)
        self.items = PlaylistItems()
        self.items.setAccessibleName("媒体条目，可拖动排序")
        self.items.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.items.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.items.setDropIndicatorShown(True)
        self.items.order_changed.connect(self._save_order)
        self.items.menu_requested.connect(self._file_menu)
        self.items.itemActivated.connect(lambda _: self._play())
        layout.addWidget(self.items, 1)

        controls = QHBoxLayout()
        self.add = tool("添加文件", "folder", lambda: self.add_media.emit(self.selected_id), "")
        self.play = tool("播放", "play", self._play, "primary")
        self.up = tool("上移", "", lambda: self._move(-1))
        self.down = tool("下移", "", lambda: self._move(1))
        self.remove = tool("移出", "", self._remove)
        self.remove.setToolTip("从列表移出选中文件，保留原文件")
        controls.addWidget(self.play)
        controls.addWidget(self.add)
        controls.addStretch()
        for button in (self.up, self.down, self.remove):
            controls.addWidget(button)
        layout.addLayout(controls)
        self.categories.currentIndexChanged.connect(self._filter_lists)
        self.list_search.textChanged.connect(self._filter_lists)
        self.list_picker.currentIndexChanged.connect(self._change_list)
        self.item_search.textChanged.connect(lambda: self._render_items(self._selected_path()))
        self.items.currentRowChanged.connect(self._select)
        self.refresh_lists()

    def refresh_lists(self, preferred: int | None = None) -> None:
        self.lists = self.library.playlists()
        if preferred is not None:
            self.selected_id = preferred
        if self.selected_id not in {item.id for item in self.lists}:
            self.selected_id = self.lists[0].id
        selected_category = self.categories.currentData()
        with QSignalBlocker(self.categories):
            self.categories.clear()
            self.categories.addItem("全部分类", None)
            for name in sorted({item.category for item in self.lists}, key=str.casefold):
                self.categories.addItem(name or "未分类", name)
            index = self.categories.findData(selected_category)
            self.categories.setCurrentIndex(max(0, index))
        self._filter_lists()

    def _filter_lists(self, *_event) -> None:
        category = self.categories.currentData()
        search = self.list_search.text().strip().casefold()
        visible = [
            item
            for item in self.lists
            if (category is None or item.category == category) and search in item.name.casefold()
        ]
        with QSignalBlocker(self.list_picker):
            self.list_picker.clear()
            for item in visible:
                self.list_picker.addItem(
                    item.name if not item.category else f"{item.category} · {item.name}", item.id
                )
            if visible:
                self.list_picker.setCurrentIndex(max(0, self.list_picker.findData(self.selected_id)))
        self._change_list()

    def _change_list(self, *_event) -> None:
        current = self.list_picker.currentData()
        if current is not None:
            if current != self.selected_id:
                with QSignalBlocker(self.item_search):
                    self.item_search.clear()
            self.selected_id = current
            self.library.set_preference("selected_playlist", str(current))
        self.refresh_items()

    def set_playing(self, path: Path | None, playlist_id: int | None) -> None:
        self.active_media, self.active_queue = path, playlist_id
        self.refresh_items(path)

    def refresh_items(self, selected: Path | None = None) -> None:
        current = self.list_picker.currentData()
        self.paths = self.library.playlist(current) if current is not None else []
        self.items.load_history(self.library)
        self._render_items(selected)
        self.changed.emit()

    def _render_items(self, selected=None):
        current = self.list_picker.currentData()
        search = self.item_search.text().strip().casefold()
        self.items.setDragDropMode(
            QAbstractItemView.DragDropMode.NoDragDrop if search else QAbstractItemView.DragDropMode.InternalMove
        )
        self.items.clear()
        for path in self.paths:
            if search not in str(path).casefold():
                continue
            now_playing = path == self.active_media and current == self.active_queue
            item = self.items.add_file(path, now_playing)
            if path == selected:
                self.items.setCurrentItem(item)
        if current is None:
            self.items.empty = "没有符合条件的列表，试试其他分类"
        elif not self.paths:
            self.items.empty = "点击「添加文件」，开始整理这份列表"
        else:
            self.items.empty = "" if self.items.count() else "没有匹配的文件"
        self.items.viewport().update()
        count = len(self.paths)
        self.total.setText(f"{self.items.count()} / {count} 项" if search else f"{count} 项")
        self.sort.setEnabled(count > 1 and not search)
        self._select(self.items.currentRow())
        for button in (self.edit, self.delete, self.add):
            button.setEnabled(current is not None)

    def _sort_menu(self):
        menu = QMenu(self)
        asc = menu.addAction("文件名升序")
        desc = menu.addAction("文件名降序")
        menu.addSeparator()
        reverse = menu.addAction("反转当前顺序")
        chosen = menu.exec(self.sort.mapToGlobal(self.sort.rect().bottomLeft()))
        if chosen == reverse:
            self._save_order(self.paths[::-1])
        elif chosen in (asc, desc):

            def filename(path):
                return [
                    int(piece) if piece.isdecimal() else piece
                    for piece in re.split(r"(\d+)", path.name.casefold())
                ]

            self._save_order(sorted(self.paths, key=filename, reverse=chosen == desc))
        menu.deleteLater()

    def _file_menu(self, path, point):
        menu = QMenu(self)
        menu.addAction("播放", self._play)
        copies = menu.addMenu("添加到其他列表")
        for playlist in self.lists:
            if playlist.id != self.selected_id:
                caption = " · ".join(filter(None, [playlist.category, playlist.name])).replace("&", "&&")
                copies.addAction(caption, lambda checked=False, p=playlist: self._copy(path, p))
        copies.setEnabled(bool(copies.actions()))
        menu.addSeparator()
        menu.addAction("移到最前", lambda: self._relocate(path, first=True))
        menu.addAction("移到最后", lambda: self._relocate(path, first=False))
        menu.addSeparator()
        menu.addAction("从列表移出", self._remove)
        menu.exec(point)
        menu.deleteLater()

    def _copy(self, path, playlist):
        if path in self.library.playlist(playlist.id):
            self.message.emit(f"「{playlist.name}」中已有该文件")
            return
        self.library.add_to_playlist(playlist.id, [path])
        self.message.emit(f"已添加到「{playlist.name}」")
        self.changed.emit()

    def _relocate(self, path, *, first):
        paths = [item for item in self.paths if item != path]
        paths.insert(0 if first else len(paths), path)
        self._save_order(paths)

    def _selected_path(self) -> Path | None:
        item = self.items.currentItem()
        return Path(item.data(Qt.ItemDataRole.UserRole)) if item is not None else None

    def _select(self, row: int) -> None:
        reorder = not self.item_search.text().strip()
        self.play.setEnabled(row >= 0)
        self.remove.setEnabled(row >= 0)
        self.up.setEnabled(reorder and row > 0)
        self.down.setEnabled(reorder and 0 <= row < len(self.paths) - 1)

    def _play(self) -> None:
        path = self._selected_path()
        if path is not None:
            self.play_media.emit(path, self.selected_id)

    def _move(self, offset: int) -> None:
        row = self.items.currentRow()
        paths = list(self.paths)
        if not self.item_search.text().strip() and 0 <= row < len(paths) and 0 <= row + offset < len(paths):
            paths[row], paths[row + offset] = paths[row + offset], paths[row]
            self._save_order(paths)

    def _save_order(self, paths: list[Path]) -> None:
        selected = self._selected_path()
        try:
            self.library.reorder_playlist(self.selected_id, paths)
        except (ValueError, sqlite3.Error):
            self.message.emit("保存排序失败，请重试。")
        self.refresh_items(selected)

    def _remove(self) -> None:
        path = self._selected_path()
        if path is not None:
            self.library.remove_from_playlist(self.selected_id, path)
            self.refresh_items()

    def _edit_list(self, *, create: bool = False) -> None:
        current = next((item for item in self.lists if item.id == self.selected_id), None)
        result = playlist_details(
            self, "新建播放列表" if create else "编辑播放列表", self.lists, None if create else current
        )
        if result:
            try:
                self.selected_id = self.library.save_playlist(*result, None if create else current.id)
            except sqlite3.IntegrityError:
                self.message.emit("这个分类中已存在同名列表。")
                return
            with (
                QSignalBlocker(self.categories),
                QSignalBlocker(self.list_search),
                QSignalBlocker(self.item_search),
            ):
                self.categories.setCurrentIndex(0)
                self.list_search.clear()
                self.item_search.clear()
            self.refresh_lists()

    def _delete_list(self) -> None:
        current = next((item for item in self.lists if item.id == self.selected_id), None)
        if (
            current is not None
            and QMessageBox.question(
                self,
                "删除播放列表",
                f"删除「{current.name}」？原始音频和视频文件会保留。",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            == QMessageBox.StandardButton.Yes
        ):
            self.library.delete_playlist(current.id)
            self.refresh_lists()
