# -*- coding: utf-8 -*-
"""LLM layer: the optional, best-effort gateway provider.

``LLMProvider`` is enabled by default but degrades gracefully: every call
returns ``None`` (rather than raising) when the gateway is unconfigured or
unreachable, so the optimization loop always has a heuristic path to fall back
to. Secrets come only from the environment / ``.env``.
"""

from selfloop.llm.provider import (
    LLMProvider,
    LLMProviderConfig,
    OptionalQwenProvider,
    extract_json,
)

__all__ = [
    "LLMProvider",
    "LLMProviderConfig",
    "OptionalQwenProvider",
    "extract_json",
]
