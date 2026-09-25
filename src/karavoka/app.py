"""Flask application: Jinja pages plus JSON API."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any

import yaml
from flask import Flask, Response, abort, jsonify, has_request_context, render_template, request, send_file
from werkzeug.middleware.proxy_fix import ProxyFix

from .config import Config, load_config
from .pipeline import Pipeline
from .tracks import VARIANTS, Track, TrackStore
from .ytdlp import extract_video_id


def _base_path() -> str:
    """Root-absolute URL prefix when mounted under a reverse-proxy path
    (X-Forwarded-Prefix -> SCRIPT_NAME via ProxyFix), e.g. /60ce."""
    if has_request_context():
        return request.environ.get("SCRIPT_NAME", "").rstrip("/")
    return ""


def _validate_karaoke(doc: Any) -> str | None:
    if not isinstance(doc, dict):
        return "karaoke document must be a mapping"
    lines = doc.get("lines")
    if not isinstance(lines, list):
        return "lines must be a list"
    for i, line in enumerate(lines):
        if not isinstance(line, dict) or not isinstance(line.get("words"), list):
            return f"line {i} must be an object with a words list"
        for j, word in enumerate(line["words"]):
            if not isinstance(word, dict) or not isinstance(word.get("w"), str):
                return f"line {i} word {j} needs a string 'w'"
            start, end = word.get("start"), word.get("end")
            if not isinstance(start, (int, float)) or not isinstance(end, (int, float)):
                return f"line {i} word {j} needs numeric start/end"
            if float(end) < float(start):
                return f"line {i} word {j}: end before start"
    if not isinstance(doc.get("styling", {}), dict):
        return "styling must be a mapping"
    if not isinstance(doc.get("speakers", {}), dict):
        return "speakers must be a mapping"
    return None


def create_app(
    config: Config | None = None,
    store: TrackStore | None = None,
    pipeline: Pipeline | None = None,
    recover: bool = True,
) -> Flask:
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.wsgi_app = ProxyFix(app.wsgi_app, x_prefix=1)  # type: ignore[method-assign]
    app.config["karavoka_config"] = config = config or load_config()
    app.config["karavoka_store"] = store = store or TrackStore(config.data_dir)
    app.config["karavoka_pipeline"] = pipeline = pipeline or Pipeline(store, config)
    if recover:
        pipeline.recover()

    def _queue_pos(track_id: str) -> int | None:
        queue_pos = getattr(pipeline, "queue_position", None)
        return queue_pos(track_id) if callable(queue_pos) else None

    def get_track_or_404(track_id: str) -> Track:
        track = store.get(track_id)
        if track is None:
            abort(404)
        return track

    def track_payload(track: Track, include_karaoke: bool = False) -> dict:
        payload = asdict(track)
        payload["overall_progress"] = track.overall_progress()
        payload["variants"] = store.ready_variants(track.id)
        payload["queue_position"] = _queue_pos(track.id)
        payload["media_urls"] = {variant: f"{_base_path()}/api/tracks/{track.id}/media/{variant}" for variant in payload["variants"]}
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

    @app.get("/track/<track_id>/edit")
    def edit_page(track_id: str):
        get_track_or_404(track_id)
        return render_template("edit.html", track_id=track_id)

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
        use_llm = bool(data.get("use_llm")) and app.config["karavoka_config"].llm.enabled
        user_lyrics = (str(data["user_lyrics"]).strip() or None) if data.get("user_lyrics") else None
        try:
            max_line_chars = max(0, int(str(data.get("max_line_chars", 0)).strip() or 0))
        except (TypeError, ValueError):
            max_line_chars = 0
        track = store.create(
            url, video_id or "", llm_align=use_llm, user_lyrics=user_lyrics, max_line_chars=max_line_chars
        )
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
                "queue_position": _queue_pos(track.id),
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

    @app.post("/api/tracks/<track_id>/edit/start")
    def edit_start(track_id: str):
        get_track_or_404(track_id)
        try:
            store.start_draft(track_id)
        except FileNotFoundError as exc:
            return jsonify({"error": str(exc)}), 409
        return jsonify({"started": True})

    @app.get("/api/tracks/<track_id>/edit")
    def edit_get(track_id: str):
        get_track_or_404(track_id)
        draft = store.load_yaml(track_id, "karaoke.edit.yaml")
        if draft is None:
            return jsonify({"error": "no draft; call edit/start first"}), 404
        return jsonify({"karaoke": draft})

    @app.put("/api/tracks/<track_id>/edit")
    def edit_put(track_id: str):
        get_track_or_404(track_id)
        if not store.draft_path(track_id).is_file():
            return jsonify({"error": "no draft; call edit/start first"}), 404
        doc = request.get_json(silent=True) or {}
        karaoke = doc.get("karaoke", doc)
        error = _validate_karaoke(karaoke)
        if error:
            return jsonify({"error": error}), 400
        store.save_yaml(track_id, "karaoke.edit.yaml", karaoke)
        return jsonify({"ok": True})

    @app.get("/api/tracks/<track_id>/edit/raw")
    def edit_raw_get(track_id: str):
        get_track_or_404(track_id)
        path = store.draft_path(track_id)
        if not path.is_file():
            return jsonify({"error": "no draft; call edit/start first"}), 404
        return Response(path.read_text(encoding="utf-8"), mimetype="text/yaml")

    @app.put("/api/tracks/<track_id>/edit/raw")
    def edit_raw_put(track_id: str):
        get_track_or_404(track_id)
        if not store.draft_path(track_id).is_file():
            return jsonify({"error": "no draft; call edit/start first"}), 404
        text = request.get_data(as_text=True)
        try:
            doc = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            return jsonify({"error": f"invalid YAML: {exc}"}), 400
        error = _validate_karaoke(doc)
        if error:
            return jsonify({"error": error}), 400
        store.save_yaml(track_id, "karaoke.edit.yaml", doc)
        return jsonify({"ok": True})

    @app.post("/api/tracks/<track_id>/edit/align")
    def edit_align(track_id):
        get_track_or_404(track_id)
        data = request.get_json(silent=True) or {}
        mode = str(data.get("mode") or "llm")
        if mode not in ("llm", "heuristic"):
            return jsonify({"error": "mode must be 'llm' or 'heuristic'"}), 400
        raw_limit = data.get("max_line_chars")
        max_line_chars = None
        if raw_limit is not None:
            try:
                max_line_chars = max(0, int(raw_limit))
            except (TypeError, ValueError):
                return jsonify({"error": "max_line_chars must be a non-negative integer"}), 400
        try:
            karaoke = pipeline.align_draft(track_id, mode=mode, max_line_chars=max_line_chars)
        except FileNotFoundError as exc:
            return jsonify({"error": str(exc)}), 409
        except (RuntimeError, ValueError) as exc:
            return jsonify({"error": f"llm alignment failed: {exc}"}), 502
        return jsonify({"karaoke": karaoke})

    @app.post("/api/tracks/<track_id>/edit/submit")
    def edit_submit(track_id: str):
        get_track_or_404(track_id)
        try:
            result = store.submit_draft(track_id)
        except FileNotFoundError as exc:
            return jsonify({"error": str(exc)}), 409
        return jsonify({"result": result})

    @app.post("/api/tracks/<track_id>/edit/cancel")
    def edit_cancel(track_id: str):
        get_track_or_404(track_id)
        return jsonify({"discarded": store.discard_draft(track_id)})

    @app.get("/api/tracks/<track_id>/edit/history")
    def edit_history(track_id: str):
        get_track_or_404(track_id)
        return jsonify({"backups": store.list_backups(track_id)})

    @app.post("/api/tracks/<track_id>/edit/history/<name>/restore")
    def edit_restore(track_id: str, name: str):
        get_track_or_404(track_id)
        try:
            result = store.restore_backup(track_id, name)
        except FileNotFoundError as exc:
            return jsonify({"error": str(exc)}), 404
        except (ValueError, RuntimeError) as exc:
            return jsonify({"error": str(exc)}), 409
        return jsonify({"result": result})

    @app.get("/api/tracks/<track_id>/media/<variant>")
    def track_media(track_id: str, variant: str):
        if variant not in VARIANTS:
            abort(404)
        media = store.media_path(track_id, variant)
        if media is None:
            abort(404)
        return send_file(Path(media), mimetype="video/mp4", conditional=True)

    return app
