# -*- coding: utf-8 -*-
"""LLM provider for black-box diagnosis, reflection, judging, and memory.

The framework ships with a **real** LLM provider that is enabled by default.
It targets an OpenAI-compatible chat-completions endpoint and also exposes an
optional embeddings call used by semantic memory retrieval.

Configuration precedence (highest first):

1. Explicit ``LLMProviderConfig`` passed in code.
2. Process environment variables (``LABELING_PROD_*``).
3. A ``.env`` file at the project / current working directory.

Secrets (base URL, API key) have **no built-in defaults** - they must be
provided via environment or ``.env``. Only non-secret model names default to
sensible values. Copy ``.env.example`` to ``.env`` and fill in your gateway.

Set ``SLO_LLM_DISABLED=1`` (or ``SLO_DISABLE_LLM=1``) to force the heuristic
fallback path everywhere - this is what the test-suite uses so runs stay
hermetic and deterministic.
"""

from __future__ import annotations

import json
import os
import re
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, List, Optional


# Non-secret defaults only. Base URL and API key intentionally have NO default
# and must come from the environment or a .env file.
DEFAULT_MODEL = "qwen3.6-plus"
DEFAULT_EMBEDDING_MODEL = "bge-m3"

# Cap the size of a single gateway response we will buffer (untrusted source).
_MAX_RESPONSE_BYTES = 16 * 1024 * 1024


def _load_dotenv_once() -> None:
    """Populate os.environ from a .env file without overriding real env vars.

    Stdlib-only (no python-dotenv dependency). Searches the current working
    directory and its parents for the first ``.env`` and loads simple
    ``KEY=VALUE`` lines. Lines starting with ``#`` and blank lines are ignored;
    surrounding quotes on values are stripped. Existing environment variables
    always take precedence, so this never clobbers an explicit export.
    """
    global _DOTENV_LOADED
    if _DOTENV_LOADED:
        return
    _DOTENV_LOADED = True
    candidates: List[Path] = []
    explicit = os.environ.get("SLO_DOTENV_PATH", "").strip()
    if explicit:
        candidates.append(Path(explicit))
    cwd = Path.cwd()
    candidates.extend([cwd, *cwd.parents])
    for base in candidates:
        env_path = base if base.is_file() else base / ".env"
        if not env_path.is_file():
            continue
        try:
            text = env_path.read_text(encoding="utf-8")
        except OSError:
            continue
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value
        return


_DOTENV_LOADED = False


