# -*- coding: utf-8 -*-
"""Evaluation for black-box embedded optimization.

Two evaluators are provided:

* :class:`HeuristicEvaluator` - deterministic keyword coverage scoring. No
  network, no host internals. Used as the default and as the fallback.
* :class:`LLMJudgeEvaluator` - an LLM judge that rates whether the host
  outputs actually resolve the observed failures, falling back to the
  heuristic score when the LLM is unavailable or returns an unusable reply.
"""

from __future__ import annotations

import dataclasses
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List

from selfloop.foundation.models import EmbeddedBadcase


@dataclass
class EvaluationResult:
    score: float = 0.0
    failure_count: int = 0
    passed: bool = False
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)


class HeuristicEvaluator:
    """Score outputs against error signals without requiring host internals."""

    def evaluate(self, outputs: List[Dict[str, Any]], badcases: List[EmbeddedBadcase]) -> EvaluationResult:
        text = "\n".join(str(item) for item in outputs).lower()
        required_terms = self._required_terms(badcases)
        if not required_terms:
            return EvaluationResult(score=1.0 if outputs else 0.0, failure_count=0 if outputs else 1, passed=bool(outputs))
        matched = [term for term in required_terms if term in text]
        missing = [term for term in required_terms if term not in text]
        score = len(matched) / len(required_terms)
        return EvaluationResult(
            score=score,
            failure_count=len(missing),
            passed=score >= 0.5,
            details={"required_terms": required_terms, "matched_terms": matched, "missing_terms": missing},
        )

    def _required_terms(self, badcases: List[EmbeddedBadcase]) -> List[str]:
        terms = []
        mapping = {
            r"reviewer|gate|审核|复核|compliance|合规|人工复核": "reviewer",
            r"evidence|citation|cite|证据|引用|evidence_sources": "evidence",
            r"tool|read_file|search|工具": "read_file",
            r"workflow|planner|agent|编排": "planner",
            r"risk|风控|现金贷|准入": "risk",
            r"credit|征信|授信": "credit",
            r"overdue|逾期": "overdue",
            r"multi[-_ ]?loan|多头": "multi",
            r"blacklist|黑名单": "blacklist",
            r"device|设备": "device",
            r"debt|负债": "debt",
            r"rule|rules|规则|threshold|thresholds|阈值": "rules",
            r"decision|approve|approval|reject|拒绝|通过|决策|额度": "decision",
            r"reason|reasons|原因|解释|explainability": "reason",
        }
        combined = "\n".join(case.message for case in badcases).lower()
        for pattern, term in mapping.items():
            if re.search(pattern, combined) and term not in terms:
                terms.append(term)
        return terms


class LLMJudgeEvaluator:
    """LLM-as-judge evaluator with a deterministic heuristic fallback.

    The judge receives the observed failures and the (post-edit) host outputs
    and returns a 0-1 quality score plus a short rationale. Any failure -
    no provider, network error, malformed reply - degrades cleanly to the
    :class:`HeuristicEvaluator` score so the optimization loop never stalls.
    """

    def __init__(self, llm_provider=None, pass_threshold: float = 0.5, max_outputs: int = 20):
        self._llm = llm_provider
        self._fallback = HeuristicEvaluator()
        self._pass_threshold = pass_threshold
        self._max_outputs = max_outputs

    def evaluate(self, outputs: List[Dict[str, Any]], badcases: List[EmbeddedBadcase]) -> EvaluationResult:
        judged = self._evaluate_with_llm(outputs, badcases)
        if judged is not None:
            return judged
        return self._fallback.evaluate(outputs, badcases)

    def _evaluate_with_llm(self, outputs, badcases) -> EvaluationResult | None:
        if not (self._llm and getattr(self._llm, "available", False)):
            return None
        if not badcases:
            return None
        failures = "\n".join(f"- {case.message}" for case in badcases if case.message)
        sampled = outputs[: self._max_outputs]
        outputs_text = "\n".join(str(item) for item in sampled) or "(no outputs produced)"
        response = self._llm.complete_json(
            system_prompt=(
                "You are a strict evaluator for an LLM agent system. Given the known "
                "failure modes and the system's outputs, judge how well the outputs "
                "avoid those failures. Reply with JSON only: "
                '{"score": number between 0 and 1, "failure_count": integer, '
                '"rationale": short string}. A score of 1 means every failure mode is '
                "clearly addressed; 0 means none are."
            ),
            user_prompt=(
                f"Known failure modes:\n{failures}\n\n"
                f"System outputs:\n{outputs_text}"
            ),
        )
        if not isinstance(response, dict):
            return None
        try:
            score = float(response.get("score"))
        except (TypeError, ValueError):
            return None
        score = max(0.0, min(1.0, score))
        failure_count = response.get("failure_count")
        try:
            failure_count = int(failure_count)
        except (TypeError, ValueError):
            failure_count = 0 if score >= self._pass_threshold else len(badcases)
        return EvaluationResult(
            score=score,
            failure_count=failure_count,
            passed=score >= self._pass_threshold,
            details={
                "judge": "llm",
                "rationale": str(response.get("rationale", ""))[:500],
                "heuristic": self._fallback.evaluate(outputs, badcases).to_dict(),
            },
        )
