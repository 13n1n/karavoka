import type { Line, Word } from "./types.js";

export interface TimingOptions {
  gapThreshold: number;
  resumeThreshold: number;
}

export type Caption =
  | { kind: "line"; lineIndex: number; line: Line }
  | { kind: "countdown"; seconds: number; nextLineIndex: number; nextLine: Line }
  | { kind: "none" };

export const ROLL_LEAD = 0.4;
export const FADE_DELAY = 0.1;
export const FADE_SPAN = 0.2;
export const NEXT_SCALE = 0.5;
export const MIN_CURRENT_SCALE = 0.7;
export const WIDE_SPACE_FACTOR = 2.5;

export interface CaptionState {
  current: Line | null;
  currentIndex: number;
  next: Line | null;
  nextIndex: number;
  incoming: Line | null;
  incomingIndex: number;
  outgoing: Line | null;
  outgoingIndex: number;
  countdownSeconds: number | null;
  roll: number;
  fadeOut: number;
}

function clamp01(x: number): number {
  return Math.max(0, Math.min(1, x));
}

export function smoothstep(x: number): number {
  const c = clamp01(x);
  return c * c * (3 - 2 * c);
}

export function captionState(lines: Line[], t: number, opts: TimingOptions): CaptionState {
  const base: CaptionState = {
    current: null,
    currentIndex: -1,
    next: null,
    nextIndex: -1,
    incoming: null,
    incomingIndex: -1,
    outgoing: null,
    outgoingIndex: -1,
    countdownSeconds: null,
    roll: 0,
    fadeOut: 0,
  };
  if (lines.length === 0) {
    return base;
  }
  let idx = -1;
  for (let i = 0; i < lines.length; i++) {
    if (lines[i].start <= t) {
      idx = i;
    } else {
      break;
    }
  }
  const nextIdx = idx + 1;

  if (nextIdx < lines.length) {
    const nextStart = lines[nextIdx].start;
    if (t >= nextStart - ROLL_LEAD && t < nextStart) {
      return {
        ...base,
        current: idx >= 0 ? lines[idx] : null,
        currentIndex: idx,
        incoming: lines[nextIdx],
        incomingIndex: nextIdx,
        roll: smoothstep((t - (nextStart - ROLL_LEAD)) / ROLL_LEAD),
      };
    }
  }

  if (idx >= 0) {
    const startedAt = lines[idx].start;
    if (t < startedAt + FADE_DELAY + FADE_SPAN && idx > 0) {
      return {
        ...base,
        current: lines[idx],
        currentIndex: idx,
        outgoing: lines[idx - 1],
        outgoingIndex: idx - 1,
        next: nextIdx < lines.length ? lines[nextIdx] : null,
        nextIndex: nextIdx < lines.length ? nextIdx : -1,
        roll: 1,
        fadeOut: clamp01((t - startedAt - FADE_DELAY) / FADE_SPAN),
      };
    }
  }

  if (idx === -1) {
    const remaining = lines[0].start - t;
    const countdown = remaining > opts.gapThreshold && remaining > opts.resumeThreshold;
    return {
      ...base,
      next: lines[0],
      nextIndex: 0,
      countdownSeconds: countdown ? Math.max(1, Math.ceil(remaining)) : null,
    };
  }

  const current = lines[idx];
  if (idx === lines.length - 1 && t > current.end) {
    return base;
  }
  const next = nextIdx < lines.length ? lines[nextIdx] : null;
  let countdownSeconds: number | null = null;
  if (next) {
    const remaining = next.start - t;
    const gap = next.start - current.end;
    if (t > current.end && gap > opts.gapThreshold && remaining > opts.resumeThreshold) {
      countdownSeconds = Math.max(1, Math.ceil(remaining));
    }
  }
  return {
    ...base,
    current,
    currentIndex: idx,
    next,
    nextIndex: next ? nextIdx : -1,
    countdownSeconds,
  };
}

export function captionAt(lines: Line[], t: number, opts: TimingOptions): Caption {
  if (lines.length === 0) {
    return { kind: "none" };
  }
  let idx = -1;
  for (let i = 0; i < lines.length; i++) {
    if (lines[i].start <= t) {
      idx = i;
    } else {
      break;
    }
  }
  if (idx === -1) {
    const remaining = lines[0].start - t;
    if (remaining > opts.gapThreshold && remaining > opts.resumeThreshold) {
      return {
        kind: "countdown",
        seconds: Math.ceil(remaining),
        nextLineIndex: 0,
        nextLine: lines[0],
      };
    }
    return { kind: "line", lineIndex: 0, line: lines[0] };
  }
  const current = lines[idx];
  if (t <= current.end) {
    return { kind: "line", lineIndex: idx, line: current };
  }
  const next = lines[idx + 1];
  if (!next) {
    return { kind: "none" };
  }
  const remaining = next.start - t;
  const gap = next.start - current.end;
  if (gap > opts.gapThreshold && remaining > opts.resumeThreshold) {
    return {
      kind: "countdown",
      seconds: Math.max(1, Math.ceil(remaining)),
      nextLineIndex: idx + 1,
      nextLine: next,
    };
  }
  return { kind: "line", lineIndex: idx + 1, line: next };
}

export function wordProgress(word: Word, t: number): number {
  if (t >= word.end) {
    return 1;
  }
  if (t <= word.start) {
    return 0;
  }
  const span = word.end - word.start;
  return span <= 0 ? 1 : (t - word.start) / span;
}

