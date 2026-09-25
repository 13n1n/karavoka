import { resolveSpeakerColors, withAlpha } from "./colors.js";
import {
  MIN_CURRENT_SCALE,
  NEXT_SCALE,
  WIDE_SPACE_FACTOR,
  captionState,
  fitLine,
  formatCountdown,
  rowLayout,
  wordProgress,
} from "./timeline.js";
import type { FitResult } from "./timeline.js";
import type { KaraokeData, Line, Styling, Word } from "./types.js";

const FALLBACK_SPEAKER = "SPEAKER_00";

interface SpeakerPalette {
  base: string;
  active: string;
  outline: string;
}

export class KaraokeRenderer {
  private readonly video: HTMLVideoElement;
  private readonly canvas: HTMLCanvasElement;
  private readonly ctx: CanvasRenderingContext2D;
  private data: KaraokeData | null = null;
  private alphaOverride: number | null = null;
  private raf = 0;
  private observer: ResizeObserver | null = null;

  constructor(video: HTMLVideoElement, canvas: HTMLCanvasElement, data: KaraokeData | null) {
    this.video = video;
    this.canvas = canvas;
    const ctx = canvas.getContext("2d");
    if (!ctx) {
      throw new Error("2d canvas context unavailable");
    }
    this.ctx = ctx;
    this.data = data;
    this.observer = new ResizeObserver(() => this.syncSize());
    this.observer.observe(video);
    this.video.addEventListener("seeked", () => this.draw());
  }

  setKaraoke(data: KaraokeData): void {
    this.data = data;
    this.draw();
  }

  setAlpha(alpha: number | null): void {
    this.alphaOverride = alpha;
    this.draw();
  }

  start(): void {
    if (this.raf) {
      return;
    }
    const loop = () => {
      this.draw();
      this.raf = requestAnimationFrame(loop);
    };
    this.raf = requestAnimationFrame(loop);
  }

  stop(): void {
    if (this.raf) {
      cancelAnimationFrame(this.raf);
      this.raf = 0;
    }
  }

  destroy(): void {
    this.stop();
    this.observer?.disconnect();
  }

  private syncSize(): void {
    const rect = this.video.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    this.canvas.width = Math.max(1, Math.round(rect.width * dpr));
    this.canvas.height = Math.max(1, Math.round(rect.height * dpr));
  }

  private styling(): Styling {
    return this.data?.styling as Styling;
  }

  private fontPx(): number {
    const styling = this.styling();
    const px = styling ? Math.max(12, this.canvas.height * styling.font_scale) : 24;
    return px;
  }

  private applyFont(scale: number): number {
    const styling = this.styling();
    const px = Math.max(9, this.fontPx() * scale);
    this.ctx.font = `bold ${px}px ${styling ? styling.font_family : "sans-serif"}`;
    return px;
  }

  private palette(speaker: string): SpeakerPalette {
    const colors = resolveSpeakerColors(this.data?.speakers, speaker);
    return {
      base: withAlpha(colors.base, 1),
      active: withAlpha(colors.active, 1),
      outline: withAlpha(colors.outline, 1),
    };
  }

  private fitFor(line: Line, scale: number): FitResult {
    return fitLine(
      line.words,
      { maxWidth: this.canvas.width * 0.9, capScale: scale, minScale: Math.min(MIN_CURRENT_SCALE, scale) },
      (s) => this.applyFont(s),
      (text) => this.ctx.measureText(text).width
    );
  }

  private topBaseline(line: Line, baselineY: number, scale: number): number {
    const fit = this.fitFor(line, scale);
    return baselineY - (fit.rows.length - 1) * this.applyFont(fit.scale) * 1.25;
  }

  private draw(): void {
    const ctx = this.ctx;
    const data = this.data;
    ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);
    if (!data || !data.lines.length || !this.video.videoWidth) {
      return;
    }
    const styling = data.styling;
    const t = this.video.currentTime;
    const alpha = this.alphaOverride ?? styling.alpha;
    const state = captionState(data.lines, t, {
      gapThreshold: styling.gap_threshold,
      resumeThreshold: styling.resume_threshold,
    });
    const fontPx = this.fontPx();
    const lineH = fontPx * 1.25;
    const bottom = this.canvas.height * (1 - styling.bottom_margin);
    const currentBaseline = bottom - fontPx * 0.25;
    const nextBaseline = bottom + lineH * NEXT_SCALE * 1.15;

