import { describe, expect, it } from "vitest";
import type { Line, Word } from "./types.js";
import { activeWordIndex, captionAt, formatCountdown, wordProgress, wrapWords } from "./timeline.js";

const OPTS = { gapThreshold: 5, resumeThreshold: 3 };

function line(start: number, end: number, words: [string, number, number][]): Line {
  return {
    start,
    end,
    speaker: "SPEAKER_00",
    words: words.map(([w, s, e]) => ({ w, start: s, end: e })),
  };
}

const LINES: Line[] = [
  line(10, 12, [
    ["never", 10, 10.4],
    ["gonna", 10.5, 11.0],
  ]),
  line(22, 24, [
    ["give", 22, 22.5],
    ["up", 22.6, 24.0],
  ]),
  line(30, 31, [["end", 30, 31]]),
];

describe("captionAt", () => {
  it("returns none for empty lyrics", () => {
    expect(captionAt([], 5, OPTS)).toEqual({ kind: "none" });
  });

  it("shows countdown before first line when far away", () => {
    const caption = captionAt(LINES, 3, OPTS);
    expect(caption.kind).toBe("countdown");
    if (caption.kind === "countdown") {
      expect(caption.seconds).toBe(7);
      expect(caption.nextLineIndex).toBe(0);
    }
  });

  it("pre-displays first line when within resume threshold", () => {
    const caption = captionAt(LINES, 8, OPTS);
    expect(caption.kind).toBe("line");
    expect(caption.kind === "line" && caption.lineIndex).toBe(0);
  });

  it("pre-displays first line for a short overall gap", () => {
    const short: Line[] = [line(4, 6, [["a", 4, 6]])];
    const caption = captionAt(short, 0.5, OPTS);
    expect(caption.kind).toBe("line");
  });

  it("shows the active line while singing", () => {
    const caption = captionAt(LINES, 10.7, OPTS);
    expect(caption.kind === "line" && caption.lineIndex).toBe(0);
    const later = captionAt(LINES, 23.0, OPTS);
    expect(later.kind === "line" && later.lineIndex).toBe(1);
  });

  it("shows countdown during a long gap between lines", () => {
    const caption = captionAt(LINES, 15, OPTS);
    expect(caption.kind).toBe("countdown");
    if (caption.kind === "countdown") {
      expect(caption.seconds).toBe(7);
      expect(caption.nextLineIndex).toBe(1);
    }
  });

  it("hides countdown and shows next line within resume threshold", () => {
    const caption = captionAt(LINES, 20, OPTS);
    expect(caption.kind === "line" && caption.lineIndex).toBe(1);
  });

  it("keeps next line visible for short gaps (line-by-line)", () => {
    const short: Line[] = [line(0, 2, [["a", 0, 2]]), line(4.5, 6, [["b", 4.5, 6]])];
    const caption = captionAt(short, 3.0, OPTS);
    expect(caption.kind === "line" && caption.lineIndex).toBe(1);
  });

  it("returns none after the last line", () => {
    expect(captionAt(LINES, 40, OPTS)).toEqual({ kind: "none" });
  });

  it("countdown respects custom thresholds", () => {
    const opts = { gapThreshold: 2, resumeThreshold: 1 };
    const lines: Line[] = [line(0, 1, [["a", 0, 1]]), line(6, 7, [["b", 6, 7]])];
    expect(captionAt(lines, 2.5, opts).kind).toBe("countdown");
    expect(captionAt(lines, 5.5, opts).kind).toBe("line");
  });
});

describe("wordProgress", () => {
  const word: Word = { w: "up", start: 10, end: 12 };
  it("clamps before and after", () => {
    expect(wordProgress(word, 9)).toBe(0);
    expect(wordProgress(word, 13)).toBe(1);
  });
  it("interpolates inside the word", () => {
    expect(wordProgress(word, 11)).toBeCloseTo(0.5);
  });
  it("degenerate word is instantly sung", () => {
    expect(wordProgress({ w: "x", start: 5, end: 5 }, 5)).toBe(1);
  });
});

describe("activeWordIndex", () => {
  it("tracks the last started word", () => {
    const l = line(0, 3, [
      ["a", 0, 1],
      ["b", 1.5, 2],
      ["c", 2.5, 3],
    ]);
    expect(activeWordIndex(l, -1)).toBe(-1);
    expect(activeWordIndex(l, 0.5)).toBe(0);
    expect(activeWordIndex(l, 1.6)).toBe(1);
    expect(activeWordIndex(l, 9)).toBe(2);
  });
});

describe("wrapWords", () => {
  const measure = (text: string) => text.length * 10;
  it("wraps to the next row when the line is larger", () => {
    const words = [1, 2, 3, 4, 5].map((n) => ({ w: `w${n}`, start: n, end: n + 1 }));
    const rows = wrapWords(words, 50, measure, 5);
    expect(rows.length).toBeGreaterThan(1);
    for (const row of rows) {
      const width = row.reduce((sum, word, i) => sum + measure(word.w) + (i ? 5 : 0), 0);
      expect(width).toBeLessThanOrEqual(50);
    }
    expect(rows.flat().map((word) => word.w)).toEqual(words.map((word) => word.w));
  });
  it("keeps a single row when it fits", () => {
    const words = [{ w: "abc", start: 0, end: 1 }];
    expect(wrapWords(words, 100, measure, 5)).toHaveLength(1);
  });
});

describe("formatCountdown", () => {
  it("substitutes seconds", () => {
    expect(formatCountdown("Next lyrics in {seconds}s", 7)).toBe("Next lyrics in 7s");
    expect(formatCountdown("{seconds}..{seconds}", 2)).toBe("2..2");
  });
});
