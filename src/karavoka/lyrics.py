"""Word-level timestamps grouped into displayable karaoke lines.

Grouping strategy (punctuation-driven):
- a line ends at a sentence terminator (dot preferred, also ``!``/``?``)
- a long silence (> ``break_gap``) forces a line break
- a capitalized word (Title Case) always starts a new line — ASR marks phrase
  starts with capitals even when it drops punctuation
- length overflow (only when ``max_line_chars`` > 0; 0 means unlimited) cuts at
  the nearest boundary followed by a capitalized word
- lines keep at least ``min_words`` words (short fragments merge into a neighbour)
- silences between words inside one line longer than ``wide_space`` are kept
  in-line and flagged ``wide_space`` so the renderer shows a big gap
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

SENTENCE_ENDINGS = (".", "!", "?")
SENTENCE_CLOSERS = "\"')]"
SENTENCE_CLOSERS += "\u201d\u2019"

DEFAULT_GROUPING = {
    "max_line_chars": 0,
    "min_words": 3,
    "break_gap": 2.0,
    "wide_space": 1.0,
}


@dataclass(slots=True)
class Word:
    w: str
    start: float
    end: float


def clean_words(raw_words: list[dict[str, Any]]) -> list[Word]:
    """Drop tokens the aligner could not time and coerce the rest."""
    cleaned: list[Word] = []
    for raw in raw_words:
        start, end = raw.get("start"), raw.get("end")
        text = str(raw.get("word", raw.get("w", ""))).strip()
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


def _ends_sentence(text: str) -> bool:
    return text.rstrip("".join(SENTENCE_CLOSERS)).endswith(SENTENCE_ENDINGS)


def _starts_capital(text: str) -> bool:
    first = text[:1]
    return first.isupper() or first.isdigit()


def _is_sentence_ending_word(word: Word) -> bool:
    return _ends_sentence(word.w)


def _mark_cuts(words: list[Word], max_line_chars: int, break_gap: float) -> list[bool]:
    n = len(words)
    cut = [False] * n
    for i in range(n - 1):
        if (
            _is_sentence_ending_word(words[i])
            or words[i + 1].start - words[i].end > break_gap
            or _starts_capital(words[i + 1].w)
        ):
            # ASR marks phrase starts with Title Case even when it drops punctuation
            cut[i] = True
    line_start = 0
    acc = 0
    for i, word in enumerate(words):
        extra = len(word.w) + (1 if i > line_start else 0)
        if max_line_chars > 0 and acc + extra > max_line_chars and i > line_start:
            boundary = i - 1
            for k in range(i - 1, line_start - 1, -1):
                if _starts_capital(words[k + 1].w) or _is_sentence_ending_word(words[k]):
                    boundary = k
                    break
            cut[boundary] = True
            line_start = boundary + 1
            acc = len(word.w)
        else:
            acc += extra
    return cut


def _split_by_cuts(words: list[Word], cut: list[bool]) -> list[list[Word]]:
    groups: list[list[Word]] = []
    current: list[Word] = []
    for i, word in enumerate(words):
        current.append(word)
        if cut[i]:
            groups.append(current)
            current = []
    if current:
        groups.append(current)
    return groups


def _merge_short(groups: list[list[Word]], min_words: int, max_line_chars: int, break_gap: float) -> list[list[Word]]:
    merged: list[list[Word]] = [list(group) for group in groups]
    soft_limit = int(max_line_chars * 1.33) if max_line_chars > 0 else 0

    def chars(words: list[Word]) -> int:
        return len(" ".join(w.w for w in words))

    def crosses_silence(left: list[Word], right: list[Word]) -> bool:
        return right[0].start - left[-1].end > break_gap

    def fits(words: list[Word]) -> bool:
        return soft_limit == 0 or chars(words) <= soft_limit

    changed = True
    while changed and len(merged) > 1:
        changed = False
        for i, group in enumerate(merged):
            if len(group) >= min_words:
                continue
            prev = merged[i - 1] if i > 0 else None
            nxt = merged[i + 1] if i + 1 < len(merged) else None
            back_ok = prev is not None and not crosses_silence(prev, group) and fits(prev + group)
            fwd_ok = nxt is not None and not crosses_silence(group, nxt) and fits(group + nxt)
            prev_complete = prev is not None and _is_sentence_ending_word(prev[-1])
            if fwd_ok and (prev_complete or not back_ok):
                merged[i] = group + merged[i + 1]
                del merged[i + 1]
            elif back_ok and not prev_complete:
                merged[i - 1] = merged[i - 1] + group
                del merged[i]
            elif fwd_ok:
                merged[i] = group + merged[i + 1]
                del merged[i + 1]
            else:
                continue
            changed = True
            break
    return merged


def line_dict(group: list[Word], speaker: str, wide_space: float) -> dict[str, Any]:
    words: list[dict[str, Any]] = []
    for i, word in enumerate(group):
        entry: dict[str, Any] = {"w": word.w, "start": round(word.start, 3), "end": round(word.end, 3)}
        if i > 0 and word.start - group[i - 1].end > wide_space:
            entry["wide_space"] = True
        words.append(entry)
    return {
        "start": round(group[0].start, 3),
        "end": round(group[-1].end, 3),
        "speaker": speaker,
        "words": words,
    }


def group_lines(
    words: list[Word],
    max_line_chars: int = 0,
    min_words: int = 3,
    break_gap: float = 2.0,
    wide_space: float = 1.0,
    speaker: str = "SPEAKER_00",
) -> list[dict[str, Any]]:
    if not words:
        return []
    cut = _mark_cuts(words, max_line_chars, break_gap)
    groups = _split_by_cuts(words, cut)
    groups = _merge_short(groups, min_words, max_line_chars, break_gap)
    return [line_dict(group, speaker, wide_space) for group in groups]


def lines_from_groups(
    groups: list[list[Word]],
    speaker: str = "SPEAKER_00",
    wide_space: float = 1.0,
) -> list[dict[str, Any]]:
    return [line_dict(group, speaker, wide_space) for group in groups if group]


def build_karaoke(
    transcription: dict[str, Any],
    styling: dict[str, Any],
    speakers: dict[str, Any],
    grouping: dict[str, Any],
    source: str = "heuristic",
) -> dict[str, Any]:
    params = {**DEFAULT_GROUPING, **{k: grouping[k] for k in DEFAULT_GROUPING if k in grouping}}
    words = words_from_transcription(transcription)
    lines = group_lines(
        words,
        max_line_chars=int(params["max_line_chars"]),
        min_words=int(params["min_words"]),
        break_gap=float(params["break_gap"]),
        wide_space=float(params["wide_space"]),
    )
    return {
        "version": 2,
        "language": transcription.get("language", "unknown"),
        "grouping": {**params, "source": source},
        "speakers": speakers,
        "styling": styling,
        "lines": lines,
    }
