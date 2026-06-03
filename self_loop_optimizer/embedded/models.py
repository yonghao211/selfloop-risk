# -*- coding: utf-8 -*-
"""Shared models for embeddable optimization."""

from __future__ import annotations

import dataclasses
import enum
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List


class ArtifactKind(str, enum.Enum):
    """Kinds of host-project assets the framework may optimize."""

    PROMPT = "prompt"
    SKILL = "skill"
    TOOL_POLICY = "tool_policy"
    WORKFLOW = "workflow"
    RULE_CONFIG = "rule_config"
    EVAL_TEMPLATE = "eval_template"
    MEMORY = "memory"
    UNKNOWN = "unknown"


@dataclass
class Artifact:
    """A file-backed host asset that can be versioned and modified."""

    artifact_id: str
    kind: ArtifactKind
    path: Path
    relative_path: str
    writable: bool = True
    metadata: Dict[str, Any] = field(default_factory=dict)

    def read_text(self) -> str:
        # Tolerate non-UTF-8 bytes so one odd file cannot crash discovery,
        # tree-building, or sandbox rendering.
        return self.path.read_text(encoding="utf-8", errors="replace")

    def write_text(self, text: str) -> None:
        self.path.write_text(text, encoding="utf-8")

    def to_dict(self) -> dict:
        data = dataclasses.asdict(self)
        data["kind"] = self.kind.value
        data["path"] = str(self.path)
        return data


@dataclass
class ArtifactRegistry:
    """Discovered artifacts for a host project."""

    root: Path
    artifacts: List[Artifact] = field(default_factory=list)

    def by_kind(self, kind: ArtifactKind) -> List[Artifact]:
        return [artifact for artifact in self.artifacts if artifact.kind == kind]

    def to_dict(self) -> dict:
        return {
            "root": str(self.root),
            "artifact_count": len(self.artifacts),
            "artifacts": [artifact.to_dict() for artifact in self.artifacts],
        }


@dataclass
class ArtifactNode:
    """Addressable node inside a host artifact."""

    id: str
    artifact_id: str
    kind: ArtifactKind
    section: str
    content: str
    source_path: str
    status: str = "active"
    hit_count: int = 0
    miss_count: int = 0
    start_line: int = 1
    end_line: int = 1

    def to_dict(self) -> dict:
        data = dataclasses.asdict(self)
        data["kind"] = self.kind.value
        return data


@dataclass
class ErrorSignal:
    """A normalized user, evaluator, or LLM judge error signal."""

    case_id: str = ""
    message: str = ""
    source: str = "unknown"
    metadata: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict) -> "ErrorSignal":
        return cls(
            case_id=str(data.get("case_id", data.get("id", ""))),
            message=str(data.get("message", data.get("error", data.get("note", "")))),
            source=str(data.get("source", "unknown")),
            metadata={k: v for k, v in data.items() if k not in {"case_id", "id", "message", "error", "note", "source"}},
        )


@dataclass
class TraceEvent:
    """A normalized agent/tool trace event from a host project."""

    case_id: str = ""
    step_id: str = ""
    agent: str = ""
    event_type: str = "unknown"
    tool: str = ""
    status: str = "unknown"
    message: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict) -> "TraceEvent":
        return cls(
            case_id=str(data.get("case_id", data.get("id", ""))),
            step_id=str(data.get("step_id", data.get("step", ""))),
            agent=str(data.get("agent", data.get("agent_name", ""))),
            event_type=str(data.get("event_type", data.get("type", data.get("kind", "unknown")))),
            tool=str(data.get("tool", data.get("tool_name", ""))),
            status=str(data.get("status", data.get("result", "unknown"))),
            message=str(data.get("message", data.get("error", data.get("note", "")))),
            metadata={
                k: v
                for k, v in data.items()
                if k
                not in {
                    "case_id",
                    "id",
                    "step_id",
                    "step",
                    "agent",
                    "agent_name",
                    "event_type",
                    "type",
                    "kind",
                    "tool",
                    "tool_name",
                    "status",
                    "result",
                    "message",
                    "error",
                    "note",
                }
            },
        )


