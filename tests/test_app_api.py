import pytest

from karavoka.app import create_app

from .conftest import RICKROLL_ID, RICKROLL_URL


class FakePipeline:
    def __init__(self, store=None):
        self.enqueued = []
        self.store = store

    def enqueue(self, track_id):
        self.enqueued.append(track_id)
        return True

    def recover(self):
        return 0

    def regroup(self, track_id, grouping_overrides):
        raise FileNotFoundError(f"transcription missing for {track_id}")

    def remove(self, track_id):
        if self.store is None:
            return False
        return self.store.delete(track_id)


@pytest.fixture()
def app(config, store):
    fake = FakePipeline(store)
    app = create_app(config=config, store=store, pipeline=fake, recover=False)
    app.config["fake_pipeline"] = fake
    return app


@pytest.fixture()
def client(app):
    return app.test_client()


def test_health(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.get_json() == {"status": "ok"}


def test_index_page_renders(client):
    response = client.get("/")
    assert response.status_code == 200
    assert b"add-url" in response.data


def test_track_page_renders(client, store):
    store.create(RICKROLL_URL, RICKROLL_ID)
    assert client.get(f"/track/{RICKROLL_ID}").status_code == 200
    assert client.get("/track/missing").status_code == 404


def test_create_track_rejects_non_youtube(client):
    assert client.post("/api/tracks", json={"url": "https://vimeo.com/123"}).status_code == 400
    assert client.post("/api/tracks", json={}).status_code == 400


def test_create_track_queues_and_dedups(client, store, app):
    response = client.post("/api/tracks", json={"url": RICKROLL_URL})
    assert response.status_code == 201
    body = response.get_json()
    assert body["track"]["id"] == RICKROLL_ID
    assert body["track"]["status"] == "queued"
    assert app.config["fake_pipeline"].enqueued == [RICKROLL_ID]
    again = client.post("/api/tracks", json={"url": RICKROLL_URL})
    assert again.get_json()["track"]["id"] == RICKROLL_ID
    assert len(app.config["fake_pipeline"].enqueued) == 2


def test_status_endpoint_reports_progress(client, store):
    track = store.create(RICKROLL_URL, RICKROLL_ID)
    store.update(track.id, status="processing", stage="download", stage_progress=40.0, detail="downloading 40%")
    body = client.get(f"/api/tracks/{track.id}/status").get_json()
    assert body["status"] == "processing"
    assert body["stage"] == "download"
    assert body["overall_progress"] == 10.0
    assert body["detail"] == "downloading 40%"
    assert client.get("/api/tracks/nope/status").status_code == 404


def test_get_track_includes_karaoke_and_media(client, store):
    track = store.create(RICKROLL_URL, RICKROLL_ID)
    store.save_yaml(
        track.id,
        "karaoke.yaml",
        {"lines": [{"start": 0, "end": 1, "speaker": "SPEAKER_00", "words": [{"w": "hi", "start": 0, "end": 1}]}]},
    )
    body = client.get(f"/api/tracks/{track.id}").get_json()["track"]
    assert body["karaoke"]["lines"][0]["words"][0]["w"] == "hi"
    assert body["variants"] == []
    assert body["media_urls"] == {}


def test_media_urls_honor_forwarded_prefix(app, client, store):
    track = store.create(RICKROLL_URL, RICKROLL_ID)
    media = store.media_dir(track.id)
    media.mkdir(parents=True, exist_ok=True)
    (media / "vocals.mp4").write_bytes(b"")

    plain = client.get(f"/api/tracks/{track.id}").get_json()["track"]
    assert plain["media_urls"]["vocals"] == f"/api/tracks/{track.id}/media/vocals"

    mounted = client.get(
        f"/api/tracks/{track.id}", headers={"X-Forwarded-Prefix": "/60ce"}
    ).get_json()["track"]
    assert mounted["media_urls"]["vocals"] == f"/60ce/api/tracks/{track.id}/media/vocals"


def test_put_karaoke_merges_styling(client, store):
    track = store.create(RICKROLL_URL, RICKROLL_ID)
    store.save_yaml(
        track.id,
        "karaoke.yaml",
        {
            "styling": {"alpha": 0.9, "font_scale": 0.075},
            "speakers": {"SPEAKER_00": {"base_color": "#fff", "active_color": "#ffd54f"}},
            "lines": [],
        },
    )
    response = client.put(
        f"/api/tracks/{track.id}/karaoke",
        json={"styling": {"alpha": 0.5}, "speakers": {"SPEAKER_00": {"active_color": "#00ff00"}}},
    )
    assert response.status_code == 200
    karaoke = response.get_json()["karaoke"]
    assert karaoke["styling"]["alpha"] == 0.5
    assert karaoke["styling"]["font_scale"] == 0.075
    assert karaoke["speakers"]["SPEAKER_00"]["active_color"] == "#00ff00"
    assert karaoke["speakers"]["SPEAKER_00"]["base_color"] == "#fff"
    disk = store.load_yaml(track.id, "karaoke.yaml")
    assert disk["styling"]["alpha"] == 0.5
    assert client.put(f"/api/tracks/{RICKROLL_ID}x/karaoke", json={}).status_code == 404


def test_put_karaoke_before_generation_conflicts(client, store):
    track = store.create(RICKROLL_URL, RICKROLL_ID)
    assert client.put(f"/api/tracks/{track.id}/karaoke", json={"styling": {}}).status_code == 409


def test_regroup_without_transcription_conflicts(client, store):
    track = store.create(RICKROLL_URL, RICKROLL_ID)
    assert client.post(f"/api/tracks/{track.id}/regroup", json={}).status_code == 409


def test_delete_track_removes_entry_and_files(client, store, app):
    track = store.create(RICKROLL_URL, RICKROLL_ID)
    media = store.media_dir(track.id)
    media.mkdir(parents=True)
    (media / "instrumental.mp4").write_bytes(b"fake")
    response = client.delete(f"/api/tracks/{track.id}")
    assert response.status_code == 204
    assert not store.track_dir(track.id).exists()
    assert client.get(f"/api/tracks/{track.id}").status_code == 404
    assert client.get(f"/api/tracks/{track.id}/media/instrumental").status_code == 404
    assert all(t.id != track.id for t in store.list())
    assert client.delete(f"/api/tracks/{track.id}").status_code == 404


def test_media_serving_with_range(client, store):
    track = store.create(RICKROLL_URL, RICKROLL_ID)
    media = store.media_dir(track.id)
    media.mkdir(parents=True)
    payload = b"0123456789" * 100
    (media / "instrumental.mp4").write_bytes(payload)
    full = client.get(f"/api/tracks/{track.id}/media/instrumental")
    assert full.status_code == 200
    assert full.data == payload
    partial = client.get(f"/api/tracks/{track.id}/media/instrumental", headers={"Range": "bytes=0-99"})
    assert partial.status_code == 206
    assert len(partial.data) == 100
    assert partial.headers["Content-Range"].startswith("bytes 0-99/")
    assert client.get(f"/api/tracks/{track.id}/media/original").status_code == 404
    assert client.get(f"/api/tracks/{track.id}/media/bogus").status_code == 404


MOUNT = {"X-Forwarded-Prefix": "/60ce"}


def _walk_strings(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from _walk_strings(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk_strings(value)


def test_pages_fully_prefix_aware(client, store):
    """Under a reverse-proxy path mount (/60ce) no page may leak unprefixed
    root-absolute asset/link refs, and the JS base meta carries the prefix."""
    track = store.create(RICKROLL_URL, RICKROLL_ID)
    for path in ("/", f"/track/{track.id}", f"/track/{track.id}/edit"):
        html = client.get(path, headers=MOUNT).get_data(as_text=True)
        assert 'content="/60ce"' in html, f"{path}: base meta missing the prefix"
        for bad in ('"/static', '"/api', "from \"/static", 'href="/"'):
            assert bad not in html, f"{path}: unprefixed ref {bad!r} leaked"
        assert "/60ce/static/js/" in html, f"{path}: assets not prefixed"


def test_api_payloads_fully_prefix_aware(client, store):
    """Every absolute URL a payload carries must sit under the mount."""
    track = store.create(RICKROLL_URL, RICKROLL_ID)
    media = store.media_dir(track.id)
    media.mkdir(parents=True, exist_ok=True)
    (media / "vocals.mp4").write_bytes(b"")
    for path in ("/api/tracks", f"/api/tracks/{track.id}"):
        doc = client.get(path, headers=MOUNT).get_json()
        leaked = [s for s in _walk_strings(doc) if s.startswith("/") and not s.startswith("/60ce")]
        assert leaked == [], f"{path}: unprefixed absolute URLs leaked: {leaked}"


def test_track_payload_exposes_queue_position(config, store):
    from karavoka.app import create_app

    class QueueFake(FakePipeline):
        def queue_position(self, track_id: str):
            return 3

    app = create_app(config=config, store=store, pipeline=QueueFake(store), recover=False)
    client = app.test_client()
    track = store.create(RICKROLL_URL, RICKROLL_ID)
    body = client.get(f"/api/tracks/{track.id}").get_json()["track"]
    assert body["queue_position"] == 3
    status = client.get(f"/api/tracks/{track.id}/status").get_json()
    assert status["queue_position"] == 3
