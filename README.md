# karavoka

YouTube karaoke: paste a link, get a video with word-synced, color-animated
lyrics overlaid on a canvas — vocals separated with Demucs, word timestamps
from WhisperX, everything stored as editable per-track YAML.

```
Browser (Jinja + TS + <video> + <canvas>)
   │  JSON API
Flask app ── yt-dlp (auto-updating) ── ffmpeg
   ├── WhisperX  http://192.168.0.126:8001/karaoke   (word timestamps, API.md)
   └── Demucs    http://192.168.0.126:8002            (vocals/no-vocals stems)
data/tracks/<id>/*.yaml + media
```

## Quick start (local, uv)

```bash
uv sync                       # runtime deps (add --extra browser for the cookie fallback)
npm install && npm run build  # compile TypeScript into src/karavoka/static/js
cp config.example.yaml config.yaml
uv run karavoka               # http://127.0.0.1:8080  (flask dev: KARAVOKA_SERVER__BACKEND=flask)
```

Paste `https://www.youtube.com/watch?v=dQw4w9WgXcQ`, wait for the pipeline
(download → extract → separate → transcribe → group → remux), open the track.
Default audio is the **instrumental** stem; `vocals` and `original` are one
click away and switching preserves the playing position. Caption transparency
is adjustable with the slider and persisted back to the track YAML.

## Configuration

`config.yaml` (see `config.example.yaml`) with `KARAVOKA_*` env overrides
(`server.host` → `KARAVOKA_SERVER__HOST`): service endpoints, yt-dlp update
policy, browser fallback, grouping/styling defaults. The HuggingFace token
for future diarization is read from `KARAVOKA_HF_TOKEN` (never stored in git).

### Cookie challenge fallback

If YouTube answers with a bot check, the pipeline classifies the error,
force-updates yt-dlp, retries, and if still blocked harvests cookies with a
stealth Chromium (Playwright) — headless first, then headful under Xvfb —
writes `data/cookies/cookies.txt` and retries with it. Harvests are rate
limited (`harvest_cooldown_seconds`).

## Logging

Configured before anything else runs — a normal startup looks like:

```
2026-09-24 12:00:00 INFO    karavoka: karavoka 0.1.0 | waitress backend | config: config.yaml | data dir: /app/data
2026-09-24 12:00:00 INFO    karavoka: whisperx service http://192.168.0.126:8001/health ok (large-v3-turbo)
2026-09-24 12:00:00 INFO    karavoka: demucs service http://192.168.0.126:8002/health ok (htdemucs)
2026-09-24 12:00:00 INFO    karavoka: listening on http://127.0.0.1:8979
```

A busy port exits immediately with `cannot bind host:port … KARAVOKA_SERVER__PORT`
instead of a raw traceback. Levels: `server.log_level` (env
`KARAVOKA_SERVER__LOG_LEVEL`, `debug` shows every ffmpeg/demucs poll), optional
mirror to a file via `server.log_file`. Pipeline stages, yt-dlp updates and
cookie-harvest fallback all log their transitions; demucs progress logs are
throttled to ~10% steps.

## Per-track data (all hand-editable YAML)

```
data/tracks/<video-id>/
  meta.yaml            # url, title, duration, status, stage progress
  transcription.yaml   # raw WhisperX response (segments + word timings)
  karaoke.yaml         # lines[] with word timings, speakers, styling
  source/ audio/ stems/ media/   # video.mp4, upload.opus, vocals/other.opus, 3 mp4 variants
```

`karaoke.yaml` is the knob for everything visual:

- `speakers.<ID>.{base_color,active_color,outline_color,name}` — per-speaker
  palette (deserialized by the frontend); diarization is TBD, today every
  line is `SPEAKER_00`
- `styling.alpha` — caption transparency, `font_scale`, `bottom_margin`, `max_rows`
- `styling.gap_threshold` / `resume_threshold` — countdown rule: when the gap
  to the next line is > 5 s, a countdown replaces the lyrics; at ≤ 3 s left
  the countdown hides and the next line pre-displays (dim) until its words
  start. Long lines wrap — the continuation renders **under** the current row.
- `grouping.{max_line_chars,gap,sentence_gap}` — hand-tune line breaks, then
  `POST /api/tracks/<id>/regroup` rebuilds `lines[]` from `transcription.yaml`

## API

| Method | Path | Purpose |
|---|---|---|
| GET | `/`, `/track/<id>` | pages |
| GET | `/api/health` | liveness |
| GET | `/api/tracks` | list tracks |
| POST | `/api/tracks` `{"url": ...}` | add + enqueue (dedups by video id) |
| GET | `/api/tracks/<id>` | meta + karaoke + media urls |
| GET | `/api/tracks/<id>/status` | stage/overall progress while processing |
| PUT | `/api/tracks/<id>/karaoke` | merge styling/speakers/grouping edits |
| POST | `/api/tracks/<id>/regroup` | rebuild lines from transcription |
| GET | `/api/tracks/<id>/media/<original\|vocals\|instrumental>` | mp4 (Range-capable) |

Progress is real: yt-dlp percent, Demucs task progress, ffmpeg time — combined
into a weighted overall percentage persisted in `meta.yaml`.

## Tests

```bash
uv run pytest -m "not integration"   # unit + API tests (mocked externals)
npx vitest run                       # TypeScript logic (timeline, wrap, colors)
npm run check                        # tsc --noEmit over everything
uv run ruff check src tests

uv run pytest tests/test_integration.py   # real rick-roll: downloads
                                          # dQw4w9WgXcQ, runs Demucs + WhisperX,
                                          # asserts karaoke data + 3 media variants.
                                          # Headless (no audio ever plays). First run
                                          # takes minutes; artifacts cache in data/
                                          # so reruns resume instantly. Skips if the
                                          # LAN services are unreachable.
```

## Container (podman)

```bash
podman build -t karavoka .
podman run -d --name karavoka -p 8090:8080 \
  -v karavoka-data:/app/data \
  --env-file ~/.config/homelab/secrets/karavoka/karavoka.env \
  karavoka
```

The image carries ffmpeg, Xvfb, Playwright Chromium and a standalone yt-dlp
bootstrap binary; on first start it is copied to `/app/data/bin/yt-dlp`
(on the volume) so `yt-dlp -U` self-updates survive container restarts.
Serve it rootless via a quadlet following the usual homelab conventions
(`Network=mesh.network`, `PublishPort`, `Volume`, `--env-file`) when ready.
