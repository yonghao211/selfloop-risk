# -*- coding: utf-8 -*-
"""Taxonomy-first analysis for black-box embedded failures."""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Dict, Iterable, List

from selfloop.foundation.models import (
    ArtifactErrorPattern,
    ArtifactKind,
    EmbeddedBadcase,
    ErrorSignal,
    TraceEvent,
)


_VALID_TAXONOMIES = {
    "review_gap",
    "evidence_gap",
    "tool_policy_gap",
    "workflow_gap",
    "skill_gap",
    "prompt_gap",
    "general_failure",
}


class EmbeddedErrorAnalyzer:
    """Group arbitrary error signals into artifact-aware failure modes.

    Classification and artifact-targeting are LLM-driven when a provider is
    available, and fall back to deterministic regex heuristics otherwise. The
    regex path is also what the test-suite exercises (LLM disabled), so both
    paths must stay correct.
    """

    def __init__(self, llm_provider=None):
        self._llm = llm_provider
        # Per-run cache so identical messages are not re-classified.
        self._classify_cache: Dict[str, str] = {}
        self._kinds_cache: Dict[str, List[ArtifactKind]] = {}

    @staticmethod
    def signal_from_dict(data: dict) -> EmbeddedBadcase:
        signal = ErrorSignal.from_dict(data)
        return EmbeddedBadcase(
            case_id=signal.case_id,
            message=signal.message,
            source=signal.source,
        )

    def from_signals(
        self,
        signals: Iterable[ErrorSignal],
        traces: Iterable[TraceEvent] | None = None,
    ) -> List[EmbeddedBadcase]:
        traces_by_case = self._traces_by_case(traces or [])
        return [
            EmbeddedBadcase(
                case_id=signal.case_id,
                message=signal.message,
                source=signal.source,
                trace_events=traces_by_case.get(signal.case_id, []),
            )
            for signal in signals
        ]

    def analyze(self, cases: List[EmbeddedBadcase]) -> List[ArtifactErrorPattern]:
        buckets: Dict[str, List[EmbeddedBadcase]] = defaultdict(list)
        for case in cases:
            trace_text = self.trace_text(case.trace_events)
            combined = "\n".join([case.message, trace_text]).strip()
            taxonomy = self.classify(combined)
            root_signal = self.extract_root_signal(combined)
            fingerprint = f"{taxonomy}::{root_signal}"
            case.error_fingerprint = fingerprint
            buckets[fingerprint].append(case)

        patterns = []
        for fingerprint, grouped in buckets.items():
            taxonomy, root_signal = fingerprint.split("::", 1)
            grouped_text = "\n".join(
                "\n".join([case.message, self.trace_text(case.trace_events)])
                for case in grouped
            )
            target_kinds = self.target_kinds_for(grouped_text)
            patterns.append(
                ArtifactErrorPattern(
                    taxonomy=taxonomy,
                    fingerprint=fingerprint,
                    root_signal=root_signal,
                    cases=grouped,
                    frequency=len(grouped),
                    target_kinds=target_kinds,
                    trace_summary=self.summarize_traces(
                        event for case in grouped for event in case.trace_events
                    ),
                )
            )
        patterns.sort(key=lambda pattern: pattern.frequency, reverse=True)
        return patterns

    def classify(self, message: str) -> str:
        """Classify a failure message into a taxonomy bucket.

        Uses the LLM when available, falling back to regex heuristics.
        """
        if not message.strip():
            return "general_failure"
        cached = self._classify_cache.get(message)
        if cached is not None:
            return cached
        taxonomy = self._classify_with_llm(message) or self._classify_heuristic(message)
        self._classify_cache[message] = taxonomy
        return taxonomy

    def _classify_with_llm(self, message: str) -> str:
        if not (self._llm and getattr(self._llm, "available", False)):
            return ""
        response = self._llm.complete_json(
            system_prompt=(
                "You are an error-attribution engine for an LLM agent system, including "
                "cash-loan risk-control workflows. "
                "Classify the failure into exactly one taxonomy and reply with a "
                'JSON object: {"taxonomy": "<one_value>"}. Allowed values: '
                "review_gap, evidence_gap, tool_policy_gap, workflow_gap, "
                "skill_gap, prompt_gap, general_failure."
            ),
            user_prompt=f"Failure description (may include trace lines):\n{message}",
        )
        if isinstance(response, dict):
            value = str(response.get("taxonomy", "")).strip().lower()
            if value in _VALID_TAXONOMIES:
                return value
        return ""

    def _classify_heuristic(self, message: str) -> str:
        lowered = message.lower()
        if re.search(r"reviewer|gate|approved|审核|复核|拦截|compliance|合规|人工复核", lowered):
            return "review_gap"
        if re.search(
            r"evidence|citation|cite|read_file|证据|引用|征信|credit|overdue|逾期|"
            r"multi[-_ ]?loan|多头|blacklist|黑名单|device|设备|debt|负债|income|收入|拒绝原因|解释",
            lowered,
        ):
            return "evidence_gap"
        if re.search(r"tool|工具|调用|retry|search|read_credit_profile|check_blacklist|check_multi_loan|check_device", lowered):
            return "tool_policy_gap"
        if re.search(r"workflow|planner|agent|编排|流程|handoff|intake|risk_analyst|fraud_checker|风控链路", lowered):
            return "workflow_gap"
        if re.search(r"skill|技能|步骤|workflow instruction|策略配置|风控配置", lowered):
            return "skill_gap"
        if re.search(r"prompt|提示词|instruction|system", lowered):
            return "prompt_gap"
        return "general_failure"

    def target_kinds_for(self, message: str) -> List[ArtifactKind]:
        """Decide which artifact kinds likely need editing for this failure."""
        if not message.strip():
            return self._target_kinds_heuristic(message)
        cached = self._kinds_cache.get(message)
        if cached is not None:
            return list(cached)
        kinds = self._target_kinds_with_llm(message) or self._target_kinds_heuristic(message)
        self._kinds_cache[message] = list(kinds)
        return kinds

    def _target_kinds_with_llm(self, message: str) -> List[ArtifactKind]:
        if not (self._llm and getattr(self._llm, "available", False)):
            return []
        response = self._llm.complete_json(
            system_prompt=(
                "You decide which host-project artifact kinds should change to fix "
                'an agent or cash-loan risk-control failure. Reply with a JSON array of artifact kinds, ordered '
                "by importance. Allowed values: prompt, skill, tool_policy, workflow, "
                "rule_config, eval_template. Return only the JSON array."
            ),
            user_prompt=f"Failure description (may include trace lines):\n{message}",
        )
        if not isinstance(response, list):
            return []
        kinds: List[ArtifactKind] = []
        for item in response:
            try:
                kind = ArtifactKind(str(item).strip().lower())
            except ValueError:
                continue
            if kind not in kinds:
                kinds.append(kind)
        if not kinds:
            return []
        # Always keep the safe defaults available as edit targets.
        for default_kind in (ArtifactKind.PROMPT, ArtifactKind.SKILL, ArtifactKind.TOOL_POLICY):
            if default_kind not in kinds:
                kinds.append(default_kind)
        return kinds

    def _target_kinds_heuristic(self, message: str) -> List[ArtifactKind]:
        lowered = message.lower()
        kinds: List[ArtifactKind] = []
        checks = [
            (ArtifactKind.WORKFLOW, r"workflow|planner|reviewer|gate|agent|编排|流程|intake|risk_analyst|fraud_checker|compliance"),
            (ArtifactKind.SKILL, r"skill|worker|技能|步骤|evidence|citation|证据|risk_analyst|风控分析|策略配置"),
            (ArtifactKind.TOOL_POLICY, r"tool|read_file|search|工具|调用|retry|read_credit_profile|check_blacklist|check_multi_loan|check_device|征信|黑名单|多头"),
            (ArtifactKind.PROMPT, r"prompt|提示词|instruction|planner|system|准入|授信|额度|拒绝原因"),
            (ArtifactKind.EVAL_TEMPLATE, r"eval|judge|reviewer|checklist|评分|评测|合规|复核|解释"),
            (ArtifactKind.RULE_CONFIG, r"rule|规则|threshold|阈值|白名单|黑名单|decision_policy|额度|授信|拒绝|manual_review"),
        ]
        for kind, pattern in checks:
            if re.search(pattern, lowered):
                kinds.append(kind)
        for default_kind in (ArtifactKind.PROMPT, ArtifactKind.SKILL, ArtifactKind.TOOL_POLICY):
            if default_kind not in kinds:
                kinds.append(default_kind)
        return kinds

    def extract_root_signal(self, message: str) -> str:
        tokens = re.findall(r"[A-Za-z_]{3,}|[\u4e00-\u9fff]{2,6}", message)
        useful = []
        stop = {"and", "the", "with", "without", "required", "missing"}
        for token in tokens:
            lowered = token.lower()
            if lowered not in stop and lowered not in useful:
                useful.append(lowered)
            if len(useful) == 3:
                break
        return "*".join(useful) if useful else "unknown"

    def trace_text(self, events: Iterable[TraceEvent]) -> str:
        lines = []
        for event in events:
            fields = [
                f"agent={event.agent}" if event.agent else "",
                f"type={event.event_type}" if event.event_type else "",
                f"tool={event.tool}" if event.tool else "",
                f"status={event.status}" if event.status else "",
                event.message,
            ]
            lines.append(" ".join(field for field in fields if field))
        return "\n".join(lines)

    def summarize_traces(self, events: Iterable[TraceEvent]) -> Dict[str, object]:
        event_list = list(events)
        failed_agents = sorted(
            {
                event.agent
                for event in event_list
                if event.agent and self._is_failure_status(event.status, event.message)
            }
        )
        failed_tools = sorted(
            {
                event.tool
                for event in event_list
                if event.tool and self._is_failure_status(event.status, event.message)
            }
        )
        skipped_review = any(
            "review" in (event.agent or event.event_type).lower()
            and self._is_failure_status(event.status, event.message)
            for event in event_list
        )
        return {
            "event_count": len(event_list),
            "failed_agents": failed_agents,
            "failed_tools": failed_tools,
            "skipped_review": skipped_review,
        }

    def _traces_by_case(self, traces: Iterable[TraceEvent]) -> Dict[str, List[TraceEvent]]:
        grouped: Dict[str, List[TraceEvent]] = defaultdict(list)
        for event in traces:
            grouped[event.case_id].append(event)
        return grouped

    def _is_failure_status(self, status: str, message: str) -> bool:
        lowered = f"{status} {message}".lower()
        return bool(re.search(r"fail|error|missing|skipped|timeout|rejected|blocked|失败|缺失|跳过|拒绝|拦截", lowered))
