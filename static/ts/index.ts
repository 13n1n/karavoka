import { appUrl, createTrack, deleteTrack, fetchTracks, pollStatus } from "./api.js";
import type { Poller, TrackPayload } from "./api.js";
import { digitsOnlyField, parseLineLimit } from "./limit.js";

const pollers = new Map<string, Poller>();

interface Elements {
  form: HTMLFormElement;
  input: HTMLInputElement;
  error: HTMLElement;
  tbody: HTMLElement;
}

function rowHtml(track: TrackPayload): string {
  const progress = track.overall_progress ?? 0;
  const ready = track.status === "ready";
  const failed = track.status === "failed";
  const badge = failed ? "failed" : track.status;
  return `
    <td class="title"><a href="${appUrl(`/track/${track.id}`)}">${escapeHtml(track.title || track.id)}</a></td>
    <td><span class="badge ${badge}">${badge}</span></td>
    <td class="progress-cell">
      <div class="bar"><div class="fill" style="width:${progress}%"></div></div>
      <span class="detail">${escapeHtml(track.detail || track.stage || "")}</span>
    </td>
    <td>${failed ? `<span class="error-text">${escapeHtml(track.error || "")}</span>` : ""}</td>
    <td><a href="${appUrl(`/track/${track.id}`)}" class="open ${ready ? "" : "disabled"}">${ready ? "Open" : "…"}</a></td>
    <td class="actions">
      <button type="button" class="remove" data-id="${track.id}"
        title="Stop processing and delete all files">✕</button>
    </td>
  `;
}

function escapeHtml(value: string): string {
  return value
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function trackRow(track: TrackPayload, tbody: HTMLElement): HTMLTableRowElement {
  let row = document.getElementById(`track-${track.id}`) as HTMLTableRowElement | null;
  if (!row) {
    row = document.createElement("tr");
    row.id = `track-${track.id}`;
    tbody.prepend(row);
  }
  row.innerHTML = rowHtml(track);
  return row;
}

function watch(trackId: string): void {
  const poller = pollStatus(trackId, (status) => {
    const row = document.getElementById(`track-${trackId}`);
    if (!row) {
      return;
    }
    const cells = row.querySelectorAll("td");
    if (cells.length >= 3) {
      const qp = status.queue_position ?? null;
      (cells[1] as HTMLElement).innerHTML = `<span class="badge ${status.status}">${qp ? `${status.status} · #${qp}` : status.status}</span>`;
      (cells[2] as HTMLElement).innerHTML =
        `<div class="bar"><div class="fill" style="width:${status.overall_progress}%"></div></div>` +
        `<span class="detail">${escapeHtml(status.detail || status.stage || "")}</span>`;
      if (status.status === "failed" && cells[3]) {
        cells[3].innerHTML = `<span class="error-text">${escapeHtml(status.error || "")}</span>`;
      }
    }
    if (status.status === "ready") {
      window.setTimeout(() => window.location.reload(), 600);
    }
  });
  pollers.set(trackId, poller);
}

async function removeTrack(trackId: string): Promise<void> {
  try {
    await deleteTrack(trackId);
  } finally {
    pollers.get(trackId)?.stop();
    pollers.delete(trackId);
    document.getElementById(`track-${trackId}`)?.remove();
  }
}

export function initIndex(): void {
  const form = document.getElementById("add-form") as HTMLFormElement;
  const input = document.getElementById("add-url") as HTMLInputElement;
  const errorBox = document.getElementById("add-error") as HTMLElement;
  const tbody = document.getElementById("tracks-body") as HTMLElement;
  const elements: Elements = { form, input, error: errorBox, tbody };
  digitsOnlyField(document.getElementById("add-line-limit") as HTMLInputElement);

  tbody.addEventListener("click", (event) => {
    const target = event.target as HTMLElement;
    if (!target.classList.contains("remove")) {
      return;
    }
    const trackId = target.dataset.id;
    if (!trackId || !window.confirm(`Remove track ${trackId}?\nStops processing and deletes all its files.`)) {
      return;
    }
    void removeTrack(trackId);
  });

  fetchTracks()
    .then((tracks) => {
      for (const track of tracks) {
        trackRow(track, elements.tbody);
        if (track.status === "queued" || track.status === "processing") {
          watch(track.id);
        }
      }
    })
    .catch((err) => {
      elements.error.textContent = String(err);
    });

  elements.form.addEventListener("submit", async (event) => {
    event.preventDefault();
    elements.error.textContent = "";
    const url = elements.input.value.trim();
    if (!url) {
      return;
    }
    const useLlm = (document.getElementById("add-llm") as HTMLInputElement).checked;
    const userLyrics = (document.getElementById("add-lyrics") as HTMLTextAreaElement).value.trim();
    const maxLineChars = parseLineLimit((document.getElementById("add-line-limit") as HTMLInputElement).value);
    try {
      const track = await createTrack(url, { useLlm, userLyrics, maxLineChars });
      elements.input.value = "";
      trackRow(track, elements.tbody);
      watch(track.id);
    } catch (err) {
      elements.error.textContent = String(err);
    }
  });
}
