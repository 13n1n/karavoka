from karavoka.lyrics import (
    Word,
    build_karaoke,
    clean_words,
    group_lines,
    words_from_transcription,
)


def w(text, start, end):
    return {"word": text, "start": start, "end": end}


def test_clean_words_drops_untimed_and_empty():
    raw = [
        w("never", 0.0, 0.4),
        {"word": "gonna", "start": None, "end": 0.8},
        {"word": "", "start": 1, "end": 2},
        w("give", 0.5, 0.9),
    ]
    cleaned = clean_words(raw)
    assert [word.w for word in cleaned] == ["never", "give"]


def test_clean_words_swaps_inverted_times():
    cleaned = clean_words([w("up", 2.0, 1.0)])
    assert cleaned[0].start == 1.0
    assert cleaned[0].end == 2.0


def test_group_lines_splits_on_gap():
    words = clean_words([w("a", 0.0, 0.4), w("b", 0.5, 0.9), w("c", 3.0, 3.4)])
    lines = group_lines(words, gap=0.6)
    assert len(lines) == 2
    assert lines[0]["start"] == 0.0
    assert lines[0]["end"] == 0.9
    assert [word["w"] for word in lines[1]["words"]] == ["c"]


def test_group_lines_splits_on_sentence_end_with_short_pause():
    words = clean_words([w("line.", 0.0, 0.5), w("next", 0.9, 1.3)])
    lines = group_lines(words, gap=5.0, sentence_gap=0.25)
    assert len(lines) == 2


def test_group_lines_keeps_sentence_together_without_pause():
    words = clean_words([w("line.", 0.0, 0.5), w("next", 0.55, 0.9)])
    lines = group_lines(words, gap=5.0, sentence_gap=0.25)
    assert len(lines) == 1


def test_group_lines_splits_on_max_chars():
    words = clean_words([w("abcdefghij", i * 1.0, i * 1.0 + 0.5) for i in range(6)])
    lines = group_lines(words, max_line_chars=25, gap=100)
    assert all(len(" ".join(word["w"] for word in line["words"])) <= 25 + 10 for line in lines)
    assert len(lines) >= 2


def test_group_lines_empty():
    assert group_lines([]) == []


def test_group_lines_single_word():
    lines = group_lines([Word("hello", 1.0, 1.5)])
    assert len(lines) == 1
    assert lines[0]["speaker"] == "SPEAKER_00"


def test_words_from_transcription_merges_segments_sorted():
    transcription = {
        "language": "en",
        "segments": [
            {"start": 2, "end": 3, "text": "b", "words": [w("b", 2.0, 2.5)]},
            {"start": 0, "end": 1, "text": "a", "words": [w("a", 0.0, 0.5)]},
        ],
    }
    words = words_from_transcription(transcription)
    assert [word.w for word in words] == ["a", "b"]


def test_build_karaoke_structure():
    lyric = ["never", "gonna", "give", "you", "up"]
    transcription = {
        "language": "en",
        "segments": [
            {
                "start": 0,
                "end": 2,
                "text": "never gonna give you up",
                "words": [w(word, 0.1 + i * 0.3, 0.35 + i * 0.3) for i, word in enumerate(lyric)],
            }
        ],
    }
    karaoke = build_karaoke(transcription, {"alpha": 0.5}, {"SPEAKER_00": {"base_color": "#fff"}}, {"gap": 0.6})
    assert karaoke["language"] == "en"
    assert karaoke["styling"] == {"alpha": 0.5}
    assert karaoke["speakers"]["SPEAKER_00"]["base_color"] == "#fff"
    assert karaoke["lines"]
    assert all("start" in line and "end" in line and "words" in line for line in karaoke["lines"])


def test_rickroll_excerpt_grouping():
    text = ["never", "gonna", "give", "you", "up", "never", "gonna", "let", "you", "down"]
    words = clean_words([w(word, 0.5 + i * 0.35, 0.75 + i * 0.35) for i, word in enumerate(text)])
    lines = group_lines(words, max_line_chars=18, gap=0.6)
    assert len(lines) >= 2
    joined = " ".join(word["w"] for line in lines for word in line["words"])
    assert joined == " ".join(text)
