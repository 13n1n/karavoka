# API — serving on 192.168.0.126

Two services, plain HTTP on the LAN (no TLS, no auth). Both are rootless
podman containers under systemd **user** units (`llama.service`,
`whisperx.service`), bound to all interfaces via `--network=host`.

| Service | Base URL | Unit |
|---|---|---|
| LLM (Qwen3.5-9B, OpenAI-compatible) | `http://192.168.0.126:8000` | `llama.service` |
| Speech-to-text (WhisperX) | `http://192.168.0.126:8001` | `whisperx.service` |
| Music stem separation (Demucs) | `http://192.168.0.126:8002` | `demucs.service` |

Quick liveness:

```bash
curl http://192.168.0.126:8000/health   # {"status":"ok"}
curl http://192.168.0.126:8001/health   # {"status":"ok","model":"large-v3-turbo",...}
curl http://192.168.0.126:8002/health   # {"status":"ok","model":"htdemucs",...}
```

---

## 1. LLM — `http://192.168.0.126:8000`

llama-server (unsloth prebuilt `b11115-mix-a6922cc`), model
`Qwen3.5-9B-UD-Q4_K_XL`, context **65536**, vision tower loaded (`--mmproj`),
`--jinja` chat templates, K/V `q8_0`/`q4_0`, single slot (`-np 1`).

Built-in web UI: <http://192.168.0.126:8000/>

### `GET /v1/models`

```bash
curl -s http://192.168.0.126:8000/v1/models
```

Returns the loaded model (id = GGUF path, capabilities include
`multimodal`, `n_ctx: 65536`). Any `model` string is accepted in requests —
convention: `"model": "b"`.

### `POST /v1/chat/completions`

OpenAI-compatible. Minimal:

```bash
curl -s http://192.168.0.126:8000/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{
    "model": "b",
    "messages": [{"role": "user", "content": "2+2? one word"}],
    "max_tokens": 10
  }'
```

Qwen3.5 reasons by default; thinking tokens count against `max_tokens` and
can eat short replies (finish_reason `length`, empty/`<think>` content).
Control it per request — no restart needed:

```json
"chat_template_kwargs": {"enable_thinking": false}
"chat_template_kwargs": {"reasoning_effort": "low"}
```

Recommended baseline for quick Q&A: `max_tokens ≥ 200` +
`"enable_thinking": false`.

**Streaming** (SSE): add `"stream": true` — chunks arrive as
`data: {...}\n\n`, terminated by `data: [DONE]`.

**Vision** (multimodal): content-parts form, image as data-URI or http(s)
URL:

```bash
B64=$(base64 -w0 image.png)
curl -s http://192.168.0.126:8000/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d "{
    \"model\": \"b\",
    \"max_tokens\": 50,
    \"chat_template_kwargs\": {\"enable_thinking\": false},
    \"messages\": [{
      \"role\": \"user\",
      \"content\": [
        {\"type\": \"text\", \"text\": \"what color dominates this image? one word\"},
        {\"type\": \"image_url\", \"image_url\": {\"url\": \"data:image/png;base64,$B64\"}}
      ]
    }]
  }"
# → "Red."
```

Python (OpenAI client):

```python
from openai import OpenAI

client = OpenAI(base_url="http://192.168.0.126:8000/v1", api_key="sk-no-key-required")
r = client.chat.completions.create(
    model="b",
    messages=[{"role": "user", "content": "2+2? one word"}],
    max_tokens=200,
    extra_body={"chat_template_kwargs": {"enable_thinking": False}},
)
print(r.choices[0].message.content)
```

**Context / errors:**

- Prompt > 65536 tokens → immediate HTTP **400**
  `"request (N tokens) exceeds the available context size (65536 tokens)"`
  (`exceed_context_size_error`) — rejected at tokenize time, server stays
  healthy; treat as "trim the prompt".
- Long prompts re-prefill on every request (no cross-request KV reuse) —
  keep client timeouts generous (≥5 min for 50K+ token prompts).

### `POST /v1/completions`

Raw text completion, same params minus `messages` (use `prompt`).

> Not available: `/v1/embeddings`, `/v1/audio/*` on :8000 (the server runs
> without `--embedding`; ASR lives on :8001). Server-side `--reasoning-*`
> flags were a PrismML-fork feature and are gone — thinking is per-request
> only (see above). Extra server flags: `-e serve_extra='...'` at deploy.

---

## 2. Speech-to-text — WhisperX `http://192.168.0.126:8001`

WhisperX 3.8.6 (faster-whisper `large-v3-turbo`, CPU `int16`) behind a small
FastAPI wrapper. Runs on CPU by design (the GPU serves the LLM) — requests
are serialized; one audio job at a time. No speaker diarization.

### `POST /inference`

Multipart form (OpenAI `audio/transcriptions`-style, mirrors the whisper.cpp
"studio protocol"):

| Field | Type | Default | Notes |
|---|---|---|---|
| `file` | file | required | any ffmpeg-decodable audio/video |
| `language` | str | `auto` | ISO code (`en`, `ru`, …) or `auto` |
| `response_format` | str | `json` | `json` \| `text` \| `srt` \| `vtt` \| `verbose_json` |
| `temperature` | float | `0.0` | decoding temperature |
| `beam_size` | int | `5` | beam width |

`json` (and all formats) always carry a `text` field; `verbose_json` adds
`language` + `segments[{start,end,text}]`; `srt`/`vtt`/`text` are plain
text bodies.

