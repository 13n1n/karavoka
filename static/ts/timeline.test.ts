import { describe, expect, it } from "vitest";
import type { Line, Word } from "./types.js";
import {
  FADE_DELAY,
  FADE_SPAN,
  MIN_CURRENT_SCALE,
  ROLL_LEAD,
  activeWordIndex,
  balancedWrap,
  captionAt,
  captionState,
  fitLine,
  formatCountdown,
  rowLayout,
  smoothstep,
  wordProgress,
  wrapWords,
} from "./timeline.js";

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

describe("balancedWrap", () => {
  const measure = (text: string) => text.length * 10;
  const words = (n: number): Word[] =>
    Array.from({ length: n }, (_, i) => ({ w: "ab", start: i, end: i + 1 }));
  it("splits rows near the middle instead of cramming the first row", () => {
    // 6 words of 20px, spaces 10px: total 170; greedy at 135 gives 4+2, balanced gives 3+3
    const rows = balancedWrap(words(6), 135, measure, 10);
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveLength(3);
    expect(rows[1]).toHaveLength(3);
  });
  it("keeps every row within maxWidth and drops no words", () => {
    const input = words(12);
    const rows = balancedWrap(input, 95, measure, 10);
    for (const row of rows) {
      const width = row.reduce((sum, word, i) => sum + measure(word.w) + (i ? 10 : 0), 0);
      expect(width).toBeLessThanOrEqual(95 + 1e-6);
    }
    expect(rows.flat().map((word) => word.w)).toEqual(input.map((word) => word.w));
  });
  it("returns a single row when it fits", () => {
    expect(balancedWrap(words(3), 200, measure, 10)).toHaveLength(1);
  });
});

describe("rowLayout", () => {
  const measure = (text: string) => text.length * 10;
  const ws = (texts: string[], wideFlags: boolean[] = []): Word[] =>
    texts.map((w, i) => {
      const word: Word = { w, start: i, end: i + 1 };
      if (wideFlags[i]) {
        word.wide_space = true;
      }
      return word;
    });

  it("assigns the gap AFTER each word, so word 1 never glues to word 0", () => {
    const layout = rowLayout(ws(["Hot", "summer", "nights,"]), measure, 10, 25);
    expect(layout.widths).toEqual([30, 60, 70]);
    expect(layout.gaps).toEqual([10, 10, 0]);
    // word 1 starts after word 0 plus a space
    expect(layout.widths[0] + layout.gaps[0]).toBe(40);
  });

  it("widens the gap between i and i+1 when word i+1 carries wide_space", () => {
    const layout = rowLayout(ws(["a", "b", "c"], [false, true]), measure, 10, 25);
    expect(layout.gaps).toEqual([25, 10, 0]);
  });

  it("totals widths plus gaps and yields zero gaps for single words", () => {
    const layout = rowLayout(ws(["a", "bc"]), measure, 10, 25);
    expect(layout.total).toBe(10 + 10 + 20);
    expect(rowLayout(ws(["solo"]), measure, 10, 25).gaps).toEqual([0]);
  });
});

