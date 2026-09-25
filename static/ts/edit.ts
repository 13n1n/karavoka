import {
  appUrl,
  cancelDraft,
  fetchDraft,
  fetchDraftRaw,
  fetchHistory,
  fetchTrack,
  pollStatus,
  realignDraft,
  restoreBackup,
  saveDraft,
  saveDraftRaw,
  startEdit,
  submitDraft,
} from "./api.js";
import type { RealignMode } from "./api.js";
import { setupPseudoFullscreen } from "./fullscreen.js";
import { KaraokeRenderer } from "./karaoke.js";
import { digitsOnlyField, parseLineLimit } from "./limit.js";
import type { KaraokeData, Word } from "./types.js";

const DEFAULT_VARIANT_ORDER = ["instrumental", "vocals", "original"];
const SAVE_DEBOUNCE_MS = 400;

interface Selection {
  li: number;
  wi: number;
}

function pickDefaultVariant(variants: string[]): string {
  for (const variant of DEFAULT_VARIANT_ORDER) {
    if (variants.includes(variant)) {
      return variant;
    }
  }
  return variants[0] ?? "";
}

function el<T extends HTMLElement>(id: string): T {
  const node = document.getElementById(id) as T | null;
  if (!node) {
    throw new Error(`missing element #${id}`);
  }
  return node;
}

function syncLine(karaoke: KaraokeData, li: number): void {
  const line = karaoke.lines[li];
  if (!line.words.length) {
    karaoke.lines.splice(li, 1);
    return;
  }
  line.start = Math.min(...line.words.map((w) => w.start));
  line.end = Math.max(...line.words.map((w) => w.end));
}

class EditController {
  private karaoke!: KaraokeData;
  private selected: Selection | null = null;
  private saveTimer = 0;
  private readonly video = el<HTMLVideoElement>("video");
  private readonly canvas = el<HTMLCanvasElement>("overlay");
  private readonly renderer: KaraokeRenderer;
  private readonly status = el("edit-status");
  private readonly error = el("edit-error");
  private readonly linesBox = el("lines");
  private readonly wordEditor = el("word-editor");
  private readonly weText = el<HTMLInputElement>("we-text");
  private readonly weStart = el<HTMLInputElement>("we-start");
  private readonly weEnd = el<HTMLInputElement>("we-end");

  constructor(private readonly trackId: string) {
    this.renderer = new KaraokeRenderer(this.video, this.canvas, null);
    this.renderer.start();
  }

  load(karaoke: KaraokeData): void {
    this.karaoke = karaoke;
    this.renderer.setKaraoke(karaoke);
    this.selected = null;
    this.wordEditor.hidden = true;
    this.renderLines();
  }

  setStatus(text: string): void {
    const now = new Date().toTimeString().slice(0, 8);
    this.status.textContent = `${text} (${now})`;
  }

  setError(text: string): void {
    this.error.textContent = text;
  }

  scheduleSave(): void {
    window.clearTimeout(this.saveTimer);
    this.saveTimer = window.setTimeout(() => {
      void this.flush();
    }, SAVE_DEBOUNCE_MS);
  }

  async flush(): Promise<void> {
    try {
      await saveDraft(this.trackId, this.karaoke);
      this.setStatus("draft saved");
      this.setError("");
    } catch (err) {
      this.setError(`save failed: ${String(err)}`);
    }
  }

  select(li: number, wi: number): void {
    this.selected = { li, wi };
    const word = this.karaoke.lines[li]?.words[wi];
    if (!word) {
      this.wordEditor.hidden = true;
      return;
    }
    this.wordEditor.hidden = false;
    this.weText.value = word.w;
    this.weStart.value = word.start.toFixed(2);
    this.weEnd.value = word.end.toFixed(2);
  }

  private selectedWord(): { word: Word; li: number; wi: number } | null {
    if (!this.selected) {
      return null;
    }
    const { li, wi } = this.selected;
    const word = this.karaoke.lines[li]?.words[wi];
    return word ? { word, li, wi } : null;
  }

  updateSelected(mutate: (word: Word) => void): void {
    const target = this.selectedWord();
    if (!target) {
      return;
    }
    mutate(target.word);
    if (target.word.end < target.word.start) {
      [target.word.start, target.word.end] = [target.word.end, target.word.start];
    }
    syncLine(this.karaoke, target.li);
    this.select(target.li, target.wi);
    this.renderLines();
    this.scheduleSave();
  }

