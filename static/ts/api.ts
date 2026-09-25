import type { KaraokeData, TrackStatus } from "./types.js";

// Reverse-proxy path mount (e.g. karavoka.vesnin.site/60ce/): the page head
// publishes the mount prefix; root-absolute navigations must include it.
export const BASE_PATH: string =
  document.querySelector('meta[name="karavoka-base"]')?.getAttribute("content") ?? "";

export function appUrl(path: string): string {
  return `${BASE_PATH}${path}`;
}

// All API calls go through here: paths are app-root-absolute ("/api/...") and
// get the mount prefix (BASE_PATH) applied — prefix changes stay invisible.
const kf = (path: string, init?: RequestInit): Promise<Response> =>
  globalThis.fetch(appUrl(path), init);

export interface TrackPayload {
  id: string;
  url: string;
  title: string;
  status: string;
  queue_position?: number | null;
  stage: string;
  stage_progress: number;
  overall_progress: number;
  detail: string;
  error: string | null;
  variants: string[];
  media_urls: Record<string, string>;
  karaoke: KaraokeData | null;
  max_line_chars?: number;
}

async function json<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body = await response.text();
    throw new Error(`${response.status}: ${body.slice(0, 200)}`);
  }
  return response.json() as Promise<T>;
}

export async function fetchTrack(id: string): Promise<TrackPayload> {
  const data = await json<{ track: TrackPayload }>(await kf(`/api/tracks/${id}`));
  return data.track;
}

export async function fetchTracks(): Promise<TrackPayload[]> {
  const data = await json<{ tracks: TrackPayload[] }>(await kf("/api/tracks"));
  return data.tracks;
}

export interface BackupEntry {
  name: string;
  when: number;
  size: number;
}

export async function createTrack(
  url: string,
  opts: { useLlm?: boolean; userLyrics?: string; maxLineChars?: number } = {}
): Promise<TrackPayload> {
  const data = await json<{ track: TrackPayload }>(
    await kf("/api/tracks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        url,
        use_llm: opts.useLlm ?? false,
        user_lyrics: opts.userLyrics ?? null,
        max_line_chars: opts.maxLineChars ?? 0,
      }),
    })
  );
  return data.track;
}

export async function deleteTrack(id: string): Promise<void> {
  const response = await kf(`/api/tracks/${id}`, { method: "DELETE" });
  if (!response.ok && response.status !== 404) {
    throw new Error(`${response.status}: ${(await response.text()).slice(0, 200)}`);
  }
}

export async function fetchStatus(id: string): Promise<TrackStatus> {
  return json<TrackStatus>(await kf(`/api/tracks/${id}/status`));
}

export async function updateKaraoke(
  id: string,
  changes: { styling?: Record<string, unknown>; speakers?: Record<string, unknown> }
): Promise<KaraokeData> {
  const data = await json<{ karaoke: KaraokeData }>(
    await kf(`/api/tracks/${id}/karaoke`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(changes),
    })
  );
  return data.karaoke;
}

export interface Poller {
  stop(): void;
}

async function emptyOk(response: Response): Promise<void> {
  if (!response.ok && response.status !== 404) {
    throw new Error(`${response.status}: ${(await response.text()).slice(0, 300)}`);
  }
}

export async function startEdit(id: string): Promise<void> {
  await emptyOk(await kf(`/api/tracks/${id}/edit/start`, { method: "POST" }));
}

export async function fetchDraft(id: string): Promise<KaraokeData> {
  const data = await json<{ karaoke: KaraokeData }>(await kf(`/api/tracks/${id}/edit`));
  return data.karaoke;
}

export async function saveDraft(id: string, karaoke: KaraokeData): Promise<void> {
  const response = await kf(`/api/tracks/${id}/edit`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ karaoke }),
  });
  if (!response.ok) {
    throw new Error((await response.text()).slice(0, 300));
  }
}

export async function fetchDraftRaw(id: string): Promise<string> {
  const response = await kf(`/api/tracks/${id}/edit/raw`);
  if (!response.ok) {
    throw new Error(`${response.status}`);
  }
  return response.text();
}

export async function saveDraftRaw(id: string, text: string): Promise<void> {
  const response = await kf(`/api/tracks/${id}/edit/raw`, { method: "PUT", body: text });
  if (!response.ok) {
    throw new Error((await response.text()).slice(0, 300));
  }
}

export async function submitDraft(id: string): Promise<string> {
  const data = await json<{ result: string }>(
    await kf(`/api/tracks/${id}/edit/submit`, { method: "POST" })
  );
  return data.result;
}

export async function cancelDraft(id: string): Promise<boolean> {
  const data = await json<{ discarded: boolean }>(
    await kf(`/api/tracks/${id}/edit/cancel`, { method: "POST" })
  );
  return data.discarded;
}

export async function fetchHistory(id: string): Promise<BackupEntry[]> {
  const data = await json<{ backups: BackupEntry[] }>(await kf(`/api/tracks/${id}/edit/history`));
  return data.backups;
}

export async function restoreBackup(id: string, name: string): Promise<string> {
  const data = await json<{ result: string }>(
    await kf(`/api/tracks/${id}/edit/history/${encodeURIComponent(name)}/restore`, { method: "POST" })
  );
  return data.result;
}

export type RealignMode = "llm" | "heuristic";

export async function realignDraft(
  id: string,
  opts: { mode: RealignMode; maxLineChars: number }
): Promise<KaraokeData> {
  const data = await json<{ karaoke: KaraokeData }>(
    await kf(`/api/tracks/${id}/edit/align`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode: opts.mode, max_line_chars: opts.maxLineChars }),
    })
  );
  return data.karaoke;
}

export function pollStatus(
  id: string,
  onUpdate: (status: TrackStatus) => void,
  intervalMs = 1000
): Poller {
  let stopped = false;
  let timer = 0;
  const tick = async () => {
    if (stopped) {
      return;
    }
    try {
      const status = await fetchStatus(id);
      onUpdate(status);
      if (status.status === "ready" || status.status === "failed") {
        return;
      }
    } catch (err) {
      if (err instanceof Error && err.message.startsWith("404")) {
        return;
      }
    }
    if (!stopped) {
      timer = window.setTimeout(tick, intervalMs);
    }
  };
  timer = window.setTimeout(tick, intervalMs);
  return {
    stop() {
      stopped = true;
      window.clearTimeout(timer);
    },
  };
}
