# -*- coding: utf-8 -*-
"""Reasoning layer: error attribution, reflection, evaluation, and memory.

- ``analysis``: ``EmbeddedErrorAnalyzer`` (taxonomy-first, LLM + regex fallback).
- ``reflection``: ``EmbeddedReflector`` (Critic -> Editor -> Verifier).
- ``evaluator``: ``HeuristicEvaluator`` and ``LLMJudgeEvaluator``.
- ``memory``: ``MarkdownGrepMemoryBackend`` (embedding semantic recall + grep).
"""

from selfloop.reasoning.analysis import EmbeddedErrorAnalyzer
from selfloop.reasoning.reflection import (
    EmbeddedReflector,
    ReflectionResult,
)
from selfloop.reasoning.evaluator import (
    EvaluationResult,
    HeuristicEvaluator,
    LLMJudgeEvaluator,
)
from selfloop.reasoning.memory import (
    MarkdownGrepMemoryBackend,
    MemorySearchHit,
)

__all__ = [
    "EmbeddedErrorAnalyzer",
    "EmbeddedReflector",
    "ReflectionResult",
    "EvaluationResult",
    "HeuristicEvaluator",
    "LLMJudgeEvaluator",
    "MarkdownGrepMemoryBackend",
    "MemorySearchHit",
]
