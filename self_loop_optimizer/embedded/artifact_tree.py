# -*- coding: utf-8 -*-
"""Addressable trees for arbitrary host artifacts."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Sequence

from self_loop_optimizer.embedded.models import (
    Artifact,
    ArtifactKind,
    ArtifactErrorPattern,
    ArtifactNode,
    ArtifactRegistry,
)


@dataclass
class ArtifactRuleTree:
    """A lightweight addressable view over discovered host artifacts."""

    nodes: List[ArtifactNode] = field(default_factory=list)
    artifacts: Dict[str, Artifact] = field(default_factory=dict)

    @classmethod
    def from_registry(cls, registry: ArtifactRegistry) -> "ArtifactRuleTree":
        tree = cls(artifacts={artifact.artifact_id: artifact for artifact in registry.artifacts})
        for artifact in registry.artifacts:
            tree.nodes.extend(_parse_artifact_nodes(artifact))
        return tree

    def get_node(self, node_id: str) -> ArtifactNode | None:
        for node in self.nodes:
            if node.id == node_id:
                return node
        return None

    def nodes_for_kind(self, kind: ArtifactKind) -> List[ArtifactNode]:
        return [node for node in self.nodes if node.kind == kind]

    def first_node_for_kind(self, kind: ArtifactKind) -> ArtifactNode | None:
        nodes = self.nodes_for_kind(kind)
        return nodes[0] if nodes else None

    def best_node_for_kind(self, kind: ArtifactKind, query_text: str = "") -> ArtifactNode | None:
        nodes = self.nodes_for_kind(kind)
        if not nodes:
            return None
        return self._best_node(nodes, query_text)

    def best_node_for_pattern(
        self,
        pattern: ArtifactErrorPattern,
        kind: ArtifactKind | None = None,
    ) -> ArtifactNode | None:
        nodes = self.nodes
        if kind is not None:
            nodes = [node for node in nodes if node.kind == kind]
        elif pattern.target_kinds:
            nodes = [node for node in nodes if node.kind in set(pattern.target_kinds)]
        if not nodes:
            return None
        query_text = "\n".join(
            [
                pattern.taxonomy,
                pattern.root_signal,
                pattern.fingerprint,
                *[case.message for case in pattern.cases if case.message],
            ]
        )
        return self._best_node(nodes, query_text)

    def _best_node(self, nodes: Sequence[ArtifactNode], query_text: str) -> ArtifactNode:
        query_tokens = _tokenize(query_text)
        ranked = sorted(
            nodes,
            key=lambda node: (
                self._score_node(node, query_tokens),
                -node.start_line,
                -node.end_line,
            ),
            reverse=True,
        )
        return ranked[0]

    def _score_node(self, node: ArtifactNode, query_tokens: Sequence[str]) -> int:
        if not query_tokens:
            return len(node.content.strip())
        node_tokens = _tokenize(" ".join([node.section, node.content, node.source_path]))
        score = 0
        for token in query_tokens:
            if token in node.section.lower():
                score += 4
            if token in node.source_path.lower():
                score += 3
            if token in node_tokens:
                score += 2
            if token in node.content.lower():
                score += 1
        if node.kind in {ArtifactKind.WORKFLOW, ArtifactKind.EVAL_TEMPLATE} and any(
            token in query_tokens for token in ("reviewer", "gate", "review", "judge", "checklist")
        ):
            score += 3
        if node.kind == ArtifactKind.SKILL and any(token in query_tokens for token in ("skill", "evidence", "citation", "read_file")):
            score += 3
        if node.kind == ArtifactKind.TOOL_POLICY and any(token in query_tokens for token in ("tool", "retry", "search", "read_file")):
            score += 3
        if node.kind == ArtifactKind.PROMPT and any(token in query_tokens for token in ("prompt", "instruction", "planner", "system")):
            score += 2
        return score


def _parse_artifact_nodes(artifact: Artifact) -> List[ArtifactNode]:
    try:
        text = artifact.read_text()
    except OSError:
        return []
    if artifact.kind in {ArtifactKind.TOOL_POLICY, ArtifactKind.WORKFLOW, ArtifactKind.RULE_CONFIG}:
        nodes = _parse_yamlish_nodes(artifact, text)
    elif artifact.kind in {ArtifactKind.PROMPT, ArtifactKind.SKILL, ArtifactKind.EVAL_TEMPLATE, ArtifactKind.MEMORY}:
        nodes = _parse_markdown_nodes(artifact, text)
    else:
        nodes = []
    if not nodes and text.strip():
        nodes.append(_line_node(artifact, section="body", content=text.strip(), start_line=1))
    return nodes


def _parse_markdown_nodes(artifact: Artifact, text: str) -> List[ArtifactNode]:
    lines = text.splitlines()
    nodes: List[ArtifactNode] = []
    current_heading = ""
    current_start = 1
    current_lines: List[str] = []
    in_frontmatter = bool(lines and lines[0].strip() == "---")
    in_slo_patch = False
    for index, line in enumerate(lines, start=1):
        if "SLO AUTO-OPTIMIZATION PATCH" in line and not line.strip().startswith("# END"):
            in_slo_patch = True
            continue
        if "END SLO AUTO-OPTIMIZATION PATCH" in line:
            in_slo_patch = False
            continue
        if in_slo_patch:
            continue
        if in_frontmatter:
            if index > 1 and line.strip() == "---":
                in_frontmatter = False
            continue
        heading = re.match(r"^\s{0,3}#{1,6}\s+(.+?)\s*$", line)
        if heading:
            if current_lines:
                end_line = current_start if current_heading.startswith("heading-") else index - 1
                nodes.append(
                    _line_node(
                        artifact,
                        section=current_heading or "preamble",
                        content="\n".join(current_lines).strip(),
                        start_line=current_start,
                        end_line=end_line,
                    )
                )
            current_heading = f"heading-{_slugify(heading.group(1))}"
            current_start = index
            current_lines = [line]
        elif current_lines:
            current_lines.append(line)
        elif line.strip():
            nodes.append(_line_node(artifact, section=f"line-{index}", content=line.strip(), start_line=index))
    if current_lines:
        end_line = current_start if current_heading.startswith("heading-") else (len(lines) or current_start)
        nodes.append(
            _line_node(
                artifact,
                section=current_heading or "preamble",
                content="\n".join(current_lines).strip(),
                start_line=current_start,
                end_line=end_line,
            )
        )
    return nodes


def _parse_yamlish_nodes(artifact: Artifact, text: str) -> List[ArtifactNode]:
    nodes = []
    lines = text.splitlines()
    in_slo_patch = False
    for index, line in enumerate(lines, start=1):
        if "SLO AUTO-OPTIMIZATION PATCH" in line and "END SLO" not in line:
            in_slo_patch = True
            continue
        if "END SLO AUTO-OPTIMIZATION PATCH" in line:
            in_slo_patch = False
            continue
        if in_slo_patch:
            continue
        match = re.match(r"^([A-Za-z0-9_\-\u4e00-\u9fff]+)\s*:", line)
        if match:
            section = f"key-{_slugify(match.group(1))}"
            nodes.append(_line_node(artifact, section=section, content=line.strip(), start_line=index))
    return nodes


def _line_node(
    artifact: Artifact,
    section: str,
    content: str,
    start_line: int,
    end_line: int | None = None,
) -> ArtifactNode:
    return ArtifactNode(
        id=f"{artifact.kind.value}:{artifact.relative_path}:{section}",
        artifact_id=artifact.artifact_id,
        kind=artifact.kind,
        section=section,
        content=content,
        source_path=artifact.relative_path,
        start_line=start_line,
        end_line=end_line or start_line,
    )


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff]+", "-", value.strip()).strip("-").lower()
    return slug or "node"


def _tokenize(value: str) -> List[str]:
    tokens = re.findall(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]{2,}", value.lower())
    return [token for token in tokens if token.strip()]
