"""Word-level timestamps grouped into displayable karaoke lines."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

SENTENCE_ENDINGS = (".", "!", "?")


@dataclass(slots=True)
class Word:
    w: str
    start: float
    end: float


def clean_words(raw_words: Iterable[dict[str, Any]]) -> list[Word]:
    """Drop tokens the aligner could not time and coerce the rest."""
    cleaned: list[Word] = []
    for raw in raw_words:
        start, end = raw.get("start"), raw.get("end")
        text = str(raw.get("word", "")).strip()
        if start is None or end is None or not text:
            continue
        start_f, end_f = float(start), float(end)
        if end_f < start_f:
            start_f, end_f = end_f, start_f
        cleaned.append(Word(text, start_f, end_f))
    return cleaned


def words_from_transcription(transcription: dict[str, Any]) -> list[Word]:
    words: list[Word] = []
    for segment in transcription.get("segments", []):
        words.extend(clean_words(segment.get("words", [])))
    return sorted(words, key=lambda word: word.start)


SENTENCE_CLOSERS = ['"', "'", ")", "]", "\u201d", "\u2019"]


def _ends_sentence(text: str) -> bool:
    return text.rstrip("".join(SENTENCE_CLOSERS)).endswith(SENTENCE_ENDINGS)


def group_lines(
    words: list[Word],
    max_line_chars: int = 42,
    gap: float = 0.6,
    sentence_gap: float = 0.25,
    speaker: str = "SPEAKER_00",
) -> list[dict[str, Any]]:
    """Split a flat word stream into karaoke lines.

    A break happens after a word when: the next word starts after a long gap,
    the previous word ended a sentence (with at least a small pause), or the
    line would exceed ``max_line_chars`` (long lines wrap on the canvas, this
    only bounds how much wrapping is needed).
    """
    lines: list[dict[str, Any]] = []
    current: list[Word] = []
    current_len = 0

    def flush() -> None:
        nonlocal current, current_len
        if current:
            lines.append(
                {
                    "start": current[0].start,
                    "end": current[-1].end,
                    "speaker": speaker,
                    "words": [{"w": w.w, "start": round(w.start, 3), "end": round(w.end, 3)} for w in current],
                }
            )
        current, current_len = [], 0

    for word in words:
        if current:
            prev = current[-1]
            pause = word.start - prev.end
            joined_len = current_len + 1 + len(word.w)
            if pause > gap or (_ends_sentence(prev.w) and pause > sentence_gap) or joined_len > max_line_chars:
                flush()
        current.append(word)
        current_len = len(word.w) if len(current) == 1 else current_len + 1 + len(word.w)
    flush()
    return lines


def build_karaoke(
    transcription: dict[str, Any],
    styling: dict[str, Any],
    speakers: dict[str, Any],
    grouping: dict[str, Any],
) -> dict[str, Any]:
    words = words_from_transcription(transcription)
    lines = group_lines(
        words,
        max_line_chars=int(grouping.get("max_line_chars", 42)),
        gap=float(grouping.get("gap", 0.6)),
        sentence_gap=float(grouping.get("sentence_gap", 0.25)),
    )
    return {
        "version": 1,
        "language": transcription.get("language", "unknown"),
        "grouping": {
            "max_line_chars": grouping.get("max_line_chars", 42),
            "gap": grouping.get("gap", 0.6),
            "sentence_gap": grouping.get("sentence_gap", 0.25),
        },
        "speakers": speakers,
        "styling": styling,
        "lines": lines,
    }