describe("fitLine", () => {
  const scaledMeasure = () => {
    let scale = 1;
    return {
      applyScale: (s: number) => {
        scale = s;
      },
      measure: (text: string) => text.length * 10 * scale,
    };
  };
  const ws = (texts: string[]): Word[] => texts.map((w, i) => ({ w, start: i, end: i + 1 }));

  it("keeps the cap scale when the line already fits", () => {
    const m = scaledMeasure();
    const fit = fitLine(ws(["ab", "cd"]), { maxWidth: 100, capScale: 1, minScale: MIN_CURRENT_SCALE }, m.applyScale, m.measure);
    expect(fit.scale).toBe(1);
    expect(fit.rows).toHaveLength(1);
  });

  it("shrinks the font but never below 70% to fit a single row", () => {
    const m = scaledMeasure();
    // 4+5 chars + space = 100px at scale 1; 66px at 0.7 — must fit somewhere in [0.7, 1)
    const fit = fitLine(ws(["aaaa", "bbbbb"]), { maxWidth: 80, capScale: 1, minScale: MIN_CURRENT_SCALE }, m.applyScale, m.measure);
    expect(fit.rows).toHaveLength(1);
    expect(fit.scale).toBeGreaterThanOrEqual(0.7);
    expect(fit.scale).toBeLessThan(1);
  });

  it("wraps balanced at 70% when shrinking is not enough, dropping no words", () => {
    const m = scaledMeasure();
    const input = ws(["aaaa", "bbbb", "cccc", "dddd", "eeee", "ffff"]);
    const fit = fitLine(input, { maxWidth: 90, capScale: 1, minScale: MIN_CURRENT_SCALE }, m.applyScale, m.measure);
    expect(fit.scale).toBeCloseTo(0.7, 5);
    expect(fit.rows.length).toBeGreaterThan(1);
    expect(fit.rows.flat().map((word) => word.w)).toEqual(input.map((word) => word.w));
  });

  it("never shrinks below the requested floor for capped lines (next-line preview)", () => {
    const m = scaledMeasure();
    const input = ws(["aaaa", "bbbb", "cccc"]);
    const fit = fitLine(input, { maxWidth: 50, capScale: 0.5, minScale: 0.5 }, m.applyScale, m.measure);
    expect(fit.scale).toBe(0.5);
    expect(fit.rows.length).toBeGreaterThan(1);
    for (const row of fit.rows) {
      expect(row.length).toBeGreaterThan(0);
    }
  });

  it("returns no rows for an empty line", () => {
    const m = scaledMeasure();
    const fit = fitLine([], { maxWidth: 100, capScale: 1, minScale: 0.7 }, m.applyScale, m.measure);
    expect(fit.rows).toHaveLength(0);
    expect(fit.scale).toBe(1);
  });
});

describe("formatCountdown", () => {
  it("substitutes seconds", () => {
    expect(formatCountdown("Next lyrics in {seconds}s", 7)).toBe("Next lyrics in 7s");
    expect(formatCountdown("{seconds}..{seconds}", 2)).toBe("2..2");
  });
});

