"""OpenAI-compatible chat client for the LAN Qwen service (API.md)."""

from __future__ import annotations

import logging

import requests

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    pass


class LLMClient:
    def __init__(
        self,
        base_url: str,
        model: str = "b",
        timeout: float = 300.0,
        max_tokens: int = 16000,
        temperature: float = 0.0,
        retries: int = 1,
    ):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.retries = retries
        self.session = requests.Session()

    def chat(self, system: str, user: str) -> str:
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "chat_template_kwargs": {"enable_thinking": False},
        }
        last_error: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                response = self.session.post(f"{self.base_url}/v1/chat/completions", json=payload, timeout=self.timeout)
                response.raise_for_status()
                body = response.json()
                content = body["choices"][0]["message"]["content"]
                if not content or not content.strip():
                    raise LLMError("empty completion content")
                return content
            except (requests.RequestException, KeyError, IndexError, LLMError) as exc:
                last_error = exc
                log.warning("llm: attempt %d failed: %s", attempt + 1, exc)
        raise LLMError(f"llm request failed after {self.retries + 1} attempts: {last_error}")
