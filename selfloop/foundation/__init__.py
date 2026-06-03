# -*- coding: utf-8 -*-
"""Foundation layer: shared data models, configuration, and extension points.

- ``models``: dataclasses shared across the loop (Artifact, Candidate,
  TextGradient, OptimizationReport, ...).
- ``config``: ``EmbeddedConfig`` loaded from ``slo.yaml`` / JSON.
- ``adapters``: optional override Protocols for host integration.
"""

from selfloop.foundation.config import (
    EmbeddedConfig,
    VALID_SAFETY_MODES,
)
from selfloop.foundation.adapters import (
    ArtifactScanner,
    ArtifactWriter,
    EmbeddedAdapters,
    EmbeddedEvaluator,
    HostRunner,
    HostRunnerFactory,
)
from selfloop.foundation.models import (
    Artifact,
    ArtifactDelta,
    ArtifactErrorPattern,
    ArtifactKind,
    ArtifactNode,
    ArtifactRegistry,
    Candidate,
    EmbeddedBadcase,
    ErrorSignal,
    OptimizationReport,
    RunnerResult,
    TextGradient,
    TraceEvent,
)

__all__ = [
    "EmbeddedConfig",
    "VALID_SAFETY_MODES",
    "ArtifactScanner",
    "ArtifactWriter",
    "EmbeddedAdapters",
    "EmbeddedEvaluator",
    "HostRunner",
    "HostRunnerFactory",
    "Artifact",
    "ArtifactDelta",
    "ArtifactErrorPattern",
    "ArtifactKind",
    "ArtifactNode",
    "ArtifactRegistry",
    "Candidate",
    "EmbeddedBadcase",
    "ErrorSignal",
    "OptimizationReport",
    "RunnerResult",
    "TextGradient",
    "TraceEvent",
]
