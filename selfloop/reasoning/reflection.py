# -*- coding: utf-8 -*-
"""ACE-style reflection for embedded artifact optimization."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List

from selfloop.discovery.artifact_tree import ArtifactRuleTree
from selfloop.foundation.models import (
    ArtifactDelta,
    ArtifactErrorPattern,
    ArtifactKind,
    TextGradient,
)


@dataclass
class ReflectionResult:
    gradients: List[TextGradient] = field(default_factory=list)
    deltas: List[ArtifactDelta] = field(default_factory=list)


class EmbeddedReflector:
    """Critic -> Editor -> Verifier flow for arbitrary artifacts."""

    def __init__(self, llm_provider=None):
        self._llm = llm_provider

    def reflect(
        self,
        patterns: List[ArtifactErrorPattern],
        tree: ArtifactRuleTree,
        memory_prompt: str = "",
    ) -> ReflectionResult:
        gradients = self._critic(patterns, memory_prompt)
        deltas = self._editor(gradients, patterns, tree)
        verified = self._verifier(deltas)
        return ReflectionResult(gradients=gradients, deltas=verified)

    def _critic(self, patterns: List[ArtifactErrorPattern], memory_prompt: str) -> List[TextGradient]:
        gradients = []
        for pattern in patterns:
            insight = self._critic_with_llm(pattern, memory_prompt)
            gradients.append(
                TextGradient(
                    error_pattern=pattern.fingerprint,
                    taxonomy=pattern.taxonomy,
                    error_summary=insight.get("error_summary") or self._summarize_pattern(pattern),
                    prompt_blame=insight.get("prompt_blame") or self._blame(pattern),
                    semantic_direction=insight.get("semantic_direction") or self._direction(pattern),
                    supporting_cases=[case.case_id for case in pattern.cases if case.case_id],
                    risk="over-broad edit" if pattern.frequency == 1 else "medium",
                    confidence=insight.get("confidence") or ("medium" if not self._llm else "high"),
                )
            )
        return gradients

    def _critic_with_llm(self, pattern: ArtifactErrorPattern, memory_prompt: str) -> dict:
        if not (self._llm and getattr(self._llm, "available", False)):
            return {}
        case_text = "\n".join(f"- {case.message}" for case in pattern.cases if case.message)
        trace_text = ""
        if pattern.trace_summary:
            trace_text = f"\nTrace summary: {pattern.trace_summary}"
        response = self._llm.complete_json(
            system_prompt=(
                "You are the Critic in a self-optimization loop for an LLM agent "
                "system, including cash-loan risk-control workflows. Given a recurring failure mode, produce a concise root-cause "
                "analysis. Reply with JSON only: "
                '{"error_summary": str, "prompt_blame": str, '
                '"semantic_direction": str, "confidence": "low|medium|high"}. '
                "error_summary: what went wrong. prompt_blame: which instruction is "
                "missing/weak. semantic_direction: the single most important corrective "
                "direction (not the full text)."
            ),
            user_prompt=(
                f"Taxonomy: {pattern.taxonomy}\n"
                f"Fingerprint: {pattern.fingerprint}\n"
                f"Frequency: {pattern.frequency}\n"
                f"Failure cases:\n{case_text}{trace_text}\n\n"
                f"Reusable memory (may be empty):\n{memory_prompt}"
            ),
        )
        if isinstance(response, dict):
            return {key: str(value).strip() for key, value in response.items() if isinstance(value, (str, int, float))}
        return {}

    def _editor(
        self,
        gradients: List[TextGradient],
        patterns: List[ArtifactErrorPattern],
        tree: ArtifactRuleTree,
    ) -> List[ArtifactDelta]:
        deltas = []
        pattern_by_fp = {pattern.fingerprint: pattern for pattern in patterns}
        for gradient in gradients:
            pattern = pattern_by_fp.get(gradient.error_pattern)
            target_kinds = pattern.target_kinds if pattern else [ArtifactKind.PROMPT]
            for kind in target_kinds:
                node = tree.best_node_for_pattern(pattern, kind=kind) if pattern else tree.best_node_for_kind(kind, gradient.error_summary)
                if not node:
                    continue
                node_excerpt = (node.content or "")[:800]
                deltas.append(
                    ArtifactDelta(
                        error_pattern=gradient.error_pattern,
                        taxonomy=gradient.taxonomy,
                        target_artifact_id=node.artifact_id,
                        target_node_id=node.id,
                        target_kind=kind,
                        suggestion_type="append_node_patch",
                        delta_content=self._delta_content(kind, gradient, node_excerpt),
                        source_gradient=gradient.to_dict(),
                        confidence=gradient.confidence,
                        expected_impact=gradient.semantic_direction,
                    )
                )
        return deltas

    def _verifier(self, deltas: List[ArtifactDelta]) -> List[ArtifactDelta]:
        verified = []
        for delta in deltas:
            reasons = []
            if not delta.target_node_id:
                reasons.append("missing target_node_id")
            if len(delta.delta_content) > 1200:
                reasons.append("delta too broad")
            lowered = delta.delta_content.lower()
            if any(marker in lowered for marker in ("whole prompt", "entire file", "rewrite all", "完整prompt", "全部重写")):
                reasons.append("whole artifact rewrite")
            if reasons:
                delta.verification_notes = "; ".join(reasons)
                continue
            delta.verification_notes = "accepted"
            verified.append(delta)
        return verified

    def _summarize_pattern(self, pattern: ArtifactErrorPattern) -> str:
        examples = [case.message for case in pattern.cases if case.message]
        return examples[0][:240] if examples else pattern.fingerprint

    def _blame(self, pattern: ArtifactErrorPattern) -> str:
        kinds = ", ".join(kind.value for kind in pattern.target_kinds)
        return f"Likely missing or weak instruction in {kinds or 'artifact'} for {pattern.taxonomy}."

    def _direction(self, pattern: ArtifactErrorPattern) -> str:
        if pattern.taxonomy == "review_gap":
            return "add explicit compliance reviewer gate and rejection criteria"
        if pattern.taxonomy == "evidence_gap":
            return "require risk evidence collection before final decision"
        if pattern.taxonomy == "tool_policy_gap":
            return "call required risk-evidence tools before generation"
        if pattern.taxonomy == "workflow_gap":
            return "make risk-analysis, fraud-check, and compliance handoffs explicit"
        return "add narrow guardrail for observed failure mode"

    def _delta_content(self, kind: ArtifactKind, gradient: TextGradient, node_excerpt: str = "") -> str:
        """Produce the concrete corrective instruction for one artifact node.

        LLM-generated and targeted when a provider is available; otherwise a
        deterministic per-kind template (kept correct for offline/test runs).
        """
        llm_body = self._delta_content_with_llm(kind, gradient, node_excerpt)
        action = llm_body or self._delta_content_template(kind)
        base = f"- Failure mode: {gradient.taxonomy}; {gradient.error_summary}"
        return f"{base}\n- Required change: {action}"

    def _delta_content_with_llm(self, kind: ArtifactKind, gradient: TextGradient, node_excerpt: str) -> str:
        if not (self._llm and getattr(self._llm, "available", False)):
            return ""
        response = self._llm.try_complete(
            system_prompt=(
                "You are the Editor in a self-optimization loop. Write ONE concrete, "
                "narrow corrective instruction to add to the target artifact so the "
                "failure mode stops happening. Constraints: 1) one or two sentences, "
                "2) imperative voice, 3) specific to the failure, 4) never propose "
                "rewriting the whole artifact, 5) keep existing behavior intact, "
                "6) reply with the instruction text only (no markdown, no preamble)."
            ),
            user_prompt=(
                f"Artifact kind: {kind.value}\n"
                f"Failure taxonomy: {gradient.taxonomy}\n"
                f"Root cause: {gradient.error_summary}\n"
                f"Suspected weak instruction: {gradient.prompt_blame}\n"
                f"Corrective direction: {gradient.semantic_direction}\n"
                f"Current target content (excerpt, may be empty):\n{node_excerpt}"
            ),
        )
        if not response:
            return ""
        # Collapse to a tight single block; guard against runaway output.
        cleaned = " ".join(response.strip().split())
        return cleaned[:600]

    def _delta_content_template(self, kind: ArtifactKind) -> str:
        if kind == ArtifactKind.PROMPT:
            return "Before final output, verify the cash-loan risk requirement and state which evidence supports the decision."
        if kind == ArtifactKind.SKILL:
            return "Require credit, multi-loan, blacklist, device-risk, and debt-burden evidence before producing risk conclusions."
        if kind == ArtifactKind.TOOL_POLICY:
            return "Call risk-evidence tools before generation; retry once if credit, fraud, or multi-loan evidence is missing."
        if kind == ArtifactKind.WORKFLOW:
            return "Add a compliance reviewer gate after risk and fraud checks; block approval when evidence or reject reasons are missing."
        if kind == ArtifactKind.EVAL_TEMPLATE:
            return "Score missing risk evidence, skipped compliance review, wrong tool order, unsupported approvals, and missing reject reasons."
        if kind == ArtifactKind.RULE_CONFIG:
            return "Add a narrow risk-control guardrail for this failure pattern and keep regression behavior unchanged."
        return "Record this failure mode as reusable optimization memory."
