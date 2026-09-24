import type { SpeakerStyle } from "./types.js";

export interface ResolvedColors {
  name: string;
  base: string;
  active: string;
  outline: string;
}

const FALLBACK_SPEAKER = "SPEAKER_00";
const FALLBACK: ResolvedColors = {
  name: "Vocal",
  base: "#f2f2f2",
  active: "#ffd54f",
  outline: "#000000",
};

export function resolveSpeakerColors(
  speakers: Record<string, SpeakerStyle> | undefined,
  speaker: string
): ResolvedColors {
  const entry =
    (speakers && (speakers[speaker] || speakers[FALLBACK_SPEAKER])) || undefined;
  if (!entry) {
    return { ...FALLBACK, name: speaker };
  }
  return {
    name: entry.name || speaker,
    base: entry.base_color || FALLBACK.base,
    active: entry.active_color || FALLBACK.active,
    outline: entry.outline_color || FALLBACK.outline,
  };
}

export function withAlpha(color: string, alpha: number): string {
  const hex = /^#([0-9a-f]{6})$/i.exec(color.trim());
  if (!hex) {
    return color;
  }
  const value = Number.parseInt(hex[1], 16);
  const r = (value >> 16) & 0xff;
  const g = (value >> 8) & 0xff;
  const b = value & 0xff;
  const a = Math.max(0, Math.min(1, alpha));
  return `rgba(${r}, ${g}, ${b}, ${a})`;
}