describe("captionState", () => {
  const A = line(10, 12, [["a1", 10, 11], ["a2", 11, 12]]);
  const B = line(22, 24, [["b1", 22, 23], ["b2", 23, 24]]);
  const C = line(30, 31, [["c1", 30, 31]]);
  const LINES = [A, B, C];

  it("idle: current + next always visible", () => {
    const st = captionState(LINES, 10.5, OPTS);
    expect(st.currentIndex).toBe(0);
    expect(st.nextIndex).toBe(1);
    expect(st.incoming).toBeNull();
    expect(st.roll).toBe(0);
    expect(st.fadeOut).toBe(0);
    expect(st.countdownSeconds).toBeNull();
  });

  it("roll starts exactly 0.4s before the next line", () => {
    const before = captionState(LINES, B.start - ROLL_LEAD - 0.01, OPTS);
    expect(before.incoming).toBeNull();
    expect(before.nextIndex).toBe(1);
    const at = captionState(LINES, B.start - ROLL_LEAD, OPTS);
    expect(at.incoming).toBe(B);
    expect(at.incomingIndex).toBe(1);
    expect(at.roll).toBe(0);
  });

  it("roll reaches 1 when the next line becomes current", () => {
    const st = captionState(LINES, B.start, OPTS);
    expect(st.roll).toBe(1);
    expect(st.current).toBe(B);
    expect(st.outgoing).toBe(A);
    expect(st.incoming).toBeNull();
  });

  it("fade starts 0.1s after next becomes current and completes at +0.3s", () => {
    const early = captionState(LINES, B.start + FADE_DELAY - 0.01, OPTS);
    expect(early.fadeOut).toBe(0);
    const mid = captionState(LINES, B.start + FADE_DELAY + FADE_SPAN / 2, OPTS);
    expect(mid.fadeOut).toBeGreaterThan(0.4);
    expect(mid.fadeOut).toBeLessThan(0.6);
    const done = captionState(LINES, B.start + FADE_DELAY + FADE_SPAN, OPTS);
    expect(done.outgoing).toBeNull();
  });

  it("transition window ends: incoming becomes current, next advances", () => {
    const st = captionState(LINES, B.start + 0.5, OPTS);
    expect(st.currentIndex).toBe(1);
    expect(st.incoming).toBeNull();
    expect(st.nextIndex).toBe(2);
    expect(st.roll).toBe(0);
  });

  it("countdown keeps the next line visible", () => {
    const st = captionState(LINES, 15, OPTS);
    expect(st.countdownSeconds).toBe(7);
    expect(st.next).toBe(B);
    expect(st.nextIndex).toBe(1);
  });

  it("countdown before the first line shows line 0 as next", () => {
    const st = captionState(LINES, 3, OPTS);
    expect(st.countdownSeconds).toBe(7);
    expect(st.nextIndex).toBe(0);
    expect(st.current).toBeNull();
  });

  it("pre-display keeps the first line in the next slot within resume threshold", () => {
    const st = captionState(LINES, 8, OPTS);
    expect(st.countdownSeconds).toBeNull();
    expect(st.nextIndex).toBe(0);
    expect(st.current).toBeNull();
  });

  it("first line rolls into the current slot 0.4s before it starts", () => {
    const st = captionState(LINES, 9.8, OPTS);
    expect(st.incoming).toBe(A);
    expect(st.incomingIndex).toBe(0);
    expect(st.roll).toBeGreaterThan(0);
    expect(st.roll).toBeLessThan(1);
  });

  it("after the last line: nothing", () => {
    const st = captionState(LINES, 40, OPTS);
    expect(st.current).toBeNull();
    expect(st.next).toBeNull();
    expect(st.countdownSeconds).toBeNull();
  });

  it("empty lines: empty state", () => {
    const st = captionState([], 5, OPTS);
    expect(st.current).toBeNull();
    expect(st.next).toBeNull();
  });

  it("time-derived determinism: same t yields identical state", () => {
    const t = B.start - 0.2;
    expect(captionState(LINES, t, OPTS)).toEqual(captionState(LINES, t, OPTS));
  });

  it("roll is monotonic across the transition", () => {
    let prev = -1;
    for (let t = B.start - ROLL_LEAD; t < B.start; t += 0.05) {
      const roll = captionState(LINES, t, OPTS).roll;
      expect(roll).toBeGreaterThanOrEqual(prev);
      prev = roll;
    }
    expect(prev).toBeLessThan(1);
    expect(captionState(LINES, B.start, OPTS).roll).toBe(1);
  });
});

describe("smoothstep", () => {
  it("clamps and eases", () => {
    expect(smoothstep(-1)).toBe(0);
    expect(smoothstep(2)).toBe(1);
    expect(smoothstep(0.5)).toBe(0.5);
  });
});

describe("wrapWords with wide spaces", () => {
  const measure = (text: string) => text.length * 10;
  it("breaks at a wide-space boundary when it does not fit", () => {
    const words = [
      { w: "aaaa", start: 0, end: 1 },
      { w: "bbbb", start: 2, end: 3, wide_space: true },
      { w: "cccc", start: 3.1, end: 4 },
    ];
    const rows = wrapWords(words, 90, measure, 5, 40);
    expect(rows.length).toBe(2);
    expect(rows[0].map((w) => w.w)).toEqual(["aaaa"]);
  });
  it("keeps a wide space inline when it fits", () => {
    const words = [
      { w: "aa", start: 0, end: 1 },
      { w: "bb", start: 2, end: 3, wide_space: true },
    ];
    const rows = wrapWords(words, 200, measure, 5, 40);
    expect(rows.length).toBe(1);
  });
});