  removeSelected(): void {
    const target = this.selectedWord();
    if (!target) {
      return;
    }
    this.karaoke.lines[target.li].words.splice(target.wi, 1);
    syncLine(this.karaoke, target.li);
    this.selected = null;
    this.wordEditor.hidden = true;
    this.renderLines();
    this.scheduleSave();
  }

  splitAtSelected(): void {
    const target = this.selectedWord();
    if (!target) {
      return;
    }
    const line = this.karaoke.lines[target.li];
    const tail = line.words.splice(target.wi + 1);
    if (tail.length === 0) {
      return;
    }
    const speaker = line.speaker;
    const newLine = {
      start: Math.min(...tail.map((w) => w.start)),
      end: Math.max(...tail.map((w) => w.end)),
      speaker,
      words: tail,
    };
    this.karaoke.lines.splice(target.li + 1, 0, newLine);
    syncLine(this.karaoke, target.li);
    this.renderLines();
    this.scheduleSave();
  }

  moveWord(from: Selection, toLi: number): void {
    const source = this.karaoke.lines[from.li];
    const target = this.karaoke.lines[toLi];
    if (!source || !target || from.li === toLi) {
      return;
    }
    const [word] = source.words.splice(from.wi, 1);
    if (!word) {
      return;
    }
    target.words.push(word);
    target.words.sort((a, b) => a.start - b.start);
    syncLine(this.karaoke, from.li);
    syncLine(this.karaoke, toLi);
    this.selected = null;
    this.wordEditor.hidden = true;
    this.renderLines();
    this.scheduleSave();
  }

  removeLine(li: number): void {
    this.karaoke.lines.splice(li, 1);
    this.selected = null;
    this.wordEditor.hidden = true;
    this.renderLines();
    this.scheduleSave();
  }

  seekTo(start: number): void {
    this.video.currentTime = Math.max(0, start);
    void this.video.play().catch(() => undefined);
  }

  renderLines(): void {
    this.linesBox.textContent = "";
    this.karaoke.lines.forEach((line, li) => {
      const row = document.createElement("div");
      row.className = "line-row";
      row.dataset.li = String(li);
      const head = document.createElement("div");
      head.className = "line-head";
      const time = document.createElement("span");
      time.className = "line-time";
      time.textContent = `${line.start.toFixed(1)}–${line.end.toFixed(1)}`;
      const play = document.createElement("button");
      play.type = "button";
      play.textContent = "▶";
      play.title = "play from this line";
      play.addEventListener("click", () => this.seekTo(line.start));
      const remove = document.createElement("button");
      remove.type = "button";
      remove.textContent = "✕ line";
      remove.title = "remove the whole line";
      remove.addEventListener("click", () => this.removeLine(li));
      head.append(time, play, remove);
      const words = document.createElement("div");
      words.className = "line-words";
      line.words.forEach((word, wi) => {
        const chip = document.createElement("span");
        chip.className = "word-chip";
        chip.textContent = word.w;
        chip.draggable = true;
        if (word.wide_space) {
          chip.classList.add("wide");
        }
        chip.addEventListener("click", () => this.select(li, wi));
        chip.addEventListener("dragstart", (event) => {
          if (!(event instanceof DragEvent) || !event.dataTransfer) {
            return;
          }
          event.dataTransfer.setData("text/plain", JSON.stringify({ li, wi }));
          event.dataTransfer.effectAllowed = "move";
        });
        words.append(chip);
      });
      row.addEventListener("dragover", (event) => {
        event.preventDefault();
        row.classList.add("drop-target");
      });
      row.addEventListener("dragleave", () => row.classList.remove("drop-target"));
      row.addEventListener("drop", (event) => {
        event.preventDefault();
        row.classList.remove("drop-target");
        if (!(event instanceof DragEvent) || !event.dataTransfer) {
          return;
        }
        try {
          const from = JSON.parse(event.dataTransfer.getData("text/plain")) as Selection;
          this.moveWord(from, li);
        } catch {
          /* ignore malformed drops */
        }
      });
      row.append(head, words);
      this.linesBox.append(row);
    });
  }

  get data(): KaraokeData {
    return this.karaoke;
  }
}

