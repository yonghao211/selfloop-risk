# -*- coding: utf-8 -*-
"""Explicit extension points for embedded host integration."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Protocol, runtime_checkable

from self_loop_optimizer.embedded.config import EmbeddedConfig
from self_loop_optimizer.embedded.models import (
    ArtifactNode,
    ArtifactRegistry,
    Candidate,
    EmbeddedBadcase,
    RunnerResult,
)

if TYPE_CHECKING:
    from self_loop_optimizer.embedded.evaluator import EvaluationResult


@runtime_checkable
class ArtifactScanner(Protocol):
    """Scan a host project and return discoverable artifacts."""

    def scan(self) -> ArtifactRegistry:
        """Return the current artifact registry."""


@runtime_checkable
class HostRunner(Protocol):
    """Run the host project and collect its result."""

    def run(self) -> RunnerResult:
        """Execute the host project."""


HostRunnerFactory = Callable[[EmbeddedConfig, Path | None], HostRunner]


@runtime_checkable
class EmbeddedEvaluator(Protocol):
    """Score host outputs against normalized badcases."""

    def evaluate(self, outputs: list[dict[str, Any]], badcases: list[EmbeddedBadcase]) -> "EvaluationResult":
        """Return a normalized evaluation result."""


@runtime_checkable
class ArtifactWriter(Protocol):
    """Render a candidate edit into a host artifact."""

    def render(self, candidate: Candidate, original: str, node: ArtifactNode | None = None) -> str:
        """Return the updated artifact text."""


@dataclass
class EmbeddedAdapters:
    """Bundle of optional override points for external host projects."""

    scanner: ArtifactScanner | None = None
    runner_factory: HostRunnerFactory | None = None
    evaluator: EmbeddedEvaluator | None = None
    artifact_writer: ArtifactWriter | None = None
