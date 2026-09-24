import { describe, expect, it } from "vitest";
import { resolveSpeakerColors, withAlpha } from "./colors.js";

describe("resolveSpeakerColors", () => {
  it("falls back to defaults for unknown speakers", () => {
    const colors = resolveSpeakerColors(undefined, "SPEAKER_09");
    expect(colors.base).toBe("#f2f2f2");
    expect(colors.active).toBe("#ffd54f");
    expect(colors.name).toBe("SPEAKER_09");
  });

  it("resolves the exact speaker", () => {
    const speakers = {
      SPEAKER_00: { name: "Rick", base_color: "#ffffff", active_color: "#00ffff", outline_color: "#222222" },
      SPEAKER_01: { name: "Choir", base_color: "#ff0000", active_color: "#00ff00" },
    };
    const colors = resolveSpeakerColors(speakers, "SPEAKER_01");
    expect(colors.name).toBe("Choir");
    expect(colors.active).toBe("#00ff00");
    expect(colors.outline).toBe("#000000");
  });

  it("falls back to SPEAKER_00 entry when speaker missing", () => {
    const speakers = { SPEAKER_00: { name: "Rick", base_color: "#123456", active_color: "#654321", outline_color: "#000000" } };
    const colors = resolveSpeakerColors(speakers, "SPEAKER_XX");
    expect(colors.base).toBe("#123456");
  });
});

describe("withAlpha", () => {
  it("converts hex to rgba", () => {
    expect(withAlpha("#ffd54f", 0.5)).toBe("rgba(255, 213, 79, 0.5)");
  });
  it("clamps alpha", () => {
    expect(withAlpha("#000000", 2)).toBe("rgba(0, 0, 0, 1)");
    expect(withAlpha("#000000", -1)).toBe("rgba(0, 0, 0, 0)");
  });
  it("passes through non-hex colors", () => {
    expect(withAlpha("red", 0.5)).toBe("red");
  });
});
