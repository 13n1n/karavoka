import { describe, expect, it, vi } from "vitest";

// api.js reads the mount base from a page meta tag at import time; this
// shims a minimal DOM for each fresh module load.
async function loadWithMeta(meta: string | null) {
  vi.resetModules();
  (globalThis as unknown as { document?: unknown }).document = {
    querySelector: (selector: string) =>
      selector === 'meta[name="karavoka-base"]' && meta !== null
        ? { getAttribute: () => meta }
        : null,
  };
  return await import("./api.js");
}

describe("appUrl", () => {
  it("joins the reverse-proxy mount prefix", async () => {
    const { appUrl } = await loadWithMeta("/60ce");
    expect(appUrl("/api/tracks")).toBe("/60ce/api/tracks");
    expect(appUrl("/track/abc")).toBe("/60ce/track/abc");
    expect(appUrl("/")).toBe("/60ce/");
  });

  it("passes root-absolute paths through when unmounted", async () => {
    const { appUrl } = await loadWithMeta(null);
    expect(appUrl("/api/tracks")).toBe("/api/tracks");
  });
});

describe("api fetch calls", () => {
  it("prefixes exactly once under a mount (no double prefix)", async () => {
    const calls: string[] = [];
    (globalThis as unknown as { fetch: unknown }).fetch = (input: RequestInfo | URL) => {
      calls.push(String(input));
      return Promise.resolve(new Response(JSON.stringify({ tracks: [] }), { status: 200 }));
    };
    const { fetchTracks } = await loadWithMeta("/60ce");
    await fetchTracks();
    expect(calls).toEqual(["/60ce/api/tracks"]);
  });

  it("stays root-absolute when unmounted", async () => {
    const calls: string[] = [];
    (globalThis as unknown as { fetch: unknown }).fetch = (input: RequestInfo | URL) => {
      calls.push(String(input));
      return Promise.resolve(new Response(JSON.stringify({ tracks: [] }), { status: 200 }));
    };
    const { fetchTracks } = await loadWithMeta(null);
    await fetchTracks();
    expect(calls).toEqual(["/api/tracks"]);
  });
});