export function activeWordIndex(line: Line, t: number): number {
  let idx = -1;
  for (let i = 0; i < line.words.length; i++) {
    if (t >= line.words[i].start) {
      idx = i;
    } else {
      break;
    }
  }
  return idx;
}

export function wrapWords(
  words: Word[],
  maxWidth: number,
  measure: (text: string) => number,
  spaceWidth: number,
  wideSpace = spaceWidth
): Word[][] {
  const rows: Word[][] = [];
  let row: Word[] = [];
  let rowWidth = 0;
  for (const word of words) {
    const w = measure(word.w);
    const gap = row.length === 0 ? 0 : word.wide_space ? wideSpace : spaceWidth;
    if (row.length > 0 && rowWidth + gap + w > maxWidth) {
      rows.push(row);
      row = [word];
      rowWidth = w;
    } else {
      row.push(word);
      rowWidth += gap + w;
    }
  }
  if (row.length > 0) {
    rows.push(row);
  }
  return rows;
}

function lineWidth(words: Word[], widths: number[], spaceWidth: number): number {
  let sum = 0;
  for (let i = 0; i < words.length; i++) {
    sum += widths[i];
    if (i > 0) {
      sum += words[i].wide_space ? spaceWidth * WIDE_SPACE_FACTOR : spaceWidth;
    }
  }
  return sum;
}

export interface RowLayout {
  widths: number[];
  /** gaps[i] is the gap AFTER word i (gaps[last] === 0); the wide_space flag of word i+1 owns the gap between i and i+1. */
  gaps: number[];
  total: number;
}

export function rowLayout(
  row: Word[],
  measure: (text: string) => number,
  spaceWidth: number,
  wideSpace: number
): RowLayout {
  const widths = row.map((word) => measure(word.w));
  const gaps = row.map((_, i) =>
    i === row.length - 1 ? 0 : row[i + 1].wide_space ? wideSpace : spaceWidth
  );
  const total = widths.reduce((sum, w) => sum + w, 0) + gaps.reduce((sum, g) => sum + g, 0);
  return { widths, gaps, total };
}

export interface FitOptions {
  maxWidth: number;
  capScale: number;
  minScale: number;
}

export interface FitResult {
  scale: number;
  rows: Word[][];
}

/**
 * Fit a lyric line into rows without dropping words:
 * 1. try a single row at capScale;
 * 2. otherwise shrink the font (down to minScale, e.g. 70% of common size);
 * 3. otherwise wrap at minScale, breaking rows as close to the middle as possible.
 */
export function fitLine(
  words: Word[],
  opts: FitOptions,
  applyScale: (scale: number) => void,
  measure: (text: string) => number
): FitResult {
  if (!words.length) {
    return { scale: opts.capScale, rows: [] };
  }
  const measured = (): { widths: number[]; spaceWidth: number } => ({
    widths: words.map((word) => measure(word.w)),
    spaceWidth: measure(" "),
  });
  applyScale(opts.capScale);
  let m = measured();
  if (lineWidth(words, m.widths, m.spaceWidth) <= opts.maxWidth) {
    return { scale: opts.capScale, rows: [words.slice()] };
  }
  if (opts.minScale < opts.capScale) {
    applyScale(opts.minScale);
    m = measured();
    if (lineWidth(words, m.widths, m.spaceWidth) <= opts.maxWidth) {
      let lo = opts.minScale;
      let hi = opts.capScale;
      for (let i = 0; i < 16 && hi - lo > 0.005; i++) {
        const mid = (lo + hi) / 2;
        applyScale(mid);
        m = measured();
        if (lineWidth(words, m.widths, m.spaceWidth) <= opts.maxWidth) {
          lo = mid;
        } else {
          hi = mid;
        }
      }
      applyScale(lo);
      return { scale: lo, rows: [words.slice()] };
    }
  }
  const scale = Math.min(opts.minScale, opts.capScale);
  applyScale(scale);
  const rows = balancedWrap(words, opts.maxWidth, measure, measure(" "));
  return { scale, rows };
}

/**
 * Greedy wrap gives the minimal row count; then binary-search the narrowest row
 * width threshold that still fits in that many rows, so breaks land near the
 * middle instead of cramming the first row full.
 */
export function balancedWrap(
  words: Word[],
  maxWidth: number,
  measure: (text: string) => number,
  spaceWidth: number
): Word[][] {
  const wideSpace = spaceWidth * WIDE_SPACE_FACTOR;
  const greedy = wrapWords(words, maxWidth, measure, spaceWidth, wideSpace);
  const rows = greedy.length;
  if (rows <= 1) {
    return greedy;
  }
  const widths = words.map((word) => measure(word.w));
  const total = lineWidth(words, widths, spaceWidth);
  let lo = Math.max(...widths);
  let hi = total;
  for (let i = 0; i < 40 && hi - lo > 0.5; i++) {
    const mid = (lo + hi) / 2;
    if (wrapWords(words, mid, measure, spaceWidth, wideSpace).length <= rows) {
      hi = mid;
    } else {
      lo = mid;
    }
  }
  return wrapWords(words, hi, measure, spaceWidth, wideSpace);
}

export function formatCountdown(template: string, seconds: number): string {
  return template.replace(/\{seconds\}/g, String(seconds));
}
