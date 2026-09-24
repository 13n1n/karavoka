"""Flask application: Jinja pages plus JSON API."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path

from flask import Flask, abort, jsonify, render_template, request, send_file

from .config import Config, load_config
from .pipeline import Pipeline
from .tracks import VARIANTS, Track, TrackStore
from .ytdlp import extract_video_id


def create_app(
    config: Config | None = None,
    store: TrackStore | None = None,
    pipeline: Pipeline | None = None,
    recover: bool = True,
) -> Flask:
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.config["karavoka_config"] = config = config or load_config()
    app.config["karavoka_store"] = store = store or TrackStore(config.data_dir)
    app.config["karavoka_pipeline"] = pipeline = pipeline or Pipeline(store, config)
    if recover:
        pipeline.recover()

    def get_track_or_404(track_id: str) -> Track:
        track = store.get(track_id)
        if track is None:
            abort(404)
        return track

    def track_payload(track: Track, include_karaoke: bool = False) -> dict:
        payload = asdict(track)
        payload["overall_progress"] = track.overall_progress()
        payload["variants"] = store.ready_variants(track.id)
        payload["media_urls"] = {variant: f"/api/tracks/{track.id}/media/{variant}" for variant in payload["variants"]}
        if include_karaoke:
            payload["karaoke"] = store.load_yaml(track.id, "karaoke.yaml")
        return payload

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.get("/track/<track_id>")
    def track_page(track_id: str):
        get_track_or_404(track_id)
        return render_template("track.html", track_id=track_id)

    @app.get("/api/health")
    def health():
        return jsonify({"status": "ok"})

    @app.get("/api/tracks")
    def list_tracks():
        return jsonify({"tracks": [track_payload(t) for t in store.list()]})

    @app.post("/api/tracks")
    def create_track():
        data = request.get_json(silent=True) or {}
        url = str(data.get("url") or "").strip()
        if not url:
            return jsonify({"error": "url is required"}), 400
        video_id = extract_video_id(url)
        if video_id is None and "youtube.com" not in url and "youtu.be" not in url:
            return jsonify({"error": "not a youtube link"}), 400
        track = store.create(url, video_id or "")
        pipeline.enqueue(track.id)
        return jsonify({"track": track_payload(store.get(track.id))}), 201

    @app.get("/api/tracks/<track_id>")
    def get_track(track_id: str):
        track = get_track_or_404(track_id)
        return jsonify({"track": track_payload(track, include_karaoke=True)})

    @app.get("/api/tracks/<track_id>/status")
    def track_status(track_id: str):
        track = get_track_or_404(track_id)
        return jsonify(
            {
                "id": track.id,
                "status": track.status,
                "stage": track.stage,
                "stage_progress": track.stage_progress,
                "overall_progress": track.overall_progress(),
                "detail": track.detail,
                "error": track.error,
                "title": track.title,
            }
        )

    @app.put("/api/tracks/<track_id>/karaoke")
    def update_karaoke(track_id: str):
        get_track_or_404(track_id)
        karaoke = store.load_yaml(track_id, "karaoke.yaml")
        if karaoke is None:
            return jsonify({"error": "karaoke.yaml not generated yet"}), 409
        data = request.get_json(silent=True) or {}
        for section in ("styling", "speakers", "grouping"):
            incoming = data.get(section)
            if not isinstance(incoming, dict):
                continue
            existing_section = karaoke.get(section) or {}
            if section == "speakers":
                merged = {
                    speaker: {**existing_section.get(speaker, {}), **values}
                    for speaker, values in incoming.items()
                    if isinstance(values, dict)
                }
                karaoke[section] = {**existing_section, **merged}
            else:
                karaoke[section] = {**existing_section, **incoming}
        store.save_yaml(track_id, "karaoke.yaml", karaoke)
        return jsonify({"karaoke": karaoke})

    @app.post("/api/tracks/<track_id>/regroup")
    def regroup(track_id: str):
        get_track_or_404(track_id)
        data = request.get_json(silent=True) or {}
        grouping = data.get("grouping") if isinstance(data.get("grouping"), dict) else {}
        try:
            karaoke = pipeline.regroup(track_id, grouping)
        except FileNotFoundError as exc:
            return jsonify({"error": str(exc)}), 409
        return jsonify({"karaoke": karaoke})

    @app.delete("/api/tracks/<track_id>")
    def delete_track(track_id: str):
        get_track_or_404(track_id)
        pipeline.remove(track_id)
        return "", 204

    @app.get("/api/tracks/<track_id>/media/<variant>")
    def track_media(track_id: str, variant: str):
        if variant not in VARIANTS:
            abort(404)
        media = store.media_path(track_id, variant)
        if media is None:
            abort(404)
        return send_file(Path(media), mimetype="video/mp4", conditional=True)

    return app