@dataclass
class EmbeddedBadcase:
    """Black-box failure case used by the embedded optimizer."""

    case_id: str = ""
    message: str = ""
    source: str = "unknown"
    output_summary: str = ""
    error_fingerprint: str = ""
    trace_events: List[TraceEvent] = field(default_factory=list)


@dataclass
class ArtifactErrorPattern:
    """Taxonomy-first failure mode for arbitrary host artifacts."""

    taxonomy: str
    fingerprint: str
    root_signal: str
    cases: List[EmbeddedBadcase] = field(default_factory=list)
    frequency: int = 0
    target_kinds: List[ArtifactKind] = field(default_factory=list)
    trace_summary: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        data = dataclasses.asdict(self)
        data["target_kinds"] = [kind.value for kind in self.target_kinds]
        return data


@dataclass
class TextGradient:
    """Textual gradient: directional feedback produced by the Critic stage.

    Carries "what went wrong and which way to change", decoupled from the
    concrete edit. Consumed by the Editor stage to produce an ``ArtifactDelta``.
    """

    error_pattern: str = ""
    taxonomy: str = ""
    error_summary: str = ""
    prompt_blame: str = ""
    semantic_direction: str = ""
    supporting_cases: List[str] = field(default_factory=list)
    risk: str = ""
    confidence: str = "medium"

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "TextGradient":
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


@dataclass
class ArtifactDelta:
    """Verified edit suggestion against an addressable artifact node."""

    error_pattern: str
    taxonomy: str
    target_artifact_id: str
    target_node_id: str
    target_kind: ArtifactKind
    suggestion_type: str
    delta_content: str
    source_gradient: Dict[str, Any] = field(default_factory=dict)
    confidence: str = "medium"
    expected_impact: str = ""
    verification_notes: str = ""

    def to_dict(self) -> dict:
        data = dataclasses.asdict(self)
        data["target_kind"] = self.target_kind.value
        return data


@dataclass
class RunnerResult:
    """Result from running a host project as a black box."""

    returncode: int
    stdout: str = ""
    stderr: str = ""
    output_path: Path | None = None
    outputs: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class Candidate:
    """A proposed text edit for one artifact."""

    artifact: Artifact
    reason: str
    patch_text: str
    target_node_id: str = ""
    target_start_line: int = 1
    target_end_line: int = 1
    source_delta: str = ""

    def render(self, original: str) -> str:
        """Naive end-of-file append. Kept only as a trivial fallback.

        The real edit path goes through ``PatchApplier`` /
        ``SafetyController.render_candidate`` (node-aware). Prefer those.
        """
        if self.patch_text in original:
            return original
        suffix = "" if original.endswith("\n") else "\n"
        return f"{original}{suffix}\n{self.patch_text}\n"


@dataclass
class OptimizationReport:
    """High-level report for an automatic optimization run."""

    status: str
    scanned_artifact_count: int = 0
    candidate_count: int = 0
    candidate_previews: List[Dict[str, Any]] = field(default_factory=list)
    modified_artifact_count: int = 0
    rollback_id: str = ""
    validation_returncode: int | None = None
    reasons: List[str] = field(default_factory=list)
    taxonomy_summary: Dict[str, int] = field(default_factory=dict)
    gradients_generated: int = 0
    deltas_verified: int = 0
    memory_hits: int = 0
    touched_artifacts: List[str] = field(default_factory=list)
    touched_nodes: List[str] = field(default_factory=list)
    evaluation_score: float = 0.0
    evaluation_passed: bool = False
    evaluation_failures: int = 0
    publish_passed: bool = False
    publish_block_reason: str = ""
    adapter_summary: Dict[str, Any] = field(default_factory=dict)
    trace_summary: Dict[str, Any] = field(default_factory=dict)
    report_details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)
