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

Paste `https://www.youtube.com/watch?v=dQw4w9WgXcQ` — the link is **enqueued** (FIFO, one track processes at a time; queued rows show their position, `pipeline.workers` in config.yaml raises parallelism), wait for the pipeline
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
- `styling.alpha` — caption transparency, `font_scale`, `bottom_margin`
- `styling.gap_threshold` / `resume_threshold` — countdown rule: when the gap
  to the next line is > 5 s a countdown appears **above the always-visible
  next line** (next line is rendered at 0.5× size under the current line at
  all times). Line changes roll: 0.4 s before the next line starts it grows
  from the small slot into the current slot; the old line rises and fades out
  between +0.1 s and +0.3 s after the switch. All animation is derived from
  `video.currentTime`, so dropped frames never desync.
- long lines never drop words: the current line first shrinks down to 70% of
  the common font size, then wraps into balanced rows (split near the middle)
  at 70% while the next-line preview stays at 50% of the common size
- `grouping.{max_line_chars,min_words,break_gap,wide_space}` — punctuation-
  driven line breaks: dots preferred, every capitalized (Title Case) word
  starts a new line (ASR marks phrase starts even without punctuation),
  silences > `break_gap` (2 s) break lines, and fragments merge up to
  `min_words` (3) words per line; silences > `wide_space` (1 s) inside a line
  become visible big gaps (`wide_space: true` word flag). `max_line_chars`
  (default 0 = unlimited) is an alignment-time cap only — it also feeds the
  LLM prompt and the per-track "max line chars" field on the index page and in
  the editor; overflows at render time are handled by shrink/wrap. `POST
  /api/tracks/<id>/regroup` rebuilds lines from `transcription.yaml`.

## Lyric editor (`/track/<id>/edit`)

Edit lyrics next to the video (with pseudo full-screen, word "play from
here", and live draft captions):

- **Lines tab**: click a word → edit text/timestamps (±50 ms steppers), play,
  remove, or split the line; drag words between lines. Every change is saved
  to `karaoke.edit.yaml` immediately.
- **Raw tab**: edit the draft as raw YAML (validated server-side).
- **Re-align**: the split button offers *with LLM* (LAN Qwen regroups the
  *draft* lines from your current words, manual fixes preserved) and *without
  LLM* (built-in punctuation/silence splitter); the chosen mode runs
  immediately and becomes the default (persisted in localStorage). The small
  digits field left of the button sets `max line chars` (0 = unlimited) used
  by both modes and is stored on the track. On failure the draft is left
  untouched.
- **Submit** swaps the draft into `karaoke.yaml` and backs up the previous
  version to `karaoke.{date}.bak.yaml` (submitting an unchanged draft is a
  no-op). **Cancel** discards the draft. **History tab** restores any backup
  (blocked while a draft is open; the current version is backed up first).

## LLM alignment

The index form has an *align lines with LLM* checkbox (plus an optional
*user lyrics* textarea and a digits-only *max line chars* field, 0 =
unlimited, under the spoiler). When enabled, after WhisperX the
pipeline asks the LAN Qwen (`llm:` in config.yaml) to partition the timed
words into lines — user lyrics, when provided, guide the boundaries. The LLM
must answer with strict JSON (index groups + optional ASR corrections);
anything unparseable or invalid **falls back to the built-in heuristic
grouping** — the pipeline never fails because of the LLM. `grouping.source`
in `karaoke.yaml` records which path produced the lines.

## API

| Method | Path | Purpose |
|---|---|---|
| GET | `/`, `/track/<id>`, `/track/<id>/edit` | pages |
| GET | `/api/health` | liveness |
| GET | `/api/tracks` | list tracks |
| POST | `/api/tracks` `{"url":…, "use_llm":bool, "user_lyrics":str\|null, "max_line_chars":int}` | add + enqueue (dedups by video id) |
| GET | `/api/tracks/<id>` | meta + karaoke + media urls |
| GET | `/api/tracks/<id>/status` | stage/overall progress while processing |
| PUT | `/api/tracks/<id>/karaoke` | merge styling/speakers/grouping edits |
| POST | `/api/tracks/<id>/regroup` | rebuild lines from transcription |
| DELETE | `/api/tracks/<id>` | stop processing + delete all files |
| POST | `/api/tracks/<id>/edit/start` | snapshot live → `karaoke.edit.yaml` |
| GET/PUT | `/api/tracks/<id>/edit` | read/save the draft (JSON) |
| GET/PUT | `/api/tracks/<id>/edit/raw` | read/save the draft as YAML text |
| POST | `/api/tracks/<id>/edit/align` `{"mode":"llm"\|"heuristic", "max_line_chars":int}` | re-align the draft (limit persisted on the track) |
| POST | `/api/tracks/<id>/edit/submit` | swap draft in (backs up old; no-op if unchanged) |
| POST | `/api/tracks/<id>/edit/cancel` | discard the draft |
| GET | `/api/tracks/<id>/edit/history` | list `karaoke.{date}.bak.yaml` |
| POST | `/api/tracks/<id>/edit/history/<name>/restore` | rollback (blocked with open draft) |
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
