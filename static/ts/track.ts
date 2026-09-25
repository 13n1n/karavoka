import { fetchTrack, pollStatus, updateKaraoke } from "./api.js";
import type { TrackPayload } from "./api.js";
import { setupPseudoFullscreen } from "./fullscreen.js";
import { KaraokeRenderer } from "./karaoke.js";
import type { KaraokeData } from "./types.js";
import { switchVariant } from "./variant.js";

const DEFAULT_VARIANT_ORDER = ["instrumental", "vocals", "original"];

function pickDefaultVariant(variants: string[]): string {
  for (const variant of DEFAULT_VARIANT_ORDER) {
    if (variants.includes(variant)) {
      return variant;
    }
  }
  return variants[0] ?? "";
}

export function initTrack(trackId: string): void {
  const video = document.getElementById("video") as HTMLVideoElement;
  const canvas = document.getElementById("overlay") as HTMLCanvasElement;
  const alphaInput = document.getElementById("alpha") as HTMLInputElement;
  const alphaValue = document.getElementById("alpha-value") as HTMLElement;
  const variantBar = document.getElementById("variants") as HTMLElement;
  const processing = document.getElementById("processing") as HTMLElement;
  const processingBar = processing.querySelector(".fill") as HTMLElement;
  const detail = document.getElementById("processing-detail") as HTMLElement;
  const errorBox = document.getElementById("processing-error") as HTMLElement;
  let renderer: KaraokeRenderer | null = null;

  const activatePlayer = (payload: TrackPayload) => {
    if (!payload.variants.length || !payload.karaoke) {
      errorBox.textContent = "track is ready but has no playable media";
      return;
    }
    const variant = pickDefaultVariant(payload.variants);
    video.src = payload.media_urls[variant];
    video.hidden = false;
    canvas.hidden = false;
    processing.hidden = true;
    const wrap = video.closest(".video-wrap") as HTMLElement | null;
    const fsButton = document.getElementById("fs-button");
    if (wrap && fsButton) {
      setupPseudoFullscreen(fsButton, wrap);
    }
    renderer = new KaraokeRenderer(video, canvas, payload.karaoke);
    renderer.start();
    for (const name of payload.variants) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = name;
      button.className = "variant";
      button.dataset.variant = name;
      button.addEventListener("click", () => {
        variantBar.querySelectorAll(".variant").forEach((el) => el.classList.remove("active"));
        button.classList.add("active");
        void switchVariant(video, payload.media_urls[name]);
      });
      if (name === variant) {
        button.classList.add("active");
      }
      variantBar.append(button);
    }
    const karaoke: KaraokeData = payload.karaoke;
    alphaInput.value = String(karaoke.styling.alpha);
    alphaValue.textContent = `${Math.round(karaoke.styling.alpha * 100)}%`;
  };

  const showProgress = (pct: number, text: string) => {
    processingBar.style.width = `${pct}%`;
    detail.textContent = text;
  };

  const showProcessingState = (payload: TrackPayload) => {
    if (payload.status === "ready") {
      activatePlayer(payload);
      return;
    }
    if (payload.status === "failed") {
      showProgress(100, "");
      errorBox.textContent = payload.error || "processing failed";
      return;
    }
    showProgress(payload.overall_progress ?? 0, `${payload.stage || payload.status}: ${payload.detail || ""}`.replace(/: $/, ""));
    pollStatus(
      trackId,
      (status) => {
        showProgress(status.overall_progress, `${status.stage || status.status}: ${status.detail || ""}`.replace(/: $/, ""));
        if (status.status === "ready") {
          fetchTrack(trackId)
            .then(activatePlayer)
            .catch((err) => {
              errorBox.textContent = String(err);
            });
        }
        if (status.status === "failed") {
          errorBox.textContent = status.error || "processing failed";
        }
      },
      1000
    );
  };

  const alphaListener = () => {
    const alpha = Number.parseFloat(alphaInput.value);
    alphaValue.textContent = `${Math.round(alpha * 100)}%`;
    renderer?.setAlpha(alpha);
  };
  alphaInput.addEventListener("input", alphaListener);
  alphaInput.addEventListener("change", () => {
    const alpha = Number.parseFloat(alphaInput.value);
    void updateKaraoke(trackId, { styling: { alpha } }).catch(() => undefined);
  });

  fetchTrack(trackId)
    .then(showProcessingState)
    .catch((err) => {
      errorBox.textContent = String(err);
    });
}
