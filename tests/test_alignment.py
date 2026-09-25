import json
from pathlib import Path

import pytest
import responses

from karavoka.alignment import (
    AlignmentError,
    apply_alignment,
    build_prompts,
    extract_json,
    parse_alignment,
)
from karavoka.lyrics import clean_words
from karavoka.services.llm_client import LLMClient, LLMError

BASE = "http://llm.test"
WORDS = clean_words(
    [
        {"word": "Never", "start": 0.0, "end": 0.4},
        {"word": "gonna", "start": 0.5, "end": 0.9},
        {"word": "give", "start": 1.0, "end": 1.3},
        {"word": "you", "start": 1.4, "end": 1.6},
        {"word": "up.", "start": 1.7, "end": 2.0},
        {"word": "Never", "start": 2.1, "end": 2.4},
        {"word": "gonna", "start": 2.5, "end": 2.9},
        {"word": "let", "start": 3.0, "end": 3.2},
        {"word": "you", "start": 3.3, "end": 3.5},
        {"word": "down", "start": 3.6, "end": 4.0},
    ]
)


def test_build_prompts_contains_words_and_lyrics():
    system, user = build_prompts(WORDS, "line one\nline two")
    assert "karaoke lyric alignment engine" in system
    assert "line one" in user
    assert "0|Never|0.00|0.40" in user
    assert "9|down|3.60|4.00" in user
    assert "keep lines under" not in system


def test_build_prompts_line_limit_rule():
    system, _ = build_prompts(WORDS, "lyrics", max_line_chars=24)
    assert "keep lines under ~24 characters" in system
    assert '"lines"' in system
    system_zero, _ = build_prompts(WORDS, "lyrics", max_line_chars=0)
    assert "keep lines under" not in system_zero


def test_extract_json_plain_fenced_and_noisy():
    assert extract_json('{"lines": [[0]]}') == {"lines": [[0]]}
    assert extract_json('```json\n{"lines": [[0]]}\n```') == {"lines": [[0]]}
    assert extract_json('Sure! Here you go:\n{"lines": [[0,1]]}\nhope that helps') == {"lines": [[0, 1]]}
    with pytest.raises(AlignmentError):
        extract_json("no json at all")


def test_parse_alignment_happy_path_with_drops_and_corrections():
    content = json.dumps(
        {
            "lines": [[0, 1, 2, 3, 4], [5, 6, 7, 8, 10 if False else 9]],
            "drops": [],
            "corrections": {"1": "gonna"},
        }
    )
    groups, corrections = parse_alignment(content, WORDS)
    assert groups == [[0, 1, 2, 3, 4], [5, 6, 7, 8, 9]]
    assert corrections == {1: "gonna"}


def test_parse_alignment_rejects_dup_and_missing_indices():
    with pytest.raises(AlignmentError, match="twice"):
        parse_alignment(json.dumps({"lines": [[0, 0], [1, 2]]}), WORDS)
    with pytest.raises(AlignmentError, match="not covered"):
        parse_alignment(json.dumps({"lines": [[0, 1, 2]]}), WORDS)
    with pytest.raises(AlignmentError, match="out of range"):
        parse_alignment(json.dumps({"lines": [[0, 1, 99]]}), WORDS)


def test_apply_alignment_keeps_times_and_applies_corrections():
    groups = [[0, 1, 2, 3, 4], [5, 6, 7, 8, 9]]
    lines = apply_alignment(WORDS, groups, {3: "ya"})
    assert len(lines) == 2
    assert lines[0]["words"][3]["w"] == "ya"
    assert lines[0]["words"][0]["w"] == "Never"
    assert lines[0]["start"] == 0.0
    assert lines[1]["end"] == 4.0
    assert lines[0]["words"][4]["w"] == "up."


def test_llm_client_chat_success(tmp_path: Path):
    with responses.RequestsMock() as rsps:
        rsps.post(
            f"{BASE}/v1/chat/completions",
            json={"choices": [{"message": {"content": '{"lines": [[0]]}'}}]},
        )
        client = LLMClient(BASE, retries=0)
        assert client.chat("sys", "usr") == '{"lines": [[0]]}'
        request = rsps.calls[0].request
        body = json.loads(request.body)
        assert body["model"] == "b"
        assert body["chat_template_kwargs"] == {"enable_thinking": False}
        assert body["messages"][0]["role"] == "system"


def test_llm_client_retries_then_fails(tmp_path: Path, monkeypatch):
    monkeypatch.setattr("karavoka.services.llm_client.LLMClient.__init__", LLMClient.__init__)
    import karavoka.services.llm_client as mod

    monkeypatch.setattr(mod.time, "sleep", lambda s: None) if hasattr(mod, "time") else None
    with responses.RequestsMock() as rsps:
        rsps.post(f"{BASE}/v1/chat/completions", status=503, json={"error": "busy"})
        client = LLMClient(BASE, retries=1)
        with pytest.raises(LLMError, match="2 attempts"):
            client.chat("sys", "usr")


def test_llm_client_empty_content_raises():
    with responses.RequestsMock() as rsps:
        rsps.post(f"{BASE}/v1/chat/completions", json={"choices": [{"message": {"content": ""}}]})
        client = LLMClient(BASE, retries=0)
        with pytest.raises(LLMError, match="empty"):
            client.chat("sys", "usr")
