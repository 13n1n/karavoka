import { resolveSpeakerColors, withAlpha } from "./colors.js";
import { activeWordIndex, captionAt, formatCountdown, wordProgress, wrapWords } from "./timeline.js";
import type { KaraokeData, Line } from "./types.js";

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

  private fontPx(): number {
    const styling = this.data?.styling;
    const px = styling ? Math.max(12, this.canvas.height * styling.font_scale) : 24;
    return px;
  }

  private applyFont(): void {
    const styling = this.data!.styling;
    this.ctx.font = `bold ${this.fontPx()}px ${styling.font_family}`;
  }

  private draw(): void {
    const ctx = this.ctx;
    const data = this.data;
    ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);
    if (!data || !data.lines.length || !this.video.videoWidth) {
      return;
    }
    this.applyFont();
    const styling = data.styling;
    const t = this.video.currentTime;
    const alpha = this.alphaOverride ?? styling.alpha;
    const caption = captionAt(data.lines, t, {
      gapThreshold: styling.gap_threshold,
      resumeThreshold: styling.resume_threshold,
    });
    if (caption.kind === "countdown") {
      this.drawCountdown(formatCountdown(styling.countdown_template, caption.seconds), alpha);
    } else if (caption.kind === "line") {
      this.drawLine(caption.line, t, alpha);
    }
  }

  private drawCountdown(text: string, alpha: number): void {
    const ctx = this.ctx;
    const styling = this.data!.styling;
    const palette = this.palette(FALLBACK_SPEAKER);
    const fontPx = this.fontPx();
    ctx.save();
    ctx.globalAlpha = alpha * 0.85;
    ctx.textAlign = "center";
    ctx.textBaseline = "alphabetic";
    const y = this.canvas.height * (1 - styling.bottom_margin) - fontPx * 0.2;
    ctx.lineWidth = Math.max(2, fontPx * 0.06);
    ctx.strokeStyle = palette.outline;
    ctx.strokeText(text, this.canvas.width / 2, y);
    ctx.fillStyle = palette.base;
    ctx.fillText(text, this.canvas.width / 2, y);
    ctx.restore();
  }

  private palette(speaker: string): SpeakerPalette {
    const colors = resolveSpeakerColors(this.data?.speakers, speaker);
    return {
      base: withAlpha(colors.base, 1),
      active: withAlpha(colors.active, 1),
      outline: withAlpha(colors.outline, 1),
    };
  }

  private drawLine(line: Line, t: number, alpha: number): void {
    const ctx = this.ctx;
    const styling = this.data!.styling;
    const palette = this.palette(line.speaker);
    const maxWidth = this.canvas.width * 0.9;
    const spaceWidth = ctx.measureText(" ").width;
    let rows = wrapWords(line.words, maxWidth, (text) => ctx.measureText(text).width, spaceWidth);
    const maxRows = Math.max(1, styling.max_rows);
    if (rows.length > maxRows) {
      rows = rows.slice(rows.length - maxRows);
    }
    const fontPx = this.fontPx();
    const lineH = fontPx * 1.25;
    const activeIdx = activeWordIndex(line, t);
    ctx.save();
    ctx.globalAlpha = alpha;
    ctx.textBaseline = "alphabetic";
    ctx.textAlign = "left";
    ctx.lineWidth = Math.max(2, fontPx * 0.07);
    ctx.strokeStyle = palette.outline;
    let y = this.canvas.height * (1 - styling.bottom_margin) - (rows.length - 1) * lineH;
    let globalIdx = 0;
    for (const row of rows) {
      const widths = row.map((word) => ctx.measureText(word.w).width);
      const rowWidth = widths.reduce((sum, w) => sum + w, 0) + spaceWidth * (row.length - 1);
      let x = (this.canvas.width - rowWidth) / 2;
      for (let i = 0; i < row.length; i++) {
        this.drawWord(row[i], x, y, widths[i], globalIdx, activeIdx, palette, t);
        x += widths[i] + spaceWidth;
        globalIdx++;
      }
      y += lineH;
    }
    ctx.restore();
  }

  private drawWord(
    word: { w: string; start: number; end: number },
    x: number,
    y: number,
    width: number,
    globalIdx: number,
    activeIdx: number,
    palette: SpeakerPalette,
    t: number
  ): void {
    const ctx = this.ctx;
    const sung = globalIdx < activeIdx;
    const progress = wordProgress(word, t);
    ctx.strokeText(word.w, x, y);
    ctx.fillStyle = sung || progress >= 1 ? palette.active : palette.base;
    ctx.fillText(word.w, x, y);
    if (progress > 0 && progress < 1) {
      const fontPx = this.fontPx();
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
