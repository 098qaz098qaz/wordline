from shadowing_player.studio.desk import Journal
from shadowing_player.studio.library import StudyLibrary
from shadowing_player.studio.playlist_panel import PlaylistPanel
from shadowing_player.studio.queue_panel import QueuePanel


def test_temporary_order_and_removal_survive_playback_without_changing_source(qtbot, tmp_path, monkeypatch):
    db = StudyLibrary(tmp_path / "library.sqlite3")
    group = db.playlists()[0].id
    paths = [tmp_path / f"track-{n}.mp3" for n in range(5)]
    db.add_to_playlist(group, paths)
    panel = QueuePanel(db)
    qtbot.addWidget(panel)
    panel.resize(365, 380)
    panel.sync(group, paths[1], db.playlists())
    panel.show()
    panel._place(paths[0], "next")
    panel._place(paths[3], "remove")
    panel.sync(group, paths[0], db.playlists())
    assert panel.paths == [paths[1], paths[0], paths[2], paths[4]]
    assert db.playlist(group) == paths
    panel.search.setText("not found")
    assert panel.items.empty
    panel.locate.click()
    assert panel.items.currentRow() == 1 and not panel.items.empty
    monkeypatch.setattr("shadowing_player.studio.queue_panel.playlist_details", lambda *a: ("新列表", "听力"))
    with qtbot.waitSignal(panel.saved):
        panel.save.click()
    playlist = next(p for p in db.playlists() if p.category == "听力")
    assert db.playlist(playlist.id) == panel.paths


def test_media_list_filter_copy_move_and_saved_time(qtbot, tmp_path):
    db = StudyLibrary(tmp_path / "library.sqlite3")
    group = db.playlists()[0].id
    other = db.save_playlist("复习", "阅读")
    paths = [tmp_path / f"track-{n}.wav" for n in range(3)]
    db.add_to_playlist(group, paths)
    Journal(db).checkpoint(paths[0], group, 12000, 91000)
    panel = PlaylistPanel(db)
    qtbot.addWidget(panel)
    panel.resize(456, 380)
    panel.refresh_lists(group)
    panel.set_playing(paths[0], group)
    panel.show()
    assert "00:12 / 01:31" in panel.items.item(0).toolTip()
    panel.item_search.setText("track-2.")
    panel.items.setCurrentRow(0)
    assert not panel.sort.isEnabled() and not panel.up.isEnabled()
    target = next(p for p in db.playlists() if p.id == other)
    panel._copy(paths[2], target)
    panel._copy(paths[2], target)
    assert db.playlist(other) == [paths[2]]
    panel._relocate(paths[2], first=True)
    assert db.playlist(group) == [paths[2], paths[0], paths[1]]
    panel.item_search.clear()
    panel.items.setCurrentRow(1)
    panel.up.click()
    assert db.playlist(group) == [paths[0], paths[2], paths[1]]
