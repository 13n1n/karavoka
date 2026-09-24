import type { KaraokeData, TrackStatus } from "./types.js";

export interface TrackPayload {
  id: string;
  url: string;
  title: string;
  status: string;
  stage: string;
  stage_progress: number;
  overall_progress: number;
  detail: string;
  error: string | null;
  variants: string[];
  media_urls: Record<string, string>;
  karaoke: KaraokeData | null;
}

async function json<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body = await response.text();
    throw new Error(`${response.status}: ${body.slice(0, 200)}`);
  }
  return response.json() as Promise<T>;
}

export async function fetchTrack(id: string): Promise<TrackPayload> {
  const data = await json<{ track: TrackPayload }>(await fetch(`/api/tracks/${id}`));
  return data.track;
}

export async function fetchTracks(): Promise<TrackPayload[]> {
  const data = await json<{ tracks: TrackPayload[] }>(await fetch("/api/tracks"));
  return data.tracks;
}

export async function createTrack(url: string): Promise<TrackPayload> {
  const data = await json<{ track: TrackPayload }>(
    await fetch("/api/tracks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url }),
    })
  );
  return data.track;
}

export async function deleteTrack(id: string): Promise<void> {
  const response = await fetch(`/api/tracks/${id}`, { method: "DELETE" });
  if (!response.ok && response.status !== 404) {
    throw new Error(`${response.status}: ${(await response.text()).slice(0, 200)}`);
  }
}

export async function fetchStatus(id: string): Promise<TrackStatus> {
  return json<TrackStatus>(await fetch(`/api/tracks/${id}/status`));
}

export async function updateKaraoke(
  id: string,
  changes: { styling?: Record<string, unknown>; speakers?: Record<string, unknown> }
): Promise<KaraokeData> {
  const data = await json<{ karaoke: KaraokeData }>(
    await fetch(`/api/tracks/${id}/karaoke`, {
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
