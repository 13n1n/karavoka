import type { Line, Word } from "./types.js";

export interface TimingOptions {
  gapThreshold: number;
  resumeThreshold: number;
}

export type Caption =
  | { kind: "line"; lineIndex: number; line: Line }
  | { kind: "countdown"; seconds: number; nextLineIndex: number; nextLine: Line }
  | { kind: "none" };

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
  spaceWidth: number
): Word[][] {
  const rows: Word[][] = [];
  let row: Word[] = [];
  let rowWidth = 0;
  for (const word of words) {
    const w = measure(word.w);
    const add = row.length === 0 ? w : spaceWidth + w;
    if (row.length > 0 && rowWidth + add > maxWidth) {
      rows.push(row);
      row = [word];
      rowWidth = w;
    } else {
      row.push(word);
      rowWidth += add;
    }
  }
  if (row.length > 0) {
    rows.push(row);
  }
  return rows;
}

export function formatCountdown(template: string, seconds: number): string {
  return template.replace(/\{seconds\}/g, String(seconds));
}