def _coerce_float(value: str, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _coerce_int(value: str, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _llm_globally_disabled() -> bool:
    """Allow tests/CI to force the heuristic path with one env switch."""
    for flag in ("SLO_LLM_DISABLED", "SLO_DISABLE_LLM"):
        value = os.environ.get(flag, "").strip().lower()
        if value in {"1", "true", "yes", "on"}:
            return True
    return False


@dataclass
class LLMProviderConfig:
    base_url: str = ""
    api_key: str = ""
    model_name: str = DEFAULT_MODEL
    embedding_model: str = DEFAULT_EMBEDDING_MODEL
    enable_thinking: bool = False
    temperature: float = 0.2
    timeout: int = 60

    @classmethod
    def from_env(cls) -> "LLMProviderConfig":
        _load_dotenv_once()

        def _get(*names: str, default: str = "") -> str:
            """First non-empty value among env var names (in priority order)."""
            for name in names:
                value = os.environ.get(name, "")
                if value:
                    return value
            return default

        # Primary prefix is ``SLO_LLM_*``; ``LABELING_PROD_*`` is kept as a
        # backwards-compatible alias.
        return cls(
            base_url=_get("SLO_LLM_BASE_URL", "LABELING_PROD_BASE_URL"),
            api_key=_get("SLO_LLM_API_KEY", "LABELING_PROD_API_KEY"),
            model_name=_get("SLO_LLM_MODEL", "LABELING_PROD_MODEL", default=DEFAULT_MODEL),
            embedding_model=_get("SLO_LLM_EMBEDDING_MODEL", "LABELING_PROD_EMBEDDING_MODEL", default=DEFAULT_EMBEDDING_MODEL),
            enable_thinking=_get("SLO_LLM_ENABLE_THINKING", "LABELING_PROD_ENABLE_THINKING", default="false").lower() == "true",
            temperature=_coerce_float(_get("SLO_LLM_TEMPERATURE", "LABELING_PROD_TEMPERATURE", default="0.2"), 0.2),
            timeout=_coerce_int(_get("SLO_LLM_TIMEOUT", "LABELING_PROD_TIMEOUT", default="60"), 60),
        )


class LLMProvider:
    """OpenAI-compatible provider, enabled by default with safe fallbacks.

    Every call is best-effort: callers are expected to degrade to heuristics
    when :meth:`available` is ``False`` or when a request raises. The provider
    never raises out of :meth:`try_complete` / :meth:`embed`; it returns
    ``None`` so the loop keeps running even when the gateway is unreachable.
    """

    def __init__(self, config: LLMProviderConfig | None = None):
        self._config = config or LLMProviderConfig.from_env()
        self._forced_off = _llm_globally_disabled()
        # Cache the live-check result so we do not probe repeatedly.
        self._available: Optional[bool] = None

    @property
    def config(self) -> LLMProviderConfig:
        return self._config

    @property
    def available(self) -> bool:
        if self._forced_off:
            return False
        if self._available is not None:
            return self._available
        self._available = bool(self._config.base_url and self._config.api_key)
        return self._available

    # ------------------------------------------------------------------
    # Chat completions
    # ------------------------------------------------------------------
    def complete(self, system_prompt: str, user_prompt: str, timeout: int | None = None) -> str:
        if not self.available:
            raise RuntimeError("LLM provider is not configured or disabled")
        url = self._config.base_url.rstrip("/") + "/v1/chat/completions"
        payload = {
            "model": self._config.model_name,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": self._config.temperature,
            "extra_body": {"enable_thinking": self._config.enable_thinking},
        }
        data = self._post_json(url, payload, timeout or self._config.timeout)
        if not isinstance(data, dict):
            return ""
        choices = data.get("choices", [])
        if not isinstance(choices, list) or not choices:
            return ""
        message = choices[0].get("message", {}) if isinstance(choices[0], dict) else {}
        return (message.get("content", "") if isinstance(message, dict) else "") or ""

    def try_complete(self, system_prompt: str, user_prompt: str, timeout: int | None = None) -> Optional[str]:
        """Best-effort completion: returns ``None`` instead of raising."""
        if not self.available:
            return None
        try:
            text = self.complete(system_prompt, user_prompt, timeout=timeout)
        except Exception:
            self._available = False  # stop hammering a dead endpoint this run
            return None
        return text or None

    def complete_json(
        self,
        system_prompt: str,
        user_prompt: str,
        timeout: int | None = None,
    ) -> Optional[Any]:
        """Best-effort JSON completion.

        Returns the parsed object, or ``None`` when the call fails or the
        response cannot be parsed as JSON.
        """
        text = self.try_complete(system_prompt, user_prompt, timeout=timeout)
        if text is None:
            return None
        return extract_json(text)

    # ------------------------------------------------------------------
    # Embeddings (used by semantic memory)
    # ------------------------------------------------------------------
    def embed(self, texts: List[str], timeout: int | None = None) -> Optional[List[List[float]]]:
        """Best-effort embeddings; returns ``None`` on any failure."""
        if not self.available or not texts:
            return None
        url = self._config.base_url.rstrip("/") + "/v1/embeddings"
        payload = {"model": self._config.embedding_model, "input": texts}
        try:
            data = self._post_json(url, payload, timeout or self._config.timeout)
            if not isinstance(data, dict):
                return None
            rows = data.get("data")
            if not isinstance(rows, list) or not rows:
                return None
            vectors: List[List[float]] = []
            for row in rows:
                vector = row.get("embedding") if isinstance(row, dict) else None
                if not isinstance(vector, list):
                    return None
                vectors.append([float(value) for value in vector])
            return vectors
        except Exception:
            self._available = False  # stop hammering a dead/incompatible endpoint this run
            return None

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------
    def _post_json(self, url: str, payload: dict, timeout: int) -> Any:
        request = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self._config.api_key}",
            },
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            # Cap the response size; treat gateway responses as untrusted.
            raw = response.read(_MAX_RESPONSE_BYTES + 1)
        if len(raw) > _MAX_RESPONSE_BYTES:
            raise ValueError("LLM response exceeded maximum allowed size")
        return json.loads(raw.decode("utf-8"))


def extract_json(text: str) -> Optional[Any]:
    """Pull the first JSON object/array out of a (possibly fenced) LLM reply."""
    if not text:
        return None
    cleaned = text.strip()
    # Strip ```json ... ``` / ``` ... ``` fences if present.
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", cleaned, re.DOTALL)
    if fence:
        cleaned = fence.group(1).strip()
    try:
        return json.loads(cleaned)
    except (json.JSONDecodeError, ValueError):
        pass
    # Fall back to locating the first balanced {...} or [...] span.
    for opener, closer in (("{", "}"), ("[", "]")):
        start = cleaned.find(opener)
        end = cleaned.rfind(closer)
        if start != -1 and end != -1 and end > start:
            snippet = cleaned[start : end + 1]
            try:
                return json.loads(snippet)
            except (json.JSONDecodeError, ValueError):
                continue
    return None


# Backwards-compatible aliases. Older code referenced ``OptionalQwenProvider``.
OptionalQwenProvider = LLMProvider
