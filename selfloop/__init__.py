# -*- coding: utf-8 -*-
"""selfloop - an embeddable self-optimization framework for LLM agent systems.

Discover a host project's editable assets, run the host as a black box,
attribute failures to a taxonomy, propose node-level edits with a real LLM,
validate them in a sandbox, apply, and roll back - all driven by the ``slo`` CLI.

Typical entry point:

    from selfloop import EmbeddedConfig, OptimizerAgent

    config = EmbeddedConfig.load("slo.yaml")
    report = OptimizerAgent(config).auto()

The package is organized into responsibility layers:

- ``selfloop.foundation`` - data models, configuration, extension points
- ``selfloop.llm``        - the best-effort LLM provider
- ``selfloop.discovery``  - asset scanning, node addressing, data ingestion
- ``selfloop.reasoning``  - attribution, reflection, evaluation, memory
- ``selfloop.execution``  - host runner, patch applier, sandbox/rollback
- ``selfloop.pipeline``   - the optimizer agent, run history, plugin loading
- ``selfloop.cli``        - the ``slo`` command-line entry point
"""

from selfloop.foundation import (
    Artifact,
    ArtifactDelta,
    ArtifactErrorPattern,
    ArtifactKind,
    ArtifactNode,
    ArtifactRegistry,
    ArtifactScanner,
    ArtifactWriter,
    Candidate,
    EmbeddedAdapters,
    EmbeddedBadcase,
    EmbeddedConfig,
    EmbeddedEvaluator,
    ErrorSignal,
    HostRunner,
    HostRunnerFactory,
    OptimizationReport,
    RunnerResult,
    TextGradient,
    TraceEvent,
    VALID_SAFETY_MODES,
)
from selfloop.llm import (
    LLMProvider,
    LLMProviderConfig,
    OptionalQwenProvider,
)
from selfloop.discovery import (
    AdaptiveDataAdapter,
    ArtifactRuleTree,
    ProjectScanner,
)
from selfloop.reasoning import (
    EmbeddedErrorAnalyzer,
    EmbeddedReflector,
    EvaluationResult,
    HeuristicEvaluator,
    LLMJudgeEvaluator,
    MarkdownGrepMemoryBackend,
    MemorySearchHit,
    ReflectionResult,
)
from selfloop.execution import (
    BlackBoxRunner,
    PatchApplier,
    SafetyController,
)
from selfloop.pipeline import (
    OptimizerAgent,
    RunHistoryStore,
    load_embedded_adapters,
)

__version__ = "0.1.0"

__all__ = [
    "Artifact",
    "ArtifactDelta",
    "ArtifactErrorPattern",
    "ArtifactKind",
    "ArtifactNode",
    "ArtifactRegistry",
    "ArtifactRuleTree",
    "ArtifactScanner",
    "ArtifactWriter",
    "AdaptiveDataAdapter",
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
    "OptionalQwenProvider",
    "PatchApplier",
    "ProjectScanner",
    "ReflectionResult",
    "RunHistoryStore",
    "RunnerResult",
    "SafetyController",
    "TextGradient",
    "TraceEvent",
    "VALID_SAFETY_MODES",
    "load_embedded_adapters",
    "__version__",
]
