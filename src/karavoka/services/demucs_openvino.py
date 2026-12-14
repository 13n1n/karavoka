"""HTDemucs stem separation, in-process, on an OpenVINO device.

The OpenVINO IR (arankays/htdemucs-ov) contains only the network between the
spectrogram and the masking; STFT/iSTFT, padding and overlap-add are done here
with numpy, following demucs 4.1.0 ``htdemucs.py`` / ``apply.py`` semantics.
The IR is fp32 and the Arc GPU is used with ``INFERENCE_PRECISION_HINT=f32``.

The public surface matches ``services.demucs_client.DemucsClient`` so the
pipeline does not care whether separation is local or over HTTP.
"""

from __future__ import annotations

import logging
import math
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)

SAMPLE_RATE = 44100
SEGMENT = 343980            # 7.8 s training segment (343980 samples)
N_FFT = 4096
HOP = 1024
SOURCE_NAMES = ("drums", "bass", "other", "vocals")


class DemucsError(RuntimeError):
    pass


def hann(n: int) -> np.ndarray:
    return (0.5 - 0.5 * np.cos(2.0 * np.pi * np.arange(n) / n)).astype(np.float32)


def _pad1d_reflect(x: np.ndarray, left: int, right: int) -> np.ndarray:
    if left == 0 and right == 0:
        return x
    return np.pad(x, [(0, 0)] * (x.ndim - 1) + [(left, right)], mode="reflect")


def stft(x: np.ndarray, n_fft: int = N_FFT, hop: int = HOP) -> np.ndarray:
    """torch.stft(center=True, pad_mode='reflect', normalized=True, onesided=True)."""
    if x.ndim != 2:
        raise ValueError("expected a CxN array")
    pad = n_fft // 2
    xp = _pad1d_reflect(x, pad, pad)
    frames = 1 + (xp.shape[-1] - n_fft) // hop
    win = hann(n_fft)
    idx = np.arange(n_fft)[None, :] + hop * np.arange(frames)[:, None]
    seg = xp[:, idx] * win
    spec = np.fft.rfft(seg, axis=-1) / math.sqrt(n_fft)
    return np.transpose(spec, (0, 2, 1)).astype(np.complex64)  # C, bins, frames


