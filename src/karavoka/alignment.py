"""LLM-driven lyric alignment: prompts, lenient JSON parsing, validation."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from .lyrics import Word, lines_from_groups
from .services.llm_client import LLMClient, LLMError

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are a karaoke lyric alignment engine. You receive:
- LYRICS: the authoritative text of the song (may contain line breaks marking intended lines)
- TIMED WORDS: one word per line as `index|word|start_seconds|end_seconds`, in playback order

Return ONLY compact JSON, no prose, no markdown fences:
{"lines": [[0,1,2],[3,4,5]], "drops": [7], "corrections": {"3": "corrected word"}}

Rules:
- "lines" partitions the word indices into display lines, in playback order.
- Split by narrative and musical phrasing: each line is one clause, lyric
  phrase, or breath group of the song; never merge two phrases into one line
  and never split mid-phrase.
- Use the timings in TIMED WORDS: a pause between consecutive words (~0.4 s
  or more) usually marks a phrase boundary — prefer ending the line there
  when the meaning allows it.
- Keep sibling phrases parallel: repeated melodic patterns (e.g. every
  "Never gonna …") each become their own line of similar length.
- Prefer ending a line at a sentence dot; each line has at least 3 words unless the
  lyrics force fewer{char_rule}.
- If LYRICS has explicit line breaks, use them as the primary guide for line boundaries.
- "corrections" fixes obvious ASR spelling errors only; never invent words that are
  absent from TIMED WORDS.
- "drops" lists indices of non-lyrical noise (applause markers, speaker tags); use it sparingly.
- Every index must appear exactly once across "lines" or "drops"."""

USER_TEMPLATE = """LYRICS:
{lyrics}

TIMED WORDS:
{words}"""


class AlignmentError(RuntimeError):
    pass


def build_prompts(words: list[Word], lyrics: str, max_line_chars: int = 0) -> tuple[str, str]:
    timed = "\n".join(f"{i}|{w.w}|{w.start:.2f}|{w.end:.2f}" for i, w in enumerate(words))
    char_rule = (
        f"; keep lines under ~{int(max_line_chars)} characters where the lyrics allow it"
        if max_line_chars and max_line_chars > 0
        else ""
    )
    system = SYSTEM_PROMPT.replace("{char_rule}", char_rule)
    return system, USER_TEMPLATE.format(lyrics=lyrics.strip() or "(no lyrics provided)", words=timed)


def extract_json(content: str) -> dict[str, Any]:
    text = content.strip()
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.DOTALL)
    if fence:
        text = fence.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise AlignmentError("no JSON object found in LLM output")
    try:
        parsed = json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise AlignmentError(f"invalid JSON from LLM: {exc}") from exc
    if not isinstance(parsed, dict):
        raise AlignmentError("LLM JSON is not an object")
    return parsed


def parse_alignment(content: str, words: list[Word]) -> tuple[list[list[int]], dict[int, str]]:
    """Validate LLM output; returns (index groups, corrections)."""
    parsed = extract_json(content)
    raw_lines = parsed.get("lines")
    if not isinstance(raw_lines, list) or not raw_lines:
        raise AlignmentError("LLM output has no lines")
    drops = parsed.get("drops") or []
    corrections_raw = parsed.get("corrections") or {}
    n = len(words)
    seen: set[int] = set()
    groups: list[list[int]] = []
    for raw in raw_lines:
        if not isinstance(raw, list):
            raise AlignmentError("lines entries must be index arrays")
        group: list[int] = []
        for idx in raw:
            if not isinstance(idx, int) or not 0 <= idx < n:
                raise AlignmentError(f"index {idx!r} out of range")
            if idx in seen:
                raise AlignmentError(f"index {idx} used twice")
            seen.add(idx)
            group.append(idx)
        if group:
            groups.append(group)
    allowed = seen | {i for i in drops if isinstance(i, int) and 0 <= i < n}
    if allowed != set(range(n)):
        missing = sorted(set(range(n)) - allowed)
        raise AlignmentError(f"word indices not covered: {missing[:10]}")
    corrections = {int(k): str(v) for k, v in corrections_raw.items() if str(k).isdigit() and int(k) < n}
    return groups, corrections


def apply_alignment(
    words: list[Word],
    groups: list[list[int]],
    corrections: dict[int, str],
    speaker: str = "SPEAKER_00",
    wide_space: float = 1.0,
) -> list[dict[str, Any]]:
    fixed = [Word(corrections.get(i, w.w), w.start, w.end) for i, w in enumerate(words)]
    word_groups = [[fixed[idx] for idx in group] for group in groups]
    return lines_from_groups(word_groups, speaker, wide_space)


def align_with_llm(
    client: LLMClient,
    words: list[Word],
    lyrics: str,
    speaker: str = "SPEAKER_00",
    wide_space: float = 1.0,
    max_line_chars: int = 0,
) -> list[dict[str, Any]]:
    if not words:
        raise AlignmentError("no timed words to align")
    system, user = build_prompts(words, lyrics, max_line_chars=max_line_chars)
    log.info("align: asking llm to align %d words (%d lyrics chars)", len(words), len(lyrics))
    content = client.chat(system, user)
    groups, corrections = parse_alignment(content, words)
    return apply_alignment(words, groups, corrections, speaker, wide_space)


__all__ = [
    "AlignmentError",
    "LLMClient",
    "LLMError",
    "align_with_llm",
    "apply_alignment",
    "build_prompts",
    "extract_json",
    "parse_alignment",
]
