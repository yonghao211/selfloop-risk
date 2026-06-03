# -*- coding: utf-8 -*-
"""Low-touch embeddable self-optimization framework.

This package is intentionally broader than prompt optimization. It exposes a
small integration contract for host projects: discover editable assets, run the
host as a black box, propose changes, validate in a sandbox, apply, and roll
back when needed.
"""

from self_loop_optimizer.embedded.config import EmbeddedConfig
from self_loop_optimizer.embedded.adapters import (
    ArtifactScanner,
    ArtifactWriter,
    EmbeddedAdapters,
    EmbeddedEvaluator,
    HostRunner,
    HostRunnerFactory,
)
from self_loop_optimizer.embedded.models import (
    Artifact,
    ArtifactDelta,
    ArtifactKind,
    ArtifactNode,
    ArtifactErrorPattern,
    ArtifactRegistry,
    Candidate,
    EmbeddedBadcase,
    ErrorSignal,
    OptimizationReport,
    RunnerResult,
    TextGradient,
    TraceEvent,
)
from self_loop_optimizer.embedded.artifact_tree import ArtifactRuleTree
from self_loop_optimizer.embedded.analysis import EmbeddedErrorAnalyzer
from self_loop_optimizer.embedded.applier import PatchApplier
from self_loop_optimizer.embedded.evaluator import (
    HeuristicEvaluator,
    LLMJudgeEvaluator,
    EvaluationResult,
)
from self_loop_optimizer.embedded.provider import (
    LLMProvider,
    LLMProviderConfig,
    OptionalQwenProvider,
)
from self_loop_optimizer.embedded.reflection import EmbeddedReflector, ReflectionResult
from self_loop_optimizer.embedded.scanner import ProjectScanner
from self_loop_optimizer.embedded.runner import BlackBoxRunner
from self_loop_optimizer.embedded.memory import MarkdownGrepMemoryBackend, MemorySearchHit
from self_loop_optimizer.embedded.plugin_loader import load_embedded_adapters
from self_loop_optimizer.embedded.run_history import RunHistoryStore
from self_loop_optimizer.embedded.safety import SafetyController
from self_loop_optimizer.embedded.optimizer import OptimizerAgent

__all__ = [
    "Artifact",
    "ArtifactDelta",
    "ArtifactKind",
    "ArtifactNode",
    "ArtifactErrorPattern",
    "ArtifactRegistry",
    "ArtifactRuleTree",
    "ArtifactScanner",
    "ArtifactWriter",
    "BlackBoxRunner",
    "Candidate",
    "EmbeddedConfig",
    "EmbeddedAdapters",
    "EmbeddedBadcase",
    "EmbeddedErrorAnalyzer",
    "EmbeddedEvaluator",
    "EmbeddedReflector",
    "ErrorSignal",
    "HostRunner",
    "HostRunnerFactory",
    "MarkdownGrepMemoryBackend",
    "MemorySearchHit",
    "OptimizationReport",
    "OptimizerAgent",
    "PatchApplier",
    "ProjectScanner",
    "load_embedded_adapters",
    "HeuristicEvaluator",
    "LLMJudgeEvaluator",
    "LLMProvider",
    "LLMProviderConfig",
    "OptionalQwenProvider",
    "EvaluationResult",
    "ReflectionResult",
    "RunnerResult",
    "RunHistoryStore",
    "SafetyController",
    "TextGradient",
    "TraceEvent",
]
