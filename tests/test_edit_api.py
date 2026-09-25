import pytest
import yaml

from karavoka.app import create_app
from karavoka.pipeline import Pipeline

from .conftest import RICKROLL_ID, RICKROLL_URL
from .test_pipeline import FakeLLM

KARAOKE = {
    "version": 2,
    "language": "en",
    "grouping": {"max_line_chars": 42, "min_words": 3, "break_gap": 2.0, "wide_space": 1.0},
    "speakers": {
        "SPEAKER_00": {"name": "Vocal", "base_color": "#fff", "active_color": "#ffd54f", "outline_color": "#000"}
    },
    "styling": {"alpha": 0.9},
    "lines": [
        {
            "start": 0.0,
            "end": 2.0,
            "speaker": "SPEAKER_00",
            "words": [
                {"w": "never", "start": 0.0, "end": 0.5},
                {"w": "gonna", "start": 0.6, "end": 1.0},
                {"w": "give", "start": 1.1, "end": 2.0},
            ],
        }
    ],
}


class FakePipeline:
    def __init__(self, store):
        self.store = store
        self.enqueued = []

    def enqueue(self, track_id):
        self.enqueued.append(track_id)
        return True

    def recover(self):
        return 0

    def remove(self, track_id):
        return self.store.delete(track_id)

    def regroup(self, track_id, grouping_overrides):
        raise FileNotFoundError("no transcription")

    def align_draft(self, track_id, mode="llm", max_line_chars=None):
        draft = self.store.load_yaml(track_id, "karaoke.edit.yaml")
        if draft is None:
            raise FileNotFoundError(f"no edit draft for {track_id}")
        if mode not in ("llm", "heuristic"):
            raise ValueError(f"unknown align mode: {mode}")
        draft["grouping"] = {**draft.get("grouping", {}), "source": mode, "max_line_chars": max_line_chars or 0}
        self.store.save_yaml(track_id, "karaoke.edit.yaml", draft)
        return draft


@pytest.fixture()
def app(config, store):
    app = create_app(config=config, store=store, pipeline=FakePipeline(store), recover=False)
    return app


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def track(store):
    track = store.create(RICKROLL_URL, RICKROLL_ID)
    store.save_yaml(track.id, "karaoke.yaml", yaml.safe_load(yaml.safe_dump(KARAOKE)))
    return track


def test_edit_start_get_put_cycle(client, store, track):
    assert client.post(f"/api/tracks/{track.id}/edit/start").status_code == 200
    draft = client.get(f"/api/tracks/{track.id}/edit")
    assert draft.status_code == 200
    assert draft.get_json()["karaoke"]["lines"][0]["words"][0]["w"] == "never"
    modified = draft.get_json()["karaoke"]
    modified["lines"][0]["words"][0]["w"] = "Never"
    put = client.put(f"/api/tracks/{track.id}/edit", json={"karaoke": modified})
    assert put.status_code == 200
    disk = store.load_yaml(track.id, "karaoke.edit.yaml")
    assert disk["lines"][0]["words"][0]["w"] == "Never"
    live = store.load_yaml(track.id, "karaoke.yaml")
    assert live["lines"][0]["words"][0]["w"] == "never"


def test_edit_put_rejects_bad_documents(client, track):
    client.post(f"/api/tracks/{track.id}/edit/start")
    bad = client.put(
        f"/api/tracks/{track.id}/edit", json={"karaoke": {"lines": [{"words": [{"w": "x", "start": 5, "end": 1}]}]}}
    )
    assert bad.status_code == 400
    assert "end before start" in bad.get_json()["error"]
    worse = client.put(f"/api/tracks/{track.id}/edit", json={"karaoke": {"lines": "nope"}})
    assert worse.status_code == 400


def test_edit_requires_draft(client, track):
    assert client.get(f"/api/tracks/{track.id}/edit").status_code == 404
    assert client.put(f"/api/tracks/{track.id}/edit", json={"karaoke": KARAOKE}).status_code == 404


