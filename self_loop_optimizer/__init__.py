# -*- coding: utf-8 -*-
"""Self Loop Optimizer - an embeddable self-optimization framework.

The public API is the embedded framework: discover a host project's editable
assets, run the host as a black box, attribute failures, propose node-level
edits with a real LLM, validate them in a sandbox, apply, and roll back.

Typical entry point:

    from self_loop_optimizer import EmbeddedConfig, OptimizerAgent

    config = EmbeddedConfig.load("slo.yaml")
    report = OptimizerAgent(config).auto()

The CLI (`slo`) is defined in ``self_loop_optimizer.embedded.cli``.
"""

from self_loop_optimizer.embedded import (
    Artifact,
    ArtifactDelta,
    ArtifactKind,
    ArtifactNode,
    ArtifactErrorPattern,
    ArtifactRegistry,
    ArtifactRuleTree,
    ArtifactScanner,
    ArtifactWriter,
    BlackBoxRunner,
    Candidate,
    EmbeddedAdapters,
    EmbeddedBadcase,
    EmbeddedConfig,
    EmbeddedErrorAnalyzer,
    EmbeddedEvaluator,
    EmbeddedReflector,
    ErrorSignal,
    EvaluationResult,
    HeuristicEvaluator,
    HostRunner,
    HostRunnerFactory,
    LLMJudgeEvaluator,
    LLMProvider,
    LLMProviderConfig,
    MarkdownGrepMemoryBackend,
    MemorySearchHit,
    OptimizationReport,
    OptimizerAgent,
    PatchApplier,
    ProjectScanner,
    ReflectionResult,
    RunHistoryStore,
    RunnerResult,
    SafetyController,
    TextGradient,
    TraceEvent,
    load_embedded_adapters,
)

__version__ = "0.1.0"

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
    "EmbeddedAdapters",
    "EmbeddedBadcase",
    "EmbeddedConfig",
    "EmbeddedErrorAnalyzer",
    "EmbeddedEvaluator",
    "EmbeddedReflector",
    "ErrorSignal",
    "EvaluationResult",
    "HeuristicEvaluator",
    "HostRunner",
    "HostRunnerFactory",
    "LLMJudgeEvaluator",
    "LLMProvider",
    "LLMProviderConfig",
    "MarkdownGrepMemoryBackend",
    "MemorySearchHit",
    "OptimizationReport",
    "OptimizerAgent",
    "PatchApplier",
    "ProjectScanner",
    "ReflectionResult",
    "RunHistoryStore",
    "RunnerResult",
    "SafetyController",
    "TextGradient",
    "TraceEvent",
    "load_embedded_adapters",
    "__version__",
]
