import time

from karavoka.tracks import Track, TrackStore


def test_overall_progress_weights():
    track = Track(id="x", stage="download", stage_progress=50.0, status="processing")
    assert track.overall_progress() == 12.5
    track.stage, track.stage_progress = "separate", 50.0
    assert track.overall_progress() == 50.0
    track.stage, track.stage_progress = "remux", 100.0
    assert track.overall_progress() == 100.0
    track.status = "ready"
    assert track.overall_progress() == 100.0
    track.stage = ""
    track.status = "queued"
    assert track.overall_progress() == 0.0


def test_create_get_roundtrip(store: TrackStore):
    track = store.create("https://youtu.be/abc12345678", "abc12345678")
    assert track.status == "queued"
    loaded = store.get(track.id)
    assert loaded is not None and loaded.url == track.url
    assert store.get("missing") is None


def test_create_is_idempotent(store: TrackStore):
    first = store.create("https://youtu.be/abc12345678", "abc12345678")
    second = store.create("https://youtu.be/abc12345678", "abc12345678")
    assert first.id == second.id
    assert len(store.list()) == 1


def test_list_sorted_newest_first(store: TrackStore):
    older = store.create("https://youtu.be/older000000", "older000000")
    time.sleep(0.01)
    newer = store.create("https://youtu.be/newer000000", "newer000000")
    ids = [track.id for track in store.list()]
    assert ids.index(newer.id) < ids.index(older.id)


def test_update_persists(store: TrackStore):
    track = store.create("https://youtu.be/abc12345678", "abc12345678")
    store.update(track.id, status="processing", stage="download", stage_progress=42.0, title="Rick Astley")
    loaded = store.get(track.id)
    assert loaded is not None
    assert loaded.status == "processing"
    assert loaded.title == "Rick Astley"
    assert loaded.updated >= loaded.created


def test_yaml_roundtrip_unicode(store: TrackStore):
    track = store.create("https://youtu.be/abc12345678", "abc12345678")
    payload = {"title": "Песня — русские буквы", "lines": [{"words": [{"w": "привет"}]}]}
    store.save_yaml(track.id, "karaoke.yaml", payload)
    loaded = store.load_yaml(track.id, "karaoke.yaml")
    assert loaded is not None
    assert loaded["title"] == "Песня — русские буквы"
    assert loaded["lines"][0]["words"][0]["w"] == "привет"


def test_media_path_variants(store: TrackStore):
    track = store.create("https://youtu.be/abc12345678", "abc12345678")
    assert store.ready_variants(track.id) == []
    media = store.media_dir(track.id)
    media.mkdir(parents=True, exist_ok=True)
    for variant in ("original", "vocals", "instrumental"):
        (media / f"{variant}.mp4").write_bytes(b"fake")
    assert store.ready_variants(track.id) == ["original", "vocals", "instrumental"]
    assert store.media_path(track.id, "bogus") is None


def test_delete_removes_all_files(store: TrackStore):
    track = store.create("https://youtu.be/abc12345678", "abc12345678")
    track_dir = store.track_dir(track.id)
    (store.media_dir(track.id)).mkdir(parents=True, exist_ok=True)
    (store.media_dir(track.id) / "instrumental.mp4").write_bytes(b"x")
    assert store.delete(track.id) is True
    assert not track_dir.exists()
    assert store.get(track.id) is None
    assert store.delete(track.id) is False
