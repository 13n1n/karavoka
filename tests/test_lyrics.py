from karavoka.lyrics import (
    Word,
    build_karaoke,
    clean_words,
    group_lines,
    words_from_transcription,
)


def w(text, start, end):
    return {"word": text, "start": start, "end": end}


def words_from(text, step=0.4):
    return clean_words([w(word, 0.5 + i * step, 0.25 + (i + 1) * step) for i, word in enumerate(text.split())])


def test_clean_words_drops_untimed_and_empty():
    raw = [
        w("never", 0.0, 0.4),
        {"word": "gonna", "start": None, "end": 0.8},
        {"word": "", "start": 1, "end": 2},
        w("give", 0.5, 0.9),
    ]
    cleaned = clean_words(raw)
    assert [word.w for word in cleaned] == ["never", "give"]


def test_clean_words_accepts_draft_word_key():
    cleaned = clean_words([{"w": "hi", "start": 0.0, "end": 0.5}])
    assert [word.w for word in cleaned] == ["hi"]


def test_clean_words_swaps_inverted_times():
    cleaned = clean_words([w("up", 2.0, 1.0)])
    assert cleaned[0].start == 1.0
    assert cleaned[0].end == 2.0


def test_dot_is_preferred_cut():
    words = words_from("I just wanna tell you how I'm feeling. Gonna make you understand")
    lines = group_lines(words)
    assert len(lines) == 2
    assert lines[0]["words"][-1]["w"].endswith(".")
    assert lines[1]["words"][0]["w"] == "Gonna"


def test_exclamation_and_question_cut_too():
    lines = group_lines(words_from("Are you ready? Yes we are ready now"))
    assert len(lines) == 2
    assert lines[0]["words"][-1]["w"].endswith("?")


def test_min_words_merges_fragments():
    words = words_from("A one two. B. C three four five")
    lines = group_lines(words, min_words=3)
    assert all(len(line["words"]) >= 3 for line in lines)


def test_line_count_respects_min_words_default():
    lines = group_lines(words_from("never gonna give you up never gonna let you down"))
    assert len(lines) >= 1
    for line in lines[:-1]:
        assert len(line["words"]) >= 3


def test_last_line_may_be_short():
    lines = group_lines(words_from("one two three four. tail end"))
    assert len(lines) == 2
    assert len(lines[-1]["words"]) == 2


def test_break_gap_splits_long_silence():
    words = clean_words([w("a", 0.0, 0.4), w("b", 0.5, 0.9), w("c", 0.95, 1.3), w("d", 5.0, 5.4)])
    lines = group_lines(words, break_gap=2.0)
    assert len(lines) == 2
    assert [word["w"] for word in lines[1]["words"]] == ["d"]


def test_sub_break_gap_silence_becomes_wide_space():
    words = clean_words([w("a", 0.0, 0.4), w("b", 1.8, 2.2), w("c", 2.3, 2.7)])
    lines = group_lines(words, break_gap=2.0, wide_space=1.0)
    assert len(lines) == 1
    assert "wide_space" in lines[0]["words"][1]
    assert "wide_space" not in lines[0]["words"][2]


def test_no_wide_space_across_line_break():
    words = clean_words([w("a.", 0.0, 0.4), w("b", 3.0, 3.4), w("c", 3.5, 3.9)])
    lines = group_lines(words, break_gap=2.0, wide_space=1.0)
    assert len(lines) == 2
    assert all("wide_space" not in word for line in lines for word in line["words"])


def test_overflow_prefers_capital_start():
    text = "we're no strangers to love You know the rules and so do I"
    words = words_from(text, step=0.3)
    lines = group_lines(words, max_line_chars=26, min_words=3)
    assert len(lines) >= 2
    for line in lines[:-1]:
        joined = " ".join(word["w"] for word in line["words"])
        assert len(joined) <= int(26 * 1.33) + 8


def test_capitalized_word_starts_a_line_in_any_mode():
    text = "never gonna give you up Never gonna let you down Never gonna run around and desert you"
    words = words_from(text, step=0.3)
    for limit in (0, 42, 100):
        lines = group_lines(words, max_line_chars=limit)
        assert [ " ".join(w["w"] for w in line["words"]) for line in lines ] == [
            "never gonna give you up",
            "Never gonna let you down",
            "Never gonna run around and desert you",
        ]


def test_capitalized_split_fragments_merge_up_to_min_words():
    text = "and I just wanna tell you how I'm feeling Gotta make you understand"
    words = words_from(text, step=0.3)
    lines = group_lines(words, max_line_chars=0)
    grouped = [" ".join(w["w"] for w in line["words"]) for line in lines]
    # "I" alone would be 1 word — it merges backward; "Gotta make you understand" keeps 3
    assert grouped == ["and I just wanna tell you how I'm feeling", "Gotta make you understand"]
    assert all(len(line["words"]) >= 3 for line in lines)


def test_zero_limit_means_no_char_cuts_for_lowercase_text():
    text = "we're no strangers to love you know the rules and so do it"
    words = words_from(text, step=0.3)
    lines = group_lines(words, max_line_chars=0, min_words=3)
    assert len(lines) == 1
    assert len(lines[0]["words"]) == len(words)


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


def test_build_karaoke_structure_and_defaults():
    transcription = {
        "language": "en",
        "segments": [
            {
                "start": 0,
                "end": 2,
                "text": "never gonna give you up.",
                "words": [
                    w(word, 0.1 + i * 0.3, 0.35 + i * 0.3)
                    for i, word in enumerate(["never", "gonna", "give", "you", "up."])
                ],
            }
        ],
    }
    karaoke = build_karaoke(transcription, {"alpha": 0.5}, {"SPEAKER_00": {"base_color": "#fff"}}, {})
    assert karaoke["language"] == "en"
    assert karaoke["styling"] == {"alpha": 0.5}
    assert karaoke["speakers"]["SPEAKER_00"]["base_color"] == "#fff"
    assert karaoke["grouping"]["source"] == "heuristic"
    assert karaoke["grouping"]["min_words"] == 3
    assert len(karaoke["lines"]) == 1
    assert all("start" in line and "end" in line and "words" in line for line in karaoke["lines"])


def test_build_karaoke_passes_grouping_params():
    transcription = {
        "language": "en",
        "segments": [
            {"start": 0, "end": 5, "text": "x", "words": [w("a", 0, 1), w("b", 1, 2), w("c", 2, 3), w("d", 4.6, 5)]}
        ],
    }
    karaoke = build_karaoke(transcription, {}, {}, {"break_gap": 1.5, "wide_space": 0.5})
    assert karaoke["grouping"]["break_gap"] == 1.5
    assert len(karaoke["lines"]) == 2
