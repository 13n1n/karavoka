"""Resumable processing pipeline: download -> extract -> separate -> transcribe -> group -> remux."""

from __future__ import annotations

import contextlib
import logging
import queue as queue_mod
import threading
import time
from pathlib import Path
from typing import Self

from . import browser, ffmpeg, lyrics
from .alignment import AlignmentError, align_with_llm
from .config import Config
from .cookies import CookieJar, classify_ytdlp_error
from .ffmpeg import FfmpegError
from .lyrics import DEFAULT_GROUPING
from .services.demucs_client import DemucsClient, DemucsError
from .services.llm_client import LLMClient, LLMError
from .services.whisperx_client import WhisperXClient, WhisperXError
from .tracks import STAGES, Track, TrackStore
from .ytdlp import DownloadResult, YtDlp, YtDlpError

TRANSCRIBE_CRAWL_SECONDS = 150.0

log = logging.getLogger(__name__)
TRANSCRIBE_CRAWL_TARGET = 90.0


class PipelineCancelled(Exception):
    """Raised inside a pipeline thread when the track was cancelled or deleted."""


class _Crawler:
    """Fake progress for stages with no native progress reporting."""

    def __init__(self, callback, target: float = TRANSCRIBE_CRAWL_TARGET, seconds: float = TRANSCRIBE_CRAWL_SECONDS):
        self._callback = callback
        self._target = target
        self._seconds = seconds
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        started = time.monotonic()
        while not self._stop.wait(1.0):
            elapsed = time.monotonic() - started
            fraction = min(elapsed / self._seconds, 1.0)
            self._callback(5.0 + (self._target - 5.0) * fraction)

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(self, *exc_info) -> None:
        self._stop.set()
        self._thread.join(timeout=2.0)


