"""LLM backends. The agent only needs ``chat(messages) -> str``."""
from __future__ import annotations

import json
import os
import urllib.error
import sys
import urllib.request
from typing import Protocol


def force_utf8_console() -> None:
    """Windows consoles default to cp1252; keep printing from crashing on non-ASCII data."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


class LLMError(RuntimeError):
    pass


class LLM(Protocol):
    def chat(self, messages: list[dict]) -> str: ...


class OllamaLLM:
    """Local model through Ollama's HTTP API (no key, no cost)."""

    def __init__(self, model: str | None = None, base_url: str | None = None,
                 timeout: float = 180.0, temperature: float = 0.0, num_ctx: int = 8192):
        self.model = model or os.environ.get("OLLAMA_MODEL", "qwen2.5-coder:7b")
        self.base_url = (base_url or os.environ.get("OLLAMA_HOST", "http://localhost:11434")).rstrip("/")
        if not self.base_url.startswith("http"):
            self.base_url = "http://" + self.base_url
        self.timeout = timeout
        self.temperature = temperature
        self.num_ctx = num_ctx
        # Talk to Ollama directly even when HTTP(S)_PROXY is set for other traffic.
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _request(self, path: str, payload: dict | None = None) -> dict:
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(self.base_url + path, data=data,
                                     headers={"Content-Type": "application/json"})
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="replace")[:300]
            if e.code == 404:
                raise LLMError(f"Model '{self.model}' not found. Run: ollama pull {self.model}") from e
            raise LLMError(f"Ollama HTTP {e.code}: {body}") from e
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            raise LLMError(f"Cannot reach Ollama at {self.base_url} ({e}). Is `ollama serve` running?") from e

    def chat(self, messages: list[dict]) -> str:
        out = self._request("/api/chat", {
            "model": self.model, "messages": messages, "stream": False,
            "options": {"temperature": self.temperature, "num_ctx": self.num_ctx},
        })
        try:
            return out["message"]["content"]
        except (KeyError, TypeError) as e:
            raise LLMError(f"Unexpected Ollama response: {str(out)[:200]}") from e

    def healthcheck(self) -> tuple[bool, str]:
        try:
            tags = self._request("/api/tags")
        except LLMError as e:
            return False, str(e)
        names = [m.get("name", "") for m in tags.get("models", [])]
        want = self.model if ":" in self.model else self.model + ":latest"
        if want in names or self.model in names:
            return True, f"Ollama is up and '{self.model}' is installed."
        return False, f"Ollama is up but '{self.model}' is not installed. Run: ollama pull {self.model}"


class ScriptedLLM:
    """Test double: returns canned replies in order, or calls a function."""

    def __init__(self, replies=None, fn=None):
        self.replies = list(replies or [])
        self.fn = fn
        self.calls: list[list[dict]] = []

    def chat(self, messages: list[dict]) -> str:
        self.calls.append(messages)
        if self.fn:
            return self.fn(messages)
        if not self.replies:
            raise LLMError("ScriptedLLM ran out of replies")
        return self.replies.pop(0)