    if (state.countdownSeconds !== null) {
      this.drawCountdown(state.countdownSeconds, alpha, currentBaseline - lineH * 0.9, fontPx);
      if (state.next) {
        this.drawLine(state.next, t, alpha * 0.9, nextBaseline, NEXT_SCALE);
      }
      return;
    }
    if (state.incoming) {
      const rise = lineH * 1.15 * state.roll;
      if (state.current) {
        this.drawLine(state.current, t, alpha, currentBaseline - rise, 1);
      }
      const scale = NEXT_SCALE + (1 - NEXT_SCALE) * state.roll;
      const y = nextBaseline + (currentBaseline - nextBaseline) * state.roll;
      this.drawLine(state.incoming, t, alpha, y, scale);
      return;
    }
    if (state.outgoing && state.fadeOut < 1) {
      const risen = lineH * 1.15;
      const extra = state.current ? currentBaseline - this.topBaseline(state.current, currentBaseline, 1) : 0;
      this.drawLine(state.outgoing, t, alpha * (1 - state.fadeOut), currentBaseline - risen - extra, 1);
    }
    if (state.current) {
      this.drawLine(state.current, t, alpha, currentBaseline, 1);
    }
    if (state.next) {
      this.drawLine(state.next, t, alpha * 0.85, nextBaseline, NEXT_SCALE);
    }
  }

  private drawCountdown(seconds: number, alpha: number, y: number, fontPx: number): void {
    const ctx = this.ctx;
    const styling = this.styling();
    const palette = this.palette(FALLBACK_SPEAKER);
    const text = formatCountdown(styling.countdown_template, seconds);
    ctx.save();
    ctx.globalAlpha = alpha * 0.85;
    ctx.textAlign = "center";
    ctx.textBaseline = "alphabetic";
    ctx.font = `bold ${fontPx * 0.45}px ${styling.font_family}`;
    ctx.lineWidth = Math.max(2, fontPx * 0.03);
    ctx.strokeStyle = palette.outline;
    ctx.strokeText(text, this.canvas.width / 2, y);
    ctx.fillStyle = palette.base;
    ctx.fillText(text, this.canvas.width / 2, y);
    ctx.restore();
  }

  private drawLine(line: Line, t: number, alpha: number, baselineY: number, scale: number): void {
    if (alpha <= 0.01 || !line.words.length) {
      return;
    }
    const ctx = this.ctx;
    const palette = this.palette(line.speaker);
    const fit = this.fitFor(line, scale);
    const fontPx = this.applyFont(fit.scale);
    const lineH = fontPx * 1.25;
    const spaceWidth = ctx.measureText(" ").width;
    const wideSpace = spaceWidth * WIDE_SPACE_FACTOR;
    const rows = fit.rows;
    ctx.save();
    ctx.globalAlpha = Math.max(0, Math.min(1, alpha));
    ctx.textBaseline = "alphabetic";
    ctx.textAlign = "left";
    ctx.lineWidth = Math.max(2, fontPx * 0.07);
    ctx.strokeStyle = palette.outline;
    let y = baselineY - (rows.length - 1) * lineH;
    for (const row of rows) {
      const layout = rowLayout(row, (text) => ctx.measureText(text).width, spaceWidth, wideSpace);
      let x = (this.canvas.width - layout.total) / 2;
      for (let i = 0; i < row.length; i++) {
        this.drawWord(row[i], x, y, layout.widths[i], palette, t, fontPx);
        x += layout.widths[i] + layout.gaps[i];
      }
      y += lineH;
    }
    ctx.restore();
  }

  private drawWord(
    word: Word,
    x: number,
    y: number,
    width: number,
    palette: SpeakerPalette,
    t: number,
    fontPx: number
  ): void {
    const ctx = this.ctx;
    const progress = wordProgress(word, t);
    const sung = progress >= 1;
    ctx.strokeText(word.w, x, y);
    ctx.fillStyle = sung ? palette.active : palette.base;
    ctx.fillText(word.w, x, y);
    if (progress > 0 && progress < 1) {
      ctx.save();
      ctx.beginPath();
      ctx.rect(x - width * 0.05, y - fontPx, width * progress + width * 0.1, fontPx * 1.6);
      ctx.clip();
      ctx.fillStyle = palette.active;
      ctx.fillText(word.w, x, y);
      ctx.restore();
    }
  }
}