class Pipeline:
    def __init__(self, store: TrackStore, config: Config):
        self.store = store
        self.config = config
        self.ytdlp = YtDlp(config, Path(config.data_dir))
        if config.demucs.backend == "openvino":
            from .services.demucs_openvino import OpenVINODemucsClient

            self.demucs = OpenVINODemucsClient(
                config.demucs.model_dir,
                device=config.demucs.device,
                cache_dir=config.demucs.cache_dir,
            )
        else:
            self.demucs = DemucsClient(config.services.demucs_url)
        self.whisperx = WhisperXClient(config.services.whisperx_url)
        self.llm = LLMClient(
            config.llm.url,
            model=config.llm.model,
            timeout=config.llm.timeout,
            max_tokens=config.llm.max_tokens,
            temperature=config.llm.temperature,
        )
        self.jar = CookieJar(Path(config.data_dir))
        self._queue: queue_mod.Queue[str] = queue_mod.Queue()
        self._queued: set[str] = set()
        self._running: set[str] = set()
        self._done_events: dict[str, threading.Event] = {}
        self._cancel_events: dict[str, threading.Event] = {}
        self._lock = threading.Lock()
        self.workers = max(1, int(getattr(config.pipeline, "workers", 1) or 1))
        for i in range(self.workers):
            threading.Thread(target=self._worker, name=f"pipeline-worker-{i}", daemon=True).start()

    def enqueue(self, track_id: str) -> bool:
        """Add a track to the FIFO queue; a worker picks it up when free."""
        with self._lock:
            if track_id in self._running or track_id in self._queued:
                return False
            self._queued.add(track_id)
            self._cancel_events.setdefault(track_id, threading.Event())
            self._done_events.setdefault(track_id, threading.Event()).clear()
            self._queue.put(track_id)
            log.info("track %s: queued", track_id)
            return True

    def queue_position(self, track_id: str) -> int | None:
        """1-based position in the wait queue; None when running or absent."""
        with self._lock:
            if track_id not in self._queued:
                return None
            try:
                return list(self._queue.queue).index(track_id) + 1
            except ValueError:
                return None

    def cancel(self, track_id: str) -> None:
        event = self._cancel_events.get(track_id)
        if event is not None:
            event.set()

    def remove(self, track_id: str) -> bool:
        """Cancel processing, wait briefly for the worker, delete all track files."""
        with self._lock:
            self.cancel(track_id)
            done = self._done_events.get(track_id)
        if done is not None:
            done.wait(timeout=5.0)
        with self._lock:
            self._queued.discard(track_id)
            self._running.discard(track_id)
            self._cancel_events.pop(track_id, None)
            self._done_events.pop(track_id, None)
            deleted = self.store.delete(track_id)
        if deleted:
            log.info("track %s: removed (all files deleted)", track_id)
        return deleted

    def _cancelled(self, track_id: str) -> bool:
        event = self._cancel_events.get(track_id)
        return event is not None and event.is_set()

    def _check_cancel(self, track_id: str) -> None:
        if self._cancelled(track_id):
            raise PipelineCancelled(track_id)

    def recover(self) -> int:
        restarted = 0
        for track in self.store.list():
            if track.status in {"queued", "processing"} and self.enqueue(track.id):
                if track.status == "processing":
                    self.store.update(track.id, status="queued", stage="", stage_progress=0.0, detail="requeued after restart")
                restarted += 1
        if restarted:
            log.info("recovered %d interrupted track(s)", restarted)
        else:
            log.debug("no interrupted tracks to recover")
        return restarted

    def _worker(self) -> None:
        """FIFO consumer: one track at a time (per worker), skip cancelled/gone."""
        while True:
            track_id = self._queue.get()
            try:
                with self._lock:
                    self._queued.discard(track_id)
                    skip = self._cancelled(track_id) or self.store.get(track_id) is None
                    if not skip:
                        self._running.add(track_id)
                if skip:
                    log.info("track %s: dequeued without processing (cancelled or deleted)", track_id)
                else:
                    try:
                        self._run(track_id)
                    finally:
                        with self._lock:
                            self._running.discard(track_id)
            finally:
                with self._lock:
                    done = self._done_events.pop(track_id, None)
                    self._cancel_events.pop(track_id, None)
                if done is not None:
                    done.set()
                self._queue.task_done()

    def _progress(self, track_id: str, stage: str, pct: float, detail: str = "") -> None:
        self._check_cancel(track_id)
        if self.store.get(track_id) is None:
            raise PipelineCancelled(track_id)
        self.store.update(track_id, status="processing", stage=stage, stage_progress=round(pct, 1), detail=detail)

    def _fail(self, track_id: str, error: str) -> None:
        if self.store.get(track_id) is None:
            log.debug("track %s: vanished, not recording failure", track_id)
            return
        log.error("track %s: FAILED: %s", track_id, error)
        log.debug("track %s: failure details", track_id, exc_info=True)
        self.store.update(track_id, status="failed", error=error[:1000], detail="")

    def _run(self, track_id: str) -> None:
        log.info("track %s: processing started", track_id)
        try:
            for stage in STAGES:
                self._check_cancel(track_id)
                log.info("track %s: stage %s", track_id, stage)
                getattr(self, f"_stage_{stage}")(track_id)
            self.store.update(track_id, status="ready", stage="done", stage_progress=100.0, detail="", error=None)
            log.info("track %s: READY", track_id)
        except PipelineCancelled:
            log.info("track %s: cancelled", track_id)
        except (YtDlpError, FfmpegError) as exc:
            self._fail(track_id, str(exc))
        except (DemucsError, WhisperXError, browser.BrowserHarvestError, OSError, RuntimeError) as exc:
            self._fail(track_id, str(exc))
        except Exception as exc:
            self._fail(track_id, f"unexpected error: {exc!r}")

    def _stage_download(self, track_id: str) -> None:
        track = self.store.get(track_id)
        if track is None:
            raise PipelineCancelled(track_id)
        source_dir = self.store.source_dir(track_id)
        if source_dir.is_dir():
            media = [p for p in source_dir.glob("video.*") if p.suffix in {".mp4", ".webm", ".mkv"}]
        else:
            media = []
        if media:
            log.debug("track %s: source already downloaded, skipping", track_id)
            self._apply_download_meta(track_id, DownloadResult(media[0], self._load_info_json(source_dir)))
            self._progress(track_id, "download", 100.0, "already downloaded")
            return
        self._progress(track_id, "download", 0.0, "starting download")
        with contextlib.suppress(YtDlpError, OSError, RuntimeError):
            self.ytdlp.ensure_updated()
        result = self._smart_download(track, source_dir)
        self._apply_download_meta(track_id, result)
        log.info("track %s: downloaded %s", track_id, result.filepath.name)
        self._progress(track_id, "download", 100.0, "downloaded")

    def _smart_download(self, track: Track, source_dir: Path) -> DownloadResult:
        cookies = self._cookies_candidate()

        def cb(pct: float) -> None:
            self._progress(track.id, "download", pct, f"downloading {pct:.0f}%")

        try:
            return self.ytdlp.download(track.url, source_dir, cookies_file=cookies, progress_cb=cb)
        except YtDlpError as first_error:
            kind = classify_ytdlp_error(first_error.output + str(first_error))
            if kind != "bot_check":
                raise YtDlpError(f"download failed ({kind}): {first_error}", output=first_error.output) from first_error
            log.warning("track %s: youtube bot check detected — updating yt-dlp and retrying", track.id)
            try:
                self.ytdlp.ensure_updated(force=True)
                return self.ytdlp.download(track.url, source_dir, cookies_file=cookies, progress_cb=cb)
            except YtDlpError as second_error:
                if classify_ytdlp_error(second_error.output + str(second_error)) != "bot_check":
                    raise
            log.warning("track %s: bot check persists — falling back to browser cookie harvest", track.id)
            return self._download_with_fresh_cookies(track, source_dir, cb)

    def _download_with_fresh_cookies(self, track: Track, source_dir: Path, cb) -> DownloadResult:
        fb = self.config.youtube.browser_fallback
        if not fb.enabled:
            raise YtDlpError("download blocked by YouTube bot check; browser fallback disabled")
        if not self.jar.can_harvest(fb.harvest_cooldown_seconds):
            raise YtDlpError("download blocked by YouTube bot check; cookie harvest on cooldown")
        last_error: Exception | None = None
        for headless in (True, False):
            mode = "headless" if headless else "headful"
            try:
                if not headless and browser.ensure_display() is None:
                    log.warning("track %s: Xvfb unavailable, skipping headful harvest", track.id)
                    break
                log.info("track %s: harvesting cookies with %s chromium", track.id, mode)
                cookies_list = browser.harvest_cookies(
                    track.url, settle_seconds=fb.page_settle_seconds, headless=headless
                )
                if not cookies_list:
                    raise browser.BrowserHarvestError("browser produced no cookies")
                cookies_file = self.jar.save(cookies_list)
                log.info("track %s: harvested %d cookies, retrying download", track.id, len(cookies_list))
                self.jar.record_harvest(ok=True, cookies_count=len(cookies_list), detail=mode)
                try:
                    return self.ytdlp.download(track.url, source_dir, cookies_file=cookies_file, progress_cb=cb)
                except YtDlpError as exc:
                    last_error = exc
                    if classify_ytdlp_error(exc.output + str(exc)) != "bot_check":
                        raise
                    log.warning("track %s: bot check persists after %s cookie harvest", track.id, mode)
            except browser.BrowserHarvestError as exc:
                last_error = exc
                log.warning("track %s: %s cookie harvest failed: %s", track.id, mode, exc)
                self.jar.record_harvest(ok=False, detail=str(exc))
                continue
        raise YtDlpError(f"download failed even after cookie fallback: {last_error}")

    def _cookies_candidate(self) -> Path | None:
        configured = self.config.youtube.cookies_file
        if configured and Path(configured).is_file():
            return Path(configured)
        if self.jar.exists():
            return self.jar.cookies_file
        return None

    def _load_info_json(self, source_dir: Path) -> dict:
        info_path = source_dir / "video.info.json"
        if info_path.is_file():
            import json

            try:
                return json.loads(info_path.read_text(encoding="utf-8"))
            except OSError, ValueError:
                return {}
        return {}

    def _apply_download_meta(self, track_id: str, result: DownloadResult) -> None:
        if self.store.get(track_id) is None:
            raise PipelineCancelled(track_id)
        info = result.info
        updates: dict = {}
        if info.get("title"):
            updates["title"] = info["title"]
        if info.get("duration"):
            updates["duration"] = float(info["duration"])
        if info.get("id") and not self.store.get(track_id).video_id:
            updates["video_id"] = str(info["id"])
        if updates:
            self.store.update(track_id, **updates)

    def _stage_extract(self, track_id: str) -> None:
        source = self._source_media(track_id)
        dest = self.store.audio_dir(track_id) / "upload.opus"
        if dest.is_file():
            log.debug("track %s: audio already extracted, skipping", track_id)
            self._progress(track_id, "extract", 100.0, "audio already extracted")
            return
        self._progress(track_id, "extract", 0.0, "extracting audio")
        ffmpeg.extract_audio(source, dest, progress_cb=lambda pct: self._progress(track_id, "extract", pct))
        log.info("track %s: extracted audio %s (%.1f MiB)", track_id, dest.name, dest.stat().st_size / 2**20)
        self._progress(track_id, "extract", 100.0, "audio extracted")

    def _stage_separate(self, track_id: str) -> None:
        stems_dir = self.store.stems_dir(track_id)
        if (stems_dir / "vocals.opus").is_file() and (stems_dir / "other.opus").is_file():
            self._progress(track_id, "separate", 100.0, "stems ready")
            return
        audio = self.store.audio_dir(track_id) / "upload.opus"
        if not audio.is_file():
            raise FileNotFoundError(f"upload audio missing for {track_id}")
        self._progress(track_id, "separate", 0.0, "queued for stem separation")

        def cb(pct: float) -> None:
            self._progress(track_id, "separate", pct, f"separating stems {pct:.0f}%")

        try:
            self.demucs.separate(audio, stems_dir, progress_cb=cb)
        except DemucsError as exc:
            if "vanished" in str(exc) or "without stem files" in str(exc):
                log.warning("track %s: demucs task lost (%s) — resubmitting", track_id, exc)
                self._progress(track_id, "separate", 0.0, "retrying stem separation")
                self.demucs.separate(audio, stems_dir, progress_cb=cb)
            else:
                raise
        log.info("track %s: stems ready", track_id)
        self._progress(track_id, "separate", 100.0, "stems ready")

    def _stage_transcribe(self, track_id: str) -> None:
        if self.store.load_yaml(track_id, "transcription.yaml") is not None:
            log.debug("track %s: transcription cached, skipping", track_id)
            self._progress(track_id, "transcribe", 100.0, "transcription cached")
            return
        vocals = self.store.stems_dir(track_id) / "vocals.opus"
        if not vocals.is_file():
            raise FileNotFoundError(f"vocals stem missing for {track_id}")
        log.info("track %s: transcribing vocals (%.1f MiB)", track_id, vocals.stat().st_size / 2**20)
        self._progress(track_id, "transcribe", 5.0, "transcribing vocals")
        cfg = self.config.transcription
        with _Crawler(lambda pct: self._progress(track_id, "transcribe", pct, "transcribing vocals")):
            payload = self.whisperx.transcribe(vocals, language=cfg.language, beam_size=cfg.beam_size)
        self.store.save_yaml(track_id, "transcription.yaml", payload)
        words = sum(len(segment.get("words", [])) for segment in payload.get("segments", []))
        log.info(
            "track %s: transcribed — %d segments, %d timed words (%s)",
            track_id,
            len(payload.get("segments", [])),
            words,
            payload.get("language"),
        )
        self._progress(track_id, "transcribe", 100.0, "transcribed")

    def _stage_align(self, track_id: str) -> None:
        track = self.store.get(track_id)
        if track is None:
            raise PipelineCancelled(track_id)
        if not track.llm_align:
            return
        if self.store.load_yaml(track_id, "karaoke.yaml") is not None:
            log.debug("track %s: karaoke exists, skipping llm alignment", track_id)
            return
        transcription = self.store.load_yaml(track_id, "transcription.yaml")
        if transcription is None:
            raise FileNotFoundError(f"transcription missing for {track_id}")
        words = lyrics.words_from_transcription(transcription)
        lyrics_text = track.user_lyrics or str(transcription.get("text", ""))
        wide = float(self.config.defaults.grouping.wide_space)
        self._progress(track_id, "align", 20.0, "asking llm to align lyrics")
        try:
            lines = align_with_llm(
                self.llm, words, lyrics_text, wide_space=wide, max_line_chars=track.max_line_chars
            )
        except (AlignmentError, LLMError, RuntimeError, ValueError) as exc:
            log.warning("track %s: llm alignment failed (%s); heuristic grouping will be used", track_id, exc)
            self._progress(track_id, "align", 100.0, "llm unavailable, using heuristic")
            return
        defaults = self.config.defaults
        grouping = {**vars(defaults.grouping), "source": "llm"}
        karaoke = {
            "version": 2,
            "language": transcription.get("language", "unknown"),
            "grouping": grouping,
            "speakers": dict(defaults.speakers),
            "styling": dict(defaults.styling),
            "lines": lines,
        }
        self.store.save_yaml(track_id, "karaoke.yaml", karaoke)
        log.info("track %s: llm aligned lyrics into %d lines", track_id, len(lines))
        self._progress(track_id, "align", 100.0, "llm aligned")

    def _draft_words(self, track_id: str) -> tuple[dict, list[lyrics.Word]]:
        draft = self.store.load_yaml(track_id, "karaoke.edit.yaml")
        if draft is None:
            raise FileNotFoundError(f"no edit draft for {track_id}")
        if not draft.get("lines"):
            raise FileNotFoundError(f"draft has no lines for {track_id}")
        words: list[lyrics.Word] = []
        for line in draft["lines"]:
            for word in line.get("words", []):
                cleaned = lyrics.clean_words([word])
                words.extend(cleaned)
        if not words:
            raise FileNotFoundError(f"draft has no timed words for {track_id}")
        return draft, words

    def align_draft(self, track_id: str, mode: str = "llm", max_line_chars: int | None = None) -> dict:
        """Re-align the edit draft; manual word fixes are preserved.

        mode="llm" asks the LLM to regroup; mode="heuristic" regroups with the
        built-in punctuation/silence splitter. max_line_chars (0 = unlimited)
        overrides the track-level limit and is persisted on the track.
        """
        draft, words = self._draft_words(track_id)
        track = self.store.get(track_id)
        limit = track.max_line_chars if track is not None else 0
        if max_line_chars is not None:
            limit = max(0, int(max_line_chars))
            if track is not None:
                self.store.update(track_id, max_line_chars=limit)
        lyrics_text = (track.user_lyrics if track else None) or " ".join(w.w for w in words)
        grouping = draft.get("grouping") or {}
        wide = float(grouping.get("wide_space", self.config.defaults.grouping.wide_space))
        if mode == "heuristic":
            params = {**vars(self.config.defaults.grouping), **grouping}
            lines = lyrics.group_lines(
                words,
                max_line_chars=limit,
                min_words=int(params.get("min_words", 3)),
                break_gap=float(params.get("break_gap", 2.0)),
                wide_space=wide,
            )
            source = "heuristic"
        elif mode == "llm":
            lines = align_with_llm(
                self.llm, words, lyrics_text, wide_space=wide, max_line_chars=limit
            )
            source = "llm"
        else:
            raise ValueError(f"unknown align mode: {mode}")
        draft["lines"] = lines
        grouping = draft.get("grouping") or {}
        grouping["source"] = source
        grouping["max_line_chars"] = limit
        draft["grouping"] = grouping
        self.store.save_yaml(track_id, "karaoke.edit.yaml", draft)
        log.info("track %s: draft re-aligned (%s, limit=%d) into %d lines", track_id, source, limit, len(lines))
        return draft

    def _stage_group(self, track_id: str) -> None:
        if self.store.load_yaml(track_id, "karaoke.yaml") is not None:
            log.debug("track %s: karaoke.yaml exists, keeping (use regroup to rebuild)", track_id)
            self._progress(track_id, "group", 100.0, "karaoke ready")
            return
        track = self.store.get(track_id)
        overrides = {"max_line_chars": track.max_line_chars} if track is not None else {}
        karaoke = self._regenerate_karaoke(track_id, overrides)
        log.info("track %s: grouped into %d karaoke lines", track_id, len(karaoke["lines"]))
        self._progress(track_id, "group", 100.0, "karaoke ready")

    def _stage_remux(self, track_id: str) -> None:
        media_dir = self.store.media_dir(track_id)
        source = self._source_media(track_id)
        stems = self.store.stems_dir(track_id)
        wanted = {
            "original": None,
            "vocals": stems / "vocals.opus",
            "instrumental": stems / "other.opus",
        }
        for variant, audio in wanted.items():
            dest = media_dir / f"{variant}.mp4"
            if dest.is_file():
                continue
            if variant == "original":
                self._progress(track_id, "remux", 66.0, "packaging original")
                ffmpeg.faststart_copy(source, dest)
            else:
                label = "vocals" if variant == "vocals" else "instrumental"
                self._progress(track_id, "remux", 80.0 if variant == "vocals" else 90.0, f"packaging {label}")
                ffmpeg.remux_variant(source, audio, dest)
            log.info("track %s: packaged %s variant (%.1f MiB)", track_id, variant, dest.stat().st_size / 2**20)
        self._progress(track_id, "remux", 100.0, "media ready")

    def _source_media(self, track_id: str) -> Path:
        source_dir = self.store.source_dir(track_id)
        media = [p for p in source_dir.glob("video.*") if p.suffix in {".mp4", ".webm", ".mkv"}]
        if not media:
            raise FileNotFoundError(f"source media missing for {track_id}")
        return media[0]

    def _regenerate_karaoke(self, track_id: str, grouping_overrides: dict) -> dict:
        transcription = self.store.load_yaml(track_id, "transcription.yaml")
        if transcription is None:
            raise FileNotFoundError(f"transcription missing for {track_id}")
        existing = self.store.load_yaml(track_id, "karaoke.yaml") or {}
        defaults = self.config.defaults
        styling = existing.get("styling") or dict(defaults.styling)
        speakers = existing.get("speakers") or dict(defaults.speakers)
        grouping = {**vars(defaults.grouping), **(existing.get("grouping") or {}), **grouping_overrides}
        grouping = {key: grouping[key] for key in DEFAULT_GROUPING if key in grouping}
        karaoke = lyrics.build_karaoke(transcription, styling, speakers, grouping)
        self.store.save_yaml(track_id, "karaoke.yaml", karaoke)
        return karaoke

    def regroup(self, track_id: str, grouping_overrides: dict) -> dict:
        karaoke = self._regenerate_karaoke(track_id, grouping_overrides)
        log.info(
            "track %s: regrouped into %d lines (overrides: %s)",
            track_id,
            len(karaoke["lines"]),
            grouping_overrides or {},
        )
        return karaoke