```bash
curl -s -F file=@speech.wav -F language=en http://192.168.0.126:8001/inference
# {"text": "And so, my fellow Americans, ask not what your country can do
#           for you, ask what you can do for your country."}

curl -s -F file=@speech.wav -F response_format=srt http://192.168.0.126:8001/inference
# 1
# 00:00:00,420 --> 00:00:10,480
# And so, my fellow Americans, ...
```

### `POST /karaoke`

Same multipart fields. Transcribes **and** forced-aligns the result to the
audio (wav2vec2), returning whisperx-native word-level timestamps as JSON:

```json
{
  "language": "en",
  "text": "And so, my fellow Americans, ...",
  "segments": [
    {
      "start": 0.42,
      "end": 10.48,
      "text": "And so, my fellow Americans, ask not ...",
      "words": [
        {"word": "And",    "start": 0.421, "end": 0.541, "probability": null},
        {"word": "so,",    "start": 0.642, "end": 0.962, "probability": null},
        {"word": "my",     "start": 1.022, "end": 1.243, "probability": null},
        {"word": "fellow", "start": 1.323, "end": 1.644, "probability": null}
      ]
    }
  ]
}
```

Notes:

- Times are seconds (float). Word stamps come from phoneme alignment —
  tokens the aligner can't map (numerals like `2014.`, symbols) have no
  timing and are **dropped from `words`** (they remain in `text`).
- `response_format=text` returns just the plain transcript.
- Alignment models are language-specific. `en` + `ru` are prefetched at
  deploy; any other language downloads on first `/karaoke` use for that
  language (first call is slow — minutes; needs internet).

```bash
curl -s -F file=@speech.mp3 -F language=ru http://192.168.0.126:8001/karaoke
```

### `GET /health`

```json
{"status":"ok","model":"large-v3-turbo","device":"cpu",
 "compute_type":"int16","align_langs_cached":["en","ru"]}
```

---

## 3. Music stem separation — Demucs `http://192.168.0.126:8002`

Demucs 4.1 (`htdemucs`, two-stems mode: **vocals + other**) behind a queue
API. Runs on the GPU when ≥2.5 GiB of VRAM is free, otherwise CPU (a CUDA
failure mid-job transparently retries on CPU). Stems are returned as
**Opus 256k** (48 kHz stereo); input can be any ffmpeg-decodable audio/video.

### Queue flow

```
POST /separate          -> 202 {"uuid": "...", "status_url": "/task/<uuid>"}
GET  /task/<uuid>       -> poll status/progress (or 404 once evicted)
GET  /task/<uuid>/file/vocals   -> vocals.opus
GET  /task/<uuid>/file/other    -> other.opus
GET  /tasks             -> live history (newest first)
```

### `POST /separate`

Multipart, single field:

| Field | Limits |
|---|---|
| `file` | required; ≤ **100 MiB** (else `413`); any ffmpeg-decodable format |

```bash
curl -s -F file=@song.mp3 http://192.168.0.126:8002/separate
# {"uuid":"0415d397...","status_url":"/task/0415d397..."}   (202)
```

The job is enqueued (one at a time). Processing a typical 4-min song takes
~20–60 s on the GPU, minutes on CPU.

### `GET /task/<uuid>`

```json
{
  "uuid": "0415d397...",
  "status": "done",              // queued | running | done | failed
  "progress": 100.0,             // 0–100, live from the demucs progress bar
  "created": 1790198598.56,
  "filename": "song.mp3",
  "device": "cuda",              // cuda | cpu (whatever the job used)
  "files": {                     // present only when status == done
    "vocals": "/task/0415d397.../file/vocals",
    "other":  "/task/0415d397.../file/other"
  }
}
```

`failed` adds `"error": "..."`. Download the stems when `files` appears:

```bash
curl -sO http://192.168.0.126:8002/task/<uuid>/file/vocals   # vocals.opus
curl -sO http://192.168.0.126:8002/task/<uuid>/file/other    # other.opus
```

### `GET /tasks`

Newest-first list of the same objects (without per-task files links trimmed
to those still downloadable).

### Quota, eviction and 404 semantics

- The service data dir is capped at **10 GiB**, and the filesystem must
  always keep **1 GiB free**. When either limit is crossed, the **oldest
  finished/failed tasks are deleted** (stems + upload remains + history
  entry) until satisfied. The task currently being processed is never
  evicted.
- After eviction (or for a uuid that never existed) `GET /task/<uuid>` and
  the stem downloads return **404** — history is stripped together with the
  files, so uuids are not permanent; fetch results promptly.
- Uploads are deleted as soon as separation finishes; only the two `.opus`
  stems count toward the quota afterwards.
- Service restarts: `queued` tasks are re-enqueued, an interrupted
  `running` task becomes `failed` (the error is visible in the task entry).

---

## Operations

Redeploy / change defaults (ports, model, ctx, KV, whisperx model, demucs
quota…):

```bash
.venv/bin/ansible-playbook playbooks/serve.yml          # all services
.venv/bin/ansible-playbook playbooks/serve.yml -e serve_ctx=131072   # override
```

Config on host: `/opt/llm/serve/llama.env`; launchers
`run-llama.sh` / `run-whisperx.sh` / `run-demucs.sh`. See README.md for the
full deployment notes and rollback paths.