def test_edit_start_requires_live_karaoke(client, store, track):
    store.delete(track.id)
    fresh = store.create(RICKROLL_URL, "fresh0000001")
    assert client.post(f"/api/tracks/{fresh.id}/edit/start").status_code == 409


def test_submit_swaps_and_backs_up(client, store, track):
    client.post(f"/api/tracks/{track.id}/edit/start")
    draft = client.get(f"/api/tracks/{track.id}/edit").get_json()["karaoke"]
    draft["lines"][0]["words"][0]["w"] = "NEVER"
    client.put(f"/api/tracks/{track.id}/edit", json={"karaoke": draft})
    result = client.post(f"/api/tracks/{track.id}/edit/submit").get_json()
    assert result["result"] == "swapped"
    assert store.load_yaml(track.id, "karaoke.yaml")["lines"][0]["words"][0]["w"] == "NEVER"
    assert not store.draft_path(track.id).exists()
    backups = store.list_backups(track.id)
    assert len(backups) == 1
    backup_content = yaml.safe_load((store.track_dir(track.id) / backups[0]["name"]).read_text())
    assert backup_content["lines"][0]["words"][0]["w"] == "never"


def test_submit_noop_when_unchanged(client, store, track):
    client.post(f"/api/tracks/{track.id}/edit/start")
    result = client.post(f"/api/tracks/{track.id}/edit/submit").get_json()
    assert result["result"] == "noop"
    assert not store.draft_path(track.id).exists()
    assert store.list_backups(track.id) == []


def test_cancel_discards_draft(client, store, track):
    client.post(f"/api/tracks/{track.id}/edit/start")
    assert client.post(f"/api/tracks/{track.id}/edit/cancel").get_json()["discarded"] is True
    assert not store.draft_path(track.id).exists()
    assert client.post(f"/api/tracks/{track.id}/edit/cancel").get_json()["discarded"] is False


def test_raw_roundtrip_and_validation(client, store, track):
    client.post(f"/api/tracks/{track.id}/edit/start")
    text = client.get(f"/api/tracks/{track.id}/edit/raw").get_data(as_text=True)
    assert "never" in text
    edited = text.replace("never", "NEVER")
    assert client.put(f"/api/tracks/{track.id}/edit/raw", data=edited).status_code == 200
    assert store.load_yaml(track.id, "karaoke.edit.yaml")["lines"][0]["words"][0]["w"] == "NEVER"
    broken = client.put(f"/api/tracks/{track.id}/edit/raw", data="lines: [unclosed")
    assert broken.status_code == 400
    assert "invalid YAML" in broken.get_json()["error"]


def test_history_restore_blocks_with_draft(client, store, track):
    client.post(f"/api/tracks/{track.id}/edit/start")
    draft = client.get(f"/api/tracks/{track.id}/edit").get_json()["karaoke"]
    draft["styling"]["alpha"] = 0.5
    client.put(f"/api/tracks/{track.id}/edit", json={"karaoke": draft})
    client.post(f"/api/tracks/{track.id}/edit/submit")
    backups = client.get(f"/api/tracks/{track.id}/edit/history").get_json()["backups"]
    assert len(backups) == 1
    client.post(f"/api/tracks/{track.id}/edit/start")
    blocked = client.post(f"/api/tracks/{track.id}/edit/history/{backups[0]['name']}/restore")
    assert blocked.status_code == 409
    client.post(f"/api/tracks/{track.id}/edit/cancel")
    restored = client.post(f"/api/tracks/{track.id}/edit/history/{backups[0]['name']}/restore")
    assert restored.get_json()["result"] == "restored"
    assert store.load_yaml(track.id, "karaoke.yaml")["styling"]["alpha"] == 0.9
    assert len(store.list_backups(track.id)) == 2


def test_restore_rejects_bad_names(client, track):
    assert client.post(f"/api/tracks/{track.id}/edit/history/meta.yaml/restore").status_code == 409
    missing = client.post(f"/api/tracks/{track.id}/edit/history/karaoke.99991231-235959.bak.yaml/restore")
    assert missing.status_code == 404


