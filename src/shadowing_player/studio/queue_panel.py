from pathlib import Path
import random
import sqlite3

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLineEdit,
    QMenu,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from shadowing_player.studio.desk import ClipLabel, text, tool
from shadowing_player.studio.playlist_panel import PlaylistItems, playlist_details


class QueuePanel(QWidget):
    play_file = Signal(object, object)
    manage = Signal()
    saved = Signal()
    message = Signal(str)

    def __init__(self, library) -> None:
        super().__init__()
        self.library = library
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.playlist_id = None
        self.current = None
        self.paths = []
        self.source_order = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(9)
        heading = QHBoxLayout()
        self.origin = ClipLabel("", "muted")
        heading.addWidget(self.origin, 1)
        manage = tool("管理列表", "folder", self.manage.emit)
        heading.addWidget(manage)
        layout.addLayout(heading)
        find = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索队列")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        find.addWidget(self.search, 1)
        self.locate = tool("当前", "bars", self._locate)
        self.locate.setToolTip("定位正在播放的文件")
        self.options = tool("", "more", self._options)
        self.options.setToolTip("调整队列顺序")
        self.options.setAccessibleName("队列操作")
        find.addWidget(self.locate)
        find.addWidget(self.options)
        layout.addLayout(find)
        self.items = PlaylistItems()
        self.items.setAccessibleName("本次队列，拖动排序，双击播放")
        self.items.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.items.order_changed.connect(self._reorder)
        self.items.menu_requested.connect(self._file_menu)
        self.items.itemActivated.connect(
            lambda item: self.play_file.emit(Path(item.data(Qt.ItemDataRole.UserRole)), self.playlist_id)
        )
        layout.addWidget(self.items, 1)
        footer = QHBoxLayout()
        self.hint = text("拖动调整本次顺序", "minor")
        footer.addWidget(self.hint, 1)
        self.save = tool("另存为列表", "save", self._save, "")
        footer.addWidget(self.save)
        layout.addLayout(footer)

    def sync(self, playlist_id, current, playlists) -> None:
        source = (
            self.library.playlist(playlist_id) if playlist_id is not None else ([current] if current else [])
        )
        if playlist_id != self.playlist_id or source != self.source_order:
            self.paths = list(source)
            self.source_order = list(source)
        self.playlist_id, self.current = playlist_id, current
        self.name = next((p.name for p in playlists if p.id == playlist_id), "当前文件")
        self.items.load_history(self.library)
        self._render(current)

    def _render(self, selected=None):
        self.origin.setText(f"{self.name}  ·  {len(self.paths)} 项")
        self.origin.setToolTip(self.origin.text())
        self.items.clear()
        for path in self.paths:
            item = self.items.add_file(path, path == self.current)
            if path == selected:
                self.items.setCurrentItem(item)
        self.save.setEnabled(bool(self.paths))
        self.locate.setEnabled(self.current in self.paths)
        self.options.setEnabled(len(self.paths) > 1 or self.paths != self.source_order)
        self._filter()

    def _filter(self) -> None:
        query = self.search.text().strip().casefold()
        self.items.setDragDropMode(
            QAbstractItemView.DragDropMode.NoDragDrop if query else QAbstractItemView.DragDropMode.InternalMove
        )
        count = 0
        for row in range(self.items.count()):
            item = self.items.item(row)
            item.setHidden(query not in item.text().casefold())
            count += int(not item.isHidden())
        if not self.paths:
            self.items.empty = "还没有待播内容，去「管理列表」添加文件"
        else:
            self.items.empty = "" if count else "没有匹配的文件"
        self.items.viewport().update()
        self.hint.setText(
            f"匹配 {count} 项"
            if query
            else ("本次队列已调整" if self.paths != self.source_order else "拖动排序，双击播放")
        )

    def _locate(self):
        self.search.clear()
        if self.current in self.paths:
            self.items.setCurrentRow(self.paths.index(self.current))
            self.items.scrollToItem(self.items.currentItem(), QAbstractItemView.ScrollHint.PositionAtCenter)

    def _reorder(self, paths) -> None:
        self.paths = list(paths)
        self._filter()

    def _options(self):
        menu = QMenu(self)
        start = self.paths.index(self.current) + 1 if self.current in self.paths else 0
        mix = menu.addAction("打乱后续顺序" if start else "打乱队列")
        mix.setEnabled(len(self.paths) - start > 1)
        reverse = menu.addAction("反转队列顺序")
        reverse.setEnabled(len(self.paths) > 1)
        menu.addSeparator()
        restore = menu.addAction("还原原列表顺序")
        restore.setEnabled(self.paths != self.source_order)
        chosen = menu.exec(self.options.mapToGlobal(self.options.rect().bottomLeft()))
        if chosen == mix:
            tail = self.paths[start:]
            random.shuffle(tail)
            if tail == self.paths[start:]:
                tail = tail[1:] + tail[:1]
            self.paths[start:] = tail
        elif chosen == reverse:
            self.paths.reverse()
        elif chosen == restore:
            self.paths = self.source_order.copy()
        if chosen:
            self._render(self.current)
        menu.deleteLater()

    def _file_menu(self, path, point):
        menu = QMenu(self)
        play = menu.addAction("立即播放")
        after = menu.addAction("设为下一项")
        after.setEnabled(path != self.current and self.current in self.paths)
        last = menu.addAction("移到队尾")
        last.setEnabled(path != self.paths[-1])
        menu.addSeparator()
        remove = menu.addAction("从本次队列移出")
        remove.setEnabled(path != self.current)
        chosen = menu.exec(point)
        if chosen == play:
            self.play_file.emit(path, self.playlist_id)
        elif chosen in (after, last, remove):
            self._place(path, "next" if chosen == after else "last" if chosen == last else "remove")
        menu.deleteLater()

    def _place(self, path, destination):
        if (
            path not in self.paths
            or (destination == "next" and self.current not in self.paths)
            or (destination in ("remove", "next") and path == self.current)
        ):
            return
        self.paths.remove(path)
        if destination == "next":
            self.paths.insert(self.paths.index(self.current) + 1, path)
        elif destination == "last":
            self.paths.append(path)
        self._render(self.current if destination == "remove" else path)

    def _save(self) -> None:
        paths = self.paths.copy()
        result = playlist_details(self, "另存为播放列表", self.library.playlists())
        if result:
            try:
                playlist_id = self.library.save_playlist(*result)
                self.library.add_to_playlist(playlist_id, paths)
            except sqlite3.Error:
                self.message.emit("保存失败，请检查列表名称后重试")
                return
            self.saved.emit()
            self.message.emit("已按当前顺序保存播放列表")
