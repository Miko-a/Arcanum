"""Groq chat completions, shared by the query parser and the answer generator.

Settings (backend_db_parser/.env or the shell):
    GROQ_API_KEY   required
    GROQ_MODEL     default qwen/qwen3.8-27b
"""

from __future__ import annotations

import os
import re
import time
from typing import Any, Optional

import requests
from dotenv import load_dotenv

from kb.paths import ROOT

GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_GROQ_MODEL = "qwen/qwen3.8-27b"
MAX_RETRY_WAIT_SECONDS = 10.0
DEFAULT_MAX_RETRIES = 3
DEFAULT_BACKOFF_BASE = 1.0


class GroqError(RuntimeError):
    """Groq could not be reached or returned an unusable answer."""


class GroqClient:
    def __init__(
        self,
        *,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        timeout: int = 30,
        max_retries: int = DEFAULT_MAX_RETRIES,
        backoff_base: float = DEFAULT_BACKOFF_BASE,
    ) -> None:
        load_dotenv(ROOT / ".env", override=False)
        self.api_key = api_key or os.getenv("GROQ_API_KEY")
        self.model = model or os.getenv("GROQ_MODEL") or DEFAULT_GROQ_MODEL
        self.timeout = timeout
        self.max_retries = max(0, max_retries)
        self.backoff_base = max(0.0, backoff_base)

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        json_mode: bool = False,
        temperature: float = 0.0,
        max_tokens: Optional[int] = None,
    ) -> str:
        """Return the assistant message text (reasoning blocks removed)."""
        if not self.api_key:
            raise GroqError("GROQ_API_KEY belum diisi di backend_db_parser/.env.")
        payload: dict[str, Any] = {"model": self.model, "messages": messages, "temperature": temperature}
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        if max_tokens:
            payload["max_tokens"] = max_tokens
        if "gpt-oss" in self.model:
            payload["reasoning_effort"] = "low"

        response = self._post(payload)
        attempt = 0
        while response.status_code == 429 and attempt < self.max_retries:
            wait = _retry_after(response)
            if wait is not None:
                if wait > MAX_RETRY_WAIT_SECONDS:
                    break
                delay = wait
            else:
                delay = min(self.backoff_base * (2**attempt), MAX_RETRY_WAIT_SECONDS)
            time.sleep(delay)
            attempt += 1
            response = self._post(payload)

        if response.status_code == 429:
            raise GroqError("Groq error 429: batas rate limit tercapai, coba lagi sebentar lagi.")
        if response.status_code >= 400:
            raise GroqError(f"Groq error {response.status_code}: {_redact(response.text[:300])}")
        try:
            content = response.json()["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise GroqError(f"Jawaban Groq tidak terbaca: {exc}") from exc
        text = re.sub(r"<think>.*?</think>", "", content or "", flags=re.DOTALL).strip()
        if not text:
            raise GroqError("Jawaban Groq kosong.")
        return text

    def _post(self, payload: dict[str, Any]) -> requests.Response:
        try:
            return requests.post(
                GROQ_CHAT_URL,
                headers={"Authorization": f"Bearer {self.api_key}"},
                json=payload,
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise GroqError(f"Groq tidak dapat dihubungi ({type(exc).__name__}).") from exc


def _retry_after(response: Any) -> Optional[float]:
    """Seconds to wait from the Retry-After header or "try again in 5.34s" in the body."""
    header = (getattr(response, "headers", None) or {}).get("retry-after")
    try:
        if header is not None:
            return float(header)
    except ValueError:
        pass
    match = re.search(r"try again in ([\d.]+)s", getattr(response, "text", "") or "")
    return float(match.group(1)) if match else None


def _redact(text: str) -> str:
    """Hide the Groq organization id that error messages contain."""
    return re.sub(r"org_[A-Za-z0-9]+", "org_…", text)