def istft(z: np.ndarray, length: int, n_fft: int = N_FFT, hop: int = HOP) -> np.ndarray:
    """torch.istft(center=True, normalized=True, length=...): z is C,bins,frames."""
    if z.ndim != 3:
        raise ValueError("expected a CxFxT array")
    win = hann(n_fft)
    frames = z.shape[2]
    total = n_fft + hop * (frames - 1)
    out = np.zeros((z.shape[0], total), dtype=np.float32)
    wsum = np.zeros(total, dtype=np.float32)
    for f in range(frames):
        frame = np.fft.irfft(z[:, :, f], n=n_fft, axis=-1) * math.sqrt(n_fft)
        frame = frame * win
        start = f * hop
        out[:, start:start + n_fft] += frame
        wsum[start:start + n_fft] += win * win
    out /= np.maximum(wsum, 1e-8)
    out = out[..., n_fft // 2: total - n_fft // 2]
    if out.shape[-1] < length:
        out = np.pad(out, ((0, 0), (0, length - out.shape[-1])))
    return out[..., :length]


def spec(x: np.ndarray) -> np.ndarray:
    """demucs HTDemucs._spec: reflect-pad, STFT, drop Nyquist and edge frames."""
    length = x.shape[-1]
    le = math.ceil(length / HOP)
    pad = HOP // 2 * 3
    xp = _pad1d_reflect(x, pad, pad + le * HOP - length)
    z = stft(xp, N_FFT, HOP)
    z = z[..., :-1, :]
    return z[..., 2:2 + le]


def ispec(z: np.ndarray, length: int) -> np.ndarray:
    """demucs HTDemucs._ispec: pad bins/frames, iSTFT, crop padding."""
    z = np.pad(z, ((0, 0), (0, 1), (0, 0)))           # restore Nyquist bin
    z = np.pad(z, ((0, 0), (0, 0), (2, 2)))           # frames
    pad = HOP // 2 * 3
    le = HOP * math.ceil(length / HOP) + 2 * pad
    x = istft(z, le)
    return x[..., pad:pad + length]


def magnitude(z: np.ndarray) -> np.ndarray:
    """[C,bins,frames] complex -> [1,C*2,bins,frames] real (complex as channels)."""
    c = z.shape[0]
    m = np.stack([z.real, z.imag], axis=1).reshape(1, c * 2, z.shape[1], z.shape[2])
    return m.astype(np.float32)


def mask_to_complex(m: np.ndarray) -> np.ndarray:
    """[1,S,2*C,F,T] real -> [1,S,C,F,T] complex (demucs _mask with cac=True)."""
    b, s, _, f, t = m.shape
    out = m.reshape(b, s, -1, 2, f, t).transpose(0, 1, 2, 4, 5, 3)
    return np.ascontiguousarray(out[..., 0] + 1j * out[..., 1]).astype(np.complex64)


class OpenVINOHTDemucs:
    """HTDemucs 4-stem separation on an OpenVINO device."""

    def __init__(self, model_xml: str | Path, device: str = "GPU", cache_dir: str | None = None):
        import openvino as ov

        self.device = device
        core = ov.Core()
        if cache_dir:
            core.set_property({"CACHE_DIR": str(cache_dir)})
        try:
            if device.upper().startswith("GPU"):
                core.set_property("GPU", {"INFERENCE_PRECISION_HINT": "f32"})
            compiled = core.compile_model(str(model_xml), device)
        except RuntimeError as exc:
            if device.upper() == "CPU":
                raise
            log.warning("demucs: OpenVINO device %s unavailable (%s) — falling back to CPU", device, exc)
            self.device = "CPU"
            compiled = core.compile_model(str(model_xml), "CPU")
        self._request = compiled.create_infer_request()
        outputs = list(compiled.outputs)
        self._out_spec, self._out_time = outputs[0], outputs[1]
        self._ov = ov

    def _infer(self, chunk: np.ndarray) -> np.ndarray:
        z = spec(chunk)
        mag = magnitude(z)
        mean = float(mag.mean())
        std = float(mag.std())
        x = ((mag - mean) / (1e-5 + std)).astype(np.float32)
        mean_t = float(chunk.mean())
        std_t = float(chunk.std())
        xt = ((chunk - mean_t) / (1e-5 + std_t)).astype(np.float32)
        self._request.set_tensor("mix", self._ov.Tensor(xt[None]))
        self._request.set_tensor("mag", self._ov.Tensor(x))
        self._request.infer()
        out_spec = self._request.get_tensor(self._out_spec).data.copy() * std + mean
        out_time = self._request.get_tensor(self._out_time).data.copy() * std_t + mean_t
        sources = []
        for s in range(out_spec.shape[1]):
            zc = mask_to_complex(out_spec[:, s:s + 1])[0, 0]
            sources.append(ispec(zc, SEGMENT) + out_time[0, s])
        return np.stack(sources, axis=0).astype(np.float32)

    def separate(self, mix: np.ndarray, progress_cb: Callable[[float], None] | None = None) -> np.ndarray:
        """mix: [2,N] float32 -> [4,2,N] (drums, bass, other, vocals)."""
        if mix.ndim != 2 or mix.shape[0] != 2:
            raise ValueError("expected a 2xN stereo mix")
        length = mix.shape[1]
        stride = int((1 - 0.25) * SEGMENT)
        weight = np.concatenate([
            np.arange(1, SEGMENT // 2 + 1, dtype=np.float32),
            np.arange(SEGMENT - SEGMENT // 2, 0, -1, dtype=np.float32),
        ])
        weight /= weight.max()
        out = np.zeros((4, 2, length), dtype=np.float32)
        wsum = np.zeros(length, dtype=np.float32)
        offsets = list(range(0, length, stride))
        for i, offset in enumerate(offsets):
            delta = SEGMENT - min(length - offset, SEGMENT)
            start = offset - delta // 2
            src_start = max(0, start)
            src_end = min(length, start + SEGMENT)
            pad_left = src_start - start
            pad_right = SEGMENT - (src_end - src_start) - pad_left
            chunk = np.pad(mix[:, src_start:src_end], ((0, 0), (pad_left, pad_right)))
            chunk_out = self._infer(chunk)
            chunk_len = min(SEGMENT, length - offset)
            trim = pad_left + delta // 2
            chunk_out = chunk_out[..., trim:trim + chunk_len]
            out[..., offset:offset + chunk_len] += weight[:chunk_len] * chunk_out
            wsum[offset:offset + chunk_len] += weight[:chunk_len]
            if progress_cb:
                progress_cb((i + 1) / len(offsets) * 100.0)
        out /= np.maximum(wsum, 1e-8)
        return out


class OpenVINODemucsClient:
    """Local demucs separation with the same interface as the HTTP client."""

    def __init__(
        self,
        model_dir: str | Path,
        device: str = "GPU",
        cache_dir: str | Path | None = None,
        timeout: float = 1800.0,
    ):
        self.model_dir = Path(model_dir)
        self.model_xml = self.model_dir / "htdemucs_core.xml"
        self.device = device
        self.cache_dir = Path(cache_dir) if cache_dir else self.model_dir / "cache"
        self.timeout = timeout
        self._model: OpenVINOHTDemucs | None = None
        self._lock = threading.Lock()

    def _load(self) -> OpenVINOHTDemucs:
        if self._model is None:
            if not self.model_xml.is_file():
                raise DemucsError(f"OpenVINO demucs model missing: {self.model_xml}")
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            log.info("demucs: loading OpenVINO model %s on %s", self.model_xml, self.device)
            self._model = OpenVINOHTDemucs(self.model_xml, self.device, str(self.cache_dir))
            log.info("demucs: OpenVINO model ready on %s", self._model.device)
        return self._model

    @staticmethod
    def _decode(audio_path: Path) -> np.ndarray:
        proc = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-i", str(audio_path),
             "-vn", "-ac", "2", "-ar", str(SAMPLE_RATE), "-f", "f32le", "pipe:1"],
            capture_output=True,
            timeout=1800,
        )
        if proc.returncode != 0:
            raise DemucsError(f"ffmpeg decode failed: {proc.stderr.decode(errors='replace')[-1000:]}")
        mix = np.frombuffer(proc.stdout, dtype=np.float32)
        if mix.size == 0:
            raise DemucsError("ffmpeg decoded no audio")
        if mix.size % 2:
            mix = mix[:-1]
        return mix.reshape(-1, 2).T.copy()

    @staticmethod
    def _encode(audio: np.ndarray, dest: Path) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
             "-f", "f32le", "-ar", str(SAMPLE_RATE), "-ac", "2", "-i", "pipe:0",
             "-c:a", "libopus", "-b:a", "256k", str(dest)],
            input=np.ascontiguousarray(audio.T, dtype=np.float32).tobytes(),
            capture_output=True,
            timeout=1800,
        )
        if proc.returncode != 0:
            raise DemucsError(f"ffmpeg encode failed: {proc.stderr.decode(errors='replace')[-1000:]}")

    def separate(
        self,
        audio_path: Path,
        dest_dir: Path,
        progress_cb: Callable[[float], None] | None = None,
        poll_interval: float = 2.0,
        poll_timeout: float = 1800.0,
    ) -> dict[str, Path]:
        if progress_cb:
            progress_cb(1.0)
        mix = self._decode(audio_path)
        with self._lock:
            model = self._load()

            def model_progress(pct: float) -> None:
                if progress_cb:
                    progress_cb(min(90.0, 5.0 + pct * 0.85))

            stems = model.separate(mix, progress_cb=model_progress)
        instrumental = stems[0] + stems[1] + stems[2]
        vocals = stems[3]
        dest_dir.mkdir(parents=True, exist_ok=True)
        vocals_path = dest_dir / "vocals.opus"
        other_path = dest_dir / "other.opus"
        self._encode(vocals, vocals_path)
        self._encode(instrumental, other_path)
        if progress_cb:
            progress_cb(100.0)
        log.info(
            "demucs: stems written — vocals %.1f MiB, instrumental %.1f MiB",
            vocals_path.stat().st_size / 2**20,
            other_path.stat().st_size / 2**20,
        )
        return {"vocals": vocals_path, "instrumental": other_path}