export async function initEdit(trackId: string): Promise<void> {
  const video = el<HTMLVideoElement>("video");
  const canvas = el<HTMLCanvasElement>("overlay");
  const processing = el("processing");
  const processingBar = processing.querySelector<HTMLElement>(".fill");
  const processingDetail = el("processing-detail");
  const processingError = el("processing-error");

  const boot = async () => {
    const track = await fetchTrack(trackId);
    if (track.status !== "ready" || !track.variants.length) {
      processing.hidden = false;
      if (track.status === "failed") {
        processingError.textContent = track.error || "processing failed";
        return;
      }
      pollStatus(trackId, (status) => {
        if (processingBar) {
          processingBar.style.width = `${status.overall_progress}%`;
        }
        processingDetail.textContent = `${status.stage || status.status}: ${status.detail || ""}`.replace(/: $/, "");
        if (status.status === "ready") {
          window.location.reload();
        }
        if (status.status === "failed") {
          processingError.textContent = status.error || "processing failed";
        }
      });
      return;
    }
    processing.hidden = true;
    video.src = track.media_urls[pickDefaultVariant(track.variants)];
    video.hidden = false;
    canvas.hidden = false;
    setupPseudoFullscreen(el("fs-button"), el("video").parentElement as HTMLElement);

    const edit = new EditController(trackId);
    await startEdit(trackId);
    edit.load(await fetchDraft(trackId));
    edit.setStatus("draft ready");

    const wireWordEditor = (): void => {
      const onText = () => edit.updateSelected((word) => {
        word.w = el<HTMLInputElement>("we-text").value.trim() || word.w;
      });
      el<HTMLInputElement>("we-text").addEventListener("change", onText);
      const onStart = () =>
        edit.updateSelected((word) => {
          word.start = Number.parseFloat(el<HTMLInputElement>("we-start").value);
        });
      const onEnd = () =>
        edit.updateSelected((word) => {
          word.end = Number.parseFloat(el<HTMLInputElement>("we-end").value);
        });
      el<HTMLInputElement>("we-start").addEventListener("change", onStart);
      el<HTMLInputElement>("we-end").addEventListener("change", onEnd);
      const nudge = (field: "start" | "end", delta: number) => () =>
        edit.updateSelected((word) => {
          word[field] = Math.max(0, word[field] + delta);
        });
      el("we-start-minus").addEventListener("click", nudge("start", -0.05));
      el("we-start-plus").addEventListener("click", nudge("start", 0.05));
      el("we-end-minus").addEventListener("click", nudge("end", -0.05));
      el("we-end-plus").addEventListener("click", nudge("end", 0.05));
    };
    wireWordEditor();
    el("we-play").addEventListener("click", () => {
      const inputs = { s: el<HTMLInputElement>("we-start").value };
      video.currentTime = Math.max(0, Number.parseFloat(inputs.s) || 0);
      void video.play().catch(() => undefined);
    });
    el("we-remove").addEventListener("click", () => edit.removeSelected());
    el("we-split").addEventListener("click", () => edit.splitAtSelected());

    const tabs: Array<[string, string]> = [
      ["tab-lines", "pane-lines"],
      ["tab-raw", "pane-raw"],
      ["tab-history", "pane-history"],
    ];
    for (const [tabId, paneId] of tabs) {
      el(tabId).addEventListener("click", () => {
        for (const [tid, pid] of tabs) {
          el(tid).classList.toggle("active", tid === tabId);
          el(pid).hidden = pid !== paneId;
        }
        if (tabId === "tab-raw") {
          void fetchDraftRaw(trackId)
            .then((text) => {
              el<HTMLTextAreaElement>("raw-text").value = text;
            })
            .catch((err) => edit.setError(String(err)));
        }
        if (tabId === "tab-history") {
          void loadHistory();
        }
      });
    }

    const loadHistory = async (): Promise<void> => {
      const select = el<HTMLSelectElement>("history-select");
      try {
        const backups = await fetchHistory(trackId);
        select.textContent = "";
        if (!backups.length) {
          const option = document.createElement("option");
          option.textContent = "(no backups yet)";
          option.value = "";
          select.append(option);
          return;
        }
        for (const backup of backups) {
          const option = document.createElement("option");
          option.value = backup.name;
          option.textContent = new Date(backup.when * 1000).toLocaleString();
          select.append(option);
        }
      } catch (err) {
        edit.setError(String(err));
      }
    };

    el("raw-save").addEventListener("click", async () => {
      try {
        await saveDraftRaw(trackId, el<HTMLTextAreaElement>("raw-text").value);
        edit.load(await fetchDraft(trackId));
        edit.setStatus("raw saved into draft");
        edit.setError("");
      } catch (err) {
        edit.setError(String(err));
      }
    });
    el("raw-reload").addEventListener("click", () => {
      void fetchDraftRaw(trackId)
        .then((text) => {
          el<HTMLTextAreaElement>("raw-text").value = text;
        })
        .catch((err) => edit.setError(String(err)));
    });
    el("history-refresh").addEventListener("click", () => void loadHistory());
    el("history-restore").addEventListener("click", async () => {
      const select = el<HTMLSelectElement>("history-select");
      const name = select.value;
      if (!name || !window.confirm(`Restore ${name} into karaoke.yaml?`)) {
        return;
      }
      try {
        const result = await restoreBackup(trackId, name);
        edit.setStatus(`rollback: ${result}`);
        edit.setError("");
        await loadHistory();
      } catch (err) {
        edit.setError(String(err));
      }
    });

    const wireRealign = (): void => {
      const button = el<HTMLButtonElement>("realign-button");
      const toggle = el("realign-toggle");
      const menu = el("realign-menu");
      const limitInput = el<HTMLInputElement>("realign-limit");
      const items = Array.from(menu.querySelectorAll<HTMLButtonElement>("button[data-mode]"));
      const storageKey = "karavoka-realign-mode";
      const labels: Record<RealignMode, string> = {
        llm: "Re-align with LLM",
        heuristic: "Re-align without LLM",
      };
      let mode: RealignMode = "llm";
      try {
        const stored = window.localStorage.getItem(storageKey);
        if (stored === "llm" || stored === "heuristic") {
          mode = stored;
        }
      } catch {
        /* localStorage unavailable */
      }
      let busy = false;
      const closeMenu = (): void => {
        menu.hidden = true;
        toggle.setAttribute("aria-expanded", "false");
      };
      const paint = (): void => {
        button.textContent = labels[mode];
        for (const item of items) {
          item.classList.toggle("active", (item.dataset.mode as RealignMode) === mode);
        }
      };
      const persist = (): void => {
        try {
          window.localStorage.setItem(storageKey, mode);
        } catch {
          /* localStorage unavailable */
        }
      };
      const run = async (chosen: RealignMode): Promise<void> => {
        if (busy) {
          return;
        }
        busy = true;
        button.disabled = true;
        edit.setStatus(chosen === "llm" ? "asking llm…" : "regrouping without llm…");
        try {
          const karaoke = await realignDraft(trackId, {
            mode: chosen,
            maxLineChars: parseLineLimit(limitInput.value),
          });
          edit.load(karaoke);
          edit.setStatus(chosen === "llm" ? "re-aligned with llm" : "re-aligned without llm");
          edit.setError("");
        } catch (err) {
          edit.setError(`re-align failed (draft unchanged): ${String(err)}`);
        } finally {
          busy = false;
          button.disabled = false;
        }
      };
      digitsOnlyField(limitInput);
      limitInput.value = String(Math.max(0, track.max_line_chars ?? 0));
      paint();
      button.addEventListener("click", () => void run(mode));
      toggle.addEventListener("click", (event) => {
        event.stopPropagation();
        menu.hidden = !menu.hidden;
        toggle.setAttribute("aria-expanded", menu.hidden ? "false" : "true");
      });
      for (const item of items) {
        item.addEventListener("click", () => {
          mode = (item.dataset.mode as RealignMode) === "heuristic" ? "heuristic" : "llm";
          persist();
          paint();
          closeMenu();
          void run(mode);
        });
      }
      document.addEventListener("click", (event) => {
        if (!menu.hidden && !menu.contains(event.target as Node)) {
          closeMenu();
        }
      });
      document.addEventListener("keydown", (event) => {
        if (event.key === "Escape" && !menu.hidden) {
          closeMenu();
        }
      });
    };
    wireRealign();

    el("submit-button").addEventListener("click", async () => {
      if (!window.confirm("Submit the draft? The previous karaoke.yaml is backed up.")) {
        return;
      }
      try {
        await edit.flush();
        await submitDraft(trackId);
        window.location.href = appUrl(`/track/${trackId}`);
      } catch (err) {
        edit.setError(String(err));
      }
    });
    el("cancel-button").addEventListener("click", async () => {
      if (!window.confirm("Discard the draft? Unsaved-by-submit changes are lost.")) {
        return;
      }
      try {
        await cancelDraft(trackId);
        window.location.href = appUrl(`/track/${trackId}`);
      } catch (err) {
        edit.setError(String(err));
      }
    });
  };

  await boot().catch((err) => {
    processingError.textContent = String(err);
  });
}