def test_edit_align_route(client, store, track):
    client.post(f"/api/tracks/{track.id}/edit/start")
    response = client.post(f"/api/tracks/{track.id}/edit/align")
    assert response.status_code == 200
    karaoke = response.get_json()["karaoke"]
    assert karaoke["grouping"]["source"] == "llm"
    assert store.load_yaml(track.id, "karaoke.edit.yaml")["grouping"]["source"] == "llm"
    assert client.post(f"/api/tracks/{RICKROLL_ID}x/edit/align").status_code == 404


def test_edit_align_route_modes_and_limit(client, store, track):
    client.post(f"/api/tracks/{track.id}/edit/start")
    response = client.post(f"/api/tracks/{track.id}/edit/align", json={"mode": "heuristic", "max_line_chars": 30})
    assert response.status_code == 200
    grouping = response.get_json()["karaoke"]["grouping"]
    assert grouping["source"] == "heuristic"
    assert grouping["max_line_chars"] == 30
    bad = client.post(f"/api/tracks/{track.id}/edit/align", json={"mode": "magic"})
    assert bad.status_code == 400
    bad_limit = client.post(f"/api/tracks/{track.id}/edit/align", json={"max_line_chars": "abc"})
    assert bad_limit.status_code == 400


def test_real_pipeline_align_draft_endpoint(config, store):
    real = Pipeline(store, config)
    real.llm = FakeLLM(response='{"lines": [[0, 1, 2]], "drops": []}')
    track = store.create(RICKROLL_URL, "alignhttp01")
    store.save_yaml(track.id, "karaoke.yaml", yaml.safe_load(yaml.safe_dump(KARAOKE)))
    store.save_yaml(track.id, "karaoke.edit.yaml", yaml.safe_load(yaml.safe_dump(KARAOKE)))
    draft = real.align_draft(track.id)
    assert draft["grouping"]["source"] == "llm"
    assert len(draft["lines"]) == 1
    assert draft["lines"][0]["words"][0]["w"] == "never"
    with pytest.raises(FileNotFoundError):
        real.align_draft("missingtrack0")


def test_real_pipeline_align_draft_persists_limit(config, store):
    real = Pipeline(store, config)
    real.llm = FakeLLM(response='{"lines": [[0, 1, 2]], "drops": []}')
    track = store.create(RICKROLL_URL, "alignlimi01")
    store.save_yaml(track.id, "karaoke.yaml", yaml.safe_load(yaml.safe_dump(KARAOKE)))
    store.save_yaml(track.id, "karaoke.edit.yaml", yaml.safe_load(yaml.safe_dump(KARAOKE)))
    result = real.align_draft(track.id, mode="heuristic", max_line_chars=18)
    assert result["grouping"]["max_line_chars"] == 18
    assert store.get(track.id).max_line_chars == 18
    negative = real.align_draft(track.id, mode="heuristic", max_line_chars=-3)
    assert negative["grouping"]["max_line_chars"] == 0
    assert store.get(track.id).max_line_chars == 0


def test_real_pipeline_align_draft_heuristic_preserves_word_fixes(config, store):
    real = Pipeline(store, config)
    track = store.create(RICKROLL_URL, "alignheur01", max_line_chars=24)
    draft = yaml.safe_load(yaml.safe_dump(KARAOKE))
    draft["lines"][0]["words"][1]["w"] = "gonna!"
    draft["lines"][0]["words"][1]["start"] = 0.55
    store.save_yaml(track.id, "karaoke.yaml", yaml.safe_load(yaml.safe_dump(KARAOKE)))
    store.save_yaml(track.id, "karaoke.edit.yaml", draft)
    result = real.align_draft(track.id, mode="heuristic")
    assert result["grouping"]["source"] == "heuristic"
    assert result["grouping"]["max_line_chars"] == 24
    words = [w["w"] for line in result["lines"] for w in line["words"]]
    assert "gonna!" in words
    fixed = next(w for w in result["lines"][0]["words"] if w["w"] == "gonna!")
    assert fixed["start"] == 0.55
    with pytest.raises(ValueError, match="unknown align mode"):
        real.align_draft(track.id, mode="magic")
