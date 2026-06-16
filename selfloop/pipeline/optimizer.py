# -*- coding: utf-8 -*-
"""Automatic black-box diagnosis and candidate generation."""

from __future__ import annotations

import json
import re
from typing import Dict, List

from selfloop.foundation.adapters import EmbeddedAdapters
from selfloop.reasoning.analysis import EmbeddedErrorAnalyzer
from selfloop.discovery.artifact_tree import ArtifactRuleTree
from selfloop.foundation.config import VALID_SAFETY_MODES, EmbeddedConfig
from selfloop.discovery.data import AdaptiveDataAdapter
from selfloop.reasoning.memory import MarkdownGrepMemoryBackend
from selfloop.reasoning.evaluator import HeuristicEvaluator, LLMJudgeEvaluator
from selfloop.foundation.models import (
    Artifact,
    ArtifactKind,
    ArtifactRegistry,
    Candidate,
    ErrorSignal,
    OptimizationReport,
    RunnerResult,
)
from selfloop.llm.provider import LLMProvider, OptionalQwenProvider
from selfloop.reasoning.reflection import EmbeddedReflector
from selfloop.pipeline.plugin_loader import summarize_embedded_adapters
from selfloop.execution.runner import BlackBoxRunner
from selfloop.execution.safety import SafetyController
from selfloop.discovery.scanner import ProjectScanner


_KEYWORDS_BY_KIND = {
    ArtifactKind.PROMPT: {"prompt", "提示词", "system", "planner", "instruction", "计划", "准入", "授信", "额度", "拒绝原因"},
    ArtifactKind.SKILL: {"skill", "技能", "worker", "risk_analyst", "工具使用", "citation", "evidence", "证据", "风控分析"},
    ArtifactKind.TOOL_POLICY: {
        "tool",
        "工具",
        "调用",
        "retry",
        "search",
        "read_file",
        "read_credit_profile",
        "check_blacklist",
        "check_multi_loan",
        "check_device_risk",
        "征信",
        "多头",
    },
    ArtifactKind.WORKFLOW: {"workflow", "编排", "agent", "planner", "reviewer", "gate", "流程", "intake", "fraud_checker", "compliance"},
    ArtifactKind.RULE_CONFIG: {"rule", "rules", "规则", "threshold", "thresholds", "白名单", "黑名单", "decision_policy", "manual_review"},
    ArtifactKind.EVAL_TEMPLATE: {"eval", "judge", "reviewer", "checklist", "评分", "评测", "合规", "复核", "解释"},
}


class OptimizerAgent:
    """Full automatic loop over a black-box host project."""

    def __init__(
        self,
        config: EmbeddedConfig,
        registry: ArtifactRegistry | None = None,
        safety: SafetyController | None = None,
        llm_provider: LLMProvider | None = None,
        adapters: EmbeddedAdapters | None = None,
    ):
        self._adapters = adapters or EmbeddedAdapters()
        self._config = config
        self._registry = registry or self._scan_registry()
        self._safety = safety or SafetyController(
            config,
            artifact_writer=self._adapters.artifact_writer,
            runner_factory=self._adapters.runner_factory,
        )
        self._llm = llm_provider or LLMProvider()
        self._data = AdaptiveDataAdapter()
        self._memory = MarkdownGrepMemoryBackend(
            config.project_root / ".slo" / "memory",
            llm_provider=self._llm,
        )
        self._analyzer = EmbeddedErrorAnalyzer(llm_provider=self._llm)
        # An explicit adapter evaluator always wins; otherwise use the LLM judge
        # (which itself falls back to the heuristic when the LLM is unavailable).
        self._evaluator = self._adapters.evaluator or LLMJudgeEvaluator(
            llm_provider=self._llm,
            pass_threshold=0.5,
        )

    def auto(self) -> OptimizationReport:
        if self._config.safety_mode not in VALID_SAFETY_MODES:
            return OptimizationReport(
                status="configuration_failed",
                scanned_artifact_count=len(self._registry.artifacts),
                reasons=[
                    "Invalid safety.mode "
                    f"{self._config.safety_mode!r}; expected one of {', '.join(sorted(VALID_SAFETY_MODES))}"
                ],
                publish_passed=False,
                publish_block_reason="invalid safety.mode",
                adapter_summary=summarize_embedded_adapters(self._config, self._adapters),
            )
        adapter_summary = summarize_embedded_adapters(self._config, self._adapters)
        outputs_only = self._uses_provided_outputs()
        if outputs_only and self._config.safety_mode == "auto_with_rollback":
            return OptimizationReport(
                status="configuration_failed",
                scanned_artifact_count=len(self._registry.artifacts),
                reasons=["data.outputs without runner.command only supports dry_run or manual_review"],
                publish_passed=False,
                publish_block_reason="outputs-only mode cannot auto write back",
                adapter_summary=adapter_summary,
            )
        runner_result = self._initial_runner_result() if outputs_only else self._make_runner(project_root=None).run()
        if runner_result.returncode != 0:
            return OptimizationReport(
                status="validation_failed",
                scanned_artifact_count=len(self._registry.artifacts),
                validation_returncode=runner_result.returncode,
                reasons=[runner_result.stderr or "host runner failed before optimization"],
                publish_passed=False,
                publish_block_reason="host runner failed before optimization",
                trace_summary={},
            )

        signals = self._load_error_signals()
        traces = self._load_traces()
        trace_summary = self._analyzer.summarize_traces(traces)
        badcases = self._analyzer.from_signals(signals, traces=traces)
        evaluation_before = self._evaluator.evaluate(runner_result.outputs, badcases)
        patterns = self._analyzer.analyze(badcases)
        tree = ArtifactRuleTree.from_registry(self._registry)
        memory_result = self._memory.search_context("\n".join(pattern.fingerprint for pattern in patterns))
        reflection = EmbeddedReflector(llm_provider=self._llm).reflect(
            patterns=patterns,
            tree=tree,
            memory_prompt=memory_result.memory_prompt,
        )
        candidates = self._candidates_from_deltas(reflection.deltas, tree)
        if not candidates:
            candidates = self.generate_candidates(signals)
        if not candidates:
            return OptimizationReport(
                status="no_candidates",
                scanned_artifact_count=len(self._registry.artifacts),
                validation_returncode=runner_result.returncode,
                reasons=["no writable artifact matched the error signals"],
                taxonomy_summary=self._taxonomy_summary(patterns),
                gradients_generated=len(reflection.gradients),
                deltas_verified=len(reflection.deltas),
                memory_hits=memory_result.hit_count,
                evaluation_score=evaluation_before.score,
                evaluation_passed=evaluation_before.passed,
                evaluation_failures=evaluation_before.failure_count,
                publish_passed=False,
                publish_block_reason="no candidates",
                adapter_summary=adapter_summary,
                trace_summary=trace_summary,
            )

        candidate_previews = self._candidate_previews(candidates)
        if outputs_only:
            return OptimizationReport(
                status="validated",
                scanned_artifact_count=len(self._registry.artifacts),
                candidate_count=len(candidates),
                candidate_previews=candidate_previews,
                modified_artifact_count=0,
                validation_returncode=runner_result.returncode,
                reasons=[candidate.reason for candidate in candidates],
                taxonomy_summary=self._taxonomy_summary(patterns),
                gradients_generated=len(reflection.gradients),
                deltas_verified=len(reflection.deltas),
                memory_hits=memory_result.hit_count,
                evaluation_score=evaluation_before.score,
                evaluation_passed=evaluation_before.passed,
                evaluation_failures=evaluation_before.failure_count,
                publish_passed=False,
                publish_block_reason="data.outputs mode requires review before writeback",
                adapter_summary=adapter_summary,
                trace_summary=trace_summary,
                touched_artifacts=sorted({candidate.artifact.relative_path for candidate in candidates}),
                touched_nodes=[candidate.target_node_id for candidate in candidates if candidate.target_node_id],
                report_details={
                    "evaluation": {"before": evaluation_before.to_dict()},
                    "patterns": [pattern.to_dict() for pattern in patterns],
                    "deltas": [delta.to_dict() for delta in reflection.deltas],
                    "input_mode": "outputs",
                },
            )
        validation = self._safety.validate(candidates)
        evaluation_after = self._evaluator.evaluate(validation.runner_result.outputs, badcases)
        if not validation.passed:
            return OptimizationReport(
                status="validation_failed",
                scanned_artifact_count=len(self._registry.artifacts),
                candidate_count=len(candidates),
                candidate_previews=candidate_previews,
                validation_returncode=validation.runner_result.returncode,
                reasons=[validation.runner_result.stderr or "sandbox validation failed"],
                taxonomy_summary=self._taxonomy_summary(patterns),
                gradients_generated=len(reflection.gradients),
                deltas_verified=len(reflection.deltas),
                memory_hits=memory_result.hit_count,
                evaluation_score=evaluation_after.score,
                evaluation_passed=evaluation_after.passed,
                evaluation_failures=evaluation_after.failure_count,
                publish_passed=False,
                publish_block_reason="sandbox validation failed",
                adapter_summary=adapter_summary,
                trace_summary=trace_summary,
                touched_artifacts=sorted({candidate.artifact.relative_path for candidate in candidates}),
                touched_nodes=[candidate.target_node_id for candidate in candidates if candidate.target_node_id],
                report_details={"evaluation": evaluation_after.to_dict()},
            )
        if evaluation_after.score < self._config.min_evaluation_score:
            return OptimizationReport(
                status="evaluation_failed",
                scanned_artifact_count=len(self._registry.artifacts),
                candidate_count=len(candidates),
                candidate_previews=candidate_previews,
                validation_returncode=validation.runner_result.returncode,
                reasons=[
                    f"evaluation score {evaluation_after.score:.2f} below "
                    f"threshold {self._config.min_evaluation_score:.2f}"
                ],
                taxonomy_summary=self._taxonomy_summary(patterns),
                gradients_generated=len(reflection.gradients),
                deltas_verified=len(reflection.deltas),
                memory_hits=memory_result.hit_count,
                evaluation_score=evaluation_after.score,
                evaluation_passed=False,
                evaluation_failures=evaluation_after.failure_count,
                publish_passed=False,
                publish_block_reason=(
                    f"evaluation score {evaluation_after.score:.2f} below "
                    f"threshold {self._config.min_evaluation_score:.2f}"
                ),
                adapter_summary=adapter_summary,
                trace_summary=trace_summary,
                touched_artifacts=sorted({candidate.artifact.relative_path for candidate in candidates}),
                touched_nodes=[candidate.target_node_id for candidate in candidates if candidate.target_node_id],
                report_details={
                    "evaluation": {
                        "before": evaluation_before.to_dict(),
                        "after": evaluation_after.to_dict(),
                    }
                },
            )
        if self._config.safety_mode in {"dry_run", "manual_review"}:
            return OptimizationReport(
                status="validated",
                scanned_artifact_count=len(self._registry.artifacts),
                candidate_count=len(candidates),
                candidate_previews=candidate_previews,
                modified_artifact_count=0,
                validation_returncode=validation.runner_result.returncode,
                reasons=[candidate.reason for candidate in candidates],
                taxonomy_summary=self._taxonomy_summary(patterns),
                gradients_generated=len(reflection.gradients),
                deltas_verified=len(reflection.deltas),
                memory_hits=memory_result.hit_count,
                evaluation_score=evaluation_after.score,
                evaluation_passed=evaluation_after.passed,
                evaluation_failures=evaluation_after.failure_count,
                publish_passed=False,
                publish_block_reason=f"safety mode {self._config.safety_mode} requires review before writeback",
                adapter_summary=adapter_summary,
                trace_summary=trace_summary,
                touched_artifacts=sorted({candidate.artifact.relative_path for candidate in candidates}),
                touched_nodes=[candidate.target_node_id for candidate in candidates if candidate.target_node_id],
                report_details={
                    "evaluation": {
                        "before": evaluation_before.to_dict(),
                        "after": evaluation_after.to_dict(),
                    },
                    "patterns": [pattern.to_dict() for pattern in patterns],
                    "deltas": [delta.to_dict() for delta in reflection.deltas],
                },
            )

        rollback_id = self._safety.apply(candidates)
        self._write_memory_lesson(signals, candidates)
        return OptimizationReport(
            status="applied",
            scanned_artifact_count=len(self._registry.artifacts),
            candidate_count=len(candidates),
            candidate_previews=candidate_previews,
            modified_artifact_count=len({candidate.artifact.relative_path for candidate in candidates}),
            rollback_id=rollback_id,
            validation_returncode=validation.runner_result.returncode,
            reasons=[candidate.reason for candidate in candidates],
            taxonomy_summary=self._taxonomy_summary(patterns),
            gradients_generated=len(reflection.gradients),
            deltas_verified=len(reflection.deltas),
            memory_hits=memory_result.hit_count,
            evaluation_score=evaluation_after.score,
            evaluation_passed=evaluation_after.passed,
            evaluation_failures=evaluation_after.failure_count,
            publish_passed=True,
            publish_block_reason="",
            adapter_summary=adapter_summary,
            trace_summary=trace_summary,
            touched_artifacts=sorted({candidate.artifact.relative_path for candidate in candidates}),
            touched_nodes=[candidate.target_node_id for candidate in candidates if candidate.target_node_id],
            report_details={
                "evaluation": {
                    "before": evaluation_before.to_dict(),
                    "after": evaluation_after.to_dict(),
                },
                "patterns": [pattern.to_dict() for pattern in patterns],
                "deltas": [delta.to_dict() for delta in reflection.deltas],
            },
        )

    def generate_candidates(self, signals: List[ErrorSignal]) -> List[Candidate]:
        combined = "\n".join(signal.message for signal in signals if signal.message)
        if self._llm.available:
            llm_kinds = self._diagnose_with_llm(combined)
        else:
            llm_kinds = []
        target_kinds = llm_kinds or self._diagnose_kinds(combined)
        if not target_kinds:
            target_kinds = [ArtifactKind.PROMPT, ArtifactKind.SKILL, ArtifactKind.TOOL_POLICY]
        for default_kind in (ArtifactKind.PROMPT, ArtifactKind.SKILL, ArtifactKind.TOOL_POLICY):
            if default_kind not in target_kinds and self._registry.by_kind(default_kind):
                target_kinds.append(default_kind)

        tree = ArtifactRuleTree.from_registry(self._registry)
        candidates = []
        for kind in target_kinds:
            artifact = self._pick_artifact(kind, combined)
            if artifact:
                node = tree.best_node_for_kind(kind, combined)
                candidates.append(
                    Candidate(
                        artifact=artifact,
                        reason=f"black-box error signal suggests improving {kind.value}",
                        patch_text=self._patch_for(kind, combined),
                        target_node_id=node.id if node else "",
                        target_start_line=node.start_line if node else 1,
                        target_end_line=node.end_line if node else 1,
                    )
                )
        return self._dedupe_candidates(candidates)

    def _load_error_signals(self) -> List[ErrorSignal]:
        path = self._config.resolve(self._config.error_signals_path) if self._config.error_signals_path else None
        if path and path.exists():
            return self._data.load_error_signals(path)
        return [ErrorSignal(case_id="", message="unknown black-box failure", source="fallback")]

    def _uses_provided_outputs(self) -> bool:
        return bool(self._config.outputs_path and not (self._config.runner_command or self._adapters.runner_factory))

    def _initial_runner_result(self):
        path = self._config.resolve(self._config.outputs_path)
        outputs = self._data.load_outputs(path) if path.exists() else []
        return RunnerResult(returncode=0, stdout="", stderr="", output_path=path, outputs=outputs)

    def _load_traces(self):
        path = self._config.resolve(self._config.traces_path) if self._config.traces_path else None
        if path and path.exists():
            return self._data.load_traces(path)
        return []

    def _scan_registry(self) -> ArtifactRegistry:
        if self._adapters.scanner:
            return self._adapters.scanner.scan()
        return ProjectScanner(self._config).scan()

    def _make_runner(self, project_root=None):
        if self._adapters.runner_factory:
            return self._adapters.runner_factory(self._config, project_root)
        return BlackBoxRunner(self._config, project_root=project_root)

    def _diagnose_kinds(self, text: str) -> List[ArtifactKind]:
        lowered = text.lower()
        scored: Dict[ArtifactKind, int] = {}
        for kind, keywords in _KEYWORDS_BY_KIND.items():
            scored[kind] = sum(1 for keyword in keywords if keyword.lower() in lowered)
        ranked = [kind for kind, score in sorted(scored.items(), key=lambda item: item[1], reverse=True) if score > 0]
        if ArtifactKind.PROMPT not in ranked and re.search(r"planner|prompt|提示词|instruction|计划|准入|授信|额度|拒绝原因", lowered):
            ranked.append(ArtifactKind.PROMPT)
        if ArtifactKind.SKILL not in ranked and re.search(r"worker|skill|risk_analyst|工具使用|证据|citation|风控分析", lowered):
            ranked.append(ArtifactKind.SKILL)
        if ArtifactKind.TOOL_POLICY not in ranked and re.search(r"tool|read_file|search|read_credit_profile|check_blacklist|check_multi_loan|工具|调用|征信|黑名单|多头", lowered):
            ranked.append(ArtifactKind.TOOL_POLICY)
        if ArtifactKind.WORKFLOW not in ranked and re.search(r"planner|reviewer|gate|agent|编排|workflow|intake|fraud_checker|compliance", lowered):
            ranked.append(ArtifactKind.WORKFLOW)
        return ranked[:6]

    def _diagnose_with_llm(self, text: str) -> List[ArtifactKind]:
        try:
            response = self._llm.complete(
                system_prompt="You diagnose which artifact kinds should change for an agent or cash-loan risk-control failure. Output JSON list only.",
                user_prompt=(
                    "Choose from prompt, skill, tool_policy, workflow, rule_config, eval_template. "
                    f"Error signals:\n{text}"
                ),
            )
            data = json.loads(response)
            if isinstance(data, list):
                kinds = []
                for item in data:
                    try:
                        kinds.append(ArtifactKind(str(item)))
                    except ValueError:
                        continue
                return kinds[:4]
        except Exception:
            return []
        return []

    def _pick_artifact(self, kind: ArtifactKind, text: str) -> Artifact | None:
        artifacts = self._registry.by_kind(kind)
        if not artifacts:
            return None
        lowered = text.lower()
        return max(
            artifacts,
            key=lambda artifact: sum(1 for token in re.findall(r"[\w\u4e00-\u9fff]+", artifact.relative_path.lower()) if token in lowered),
        )

    def _patch_for(self, kind: ArtifactKind, text: str) -> str:
        summary = " ".join(text.strip().split())[:500] or "black-box failure"
        if kind == ArtifactKind.PROMPT:
            body = "Before final output, explicitly check the cash-loan risk signal and state which evidence supports the decision."
        elif kind == ArtifactKind.SKILL:
            body = "When using this skill, require credit, multi-loan, blacklist, device-risk, and debt-burden evidence before any approval, rejection, or credit-line recommendation."
        elif kind == ArtifactKind.TOOL_POLICY:
            body = "Prefer risk-evidence tools before generation tools; retry once when credit, fraud, multi-loan, or device-risk evidence is missing."
        elif kind == ArtifactKind.WORKFLOW:
            body = "Add a compliance reviewer gate after risk and fraud checks; the reviewer must block approvals missing required evidence, rule hits, or reject reasons."
        elif kind == ArtifactKind.EVAL_TEMPLATE:
            body = "Score failures for missing risk evidence, skipped compliance review, wrong tool order, unsupported approvals, and missing rejection explanations."
        elif kind == ArtifactKind.RULE_CONFIG:
            body = "Add a risk-control guardrail rule for the observed failure pattern and keep the previous behavior as regression baseline."
        else:
            body = "Record this failure pattern as a reusable lesson."
        return (
            "# SLO AUTO-OPTIMIZATION PATCH\n"
            f"- Observed error: {summary}\n"
            f"- Required change: {body}\n"
            "# END SLO AUTO-OPTIMIZATION PATCH"
        )

    def _candidates_from_deltas(self, deltas, tree: ArtifactRuleTree) -> List[Candidate]:
        candidates = []
        for delta in deltas:
            artifact = tree.artifacts.get(delta.target_artifact_id)
            node = tree.get_node(delta.target_node_id)
            if not artifact:
                continue
            candidates.append(
                Candidate(
                    artifact=artifact,
                    reason=(
                        f"{delta.taxonomy} -> {delta.target_kind.value}; "
                        f"{delta.expected_impact or delta.suggestion_type}"
                    ),
                    patch_text=self._patch_from_delta(delta),
                    target_node_id=delta.target_node_id,
                    target_start_line=node.start_line if node else 1,
                    target_end_line=node.end_line if node else 1,
                    source_delta=delta.delta_content,
                )
            )
        return self._dedupe_candidates(candidates)

    def _patch_from_delta(self, delta) -> str:
        return (
            "# SLO AUTO-OPTIMIZATION PATCH\n"
            f"- Target node: {delta.target_node_id}\n"
            f"- Taxonomy: {delta.taxonomy}\n"
            f"{delta.delta_content}\n"
            "# END SLO AUTO-OPTIMIZATION PATCH"
        )

    def _dedupe_candidates(self, candidates: List[Candidate]) -> List[Candidate]:
        by_artifact: Dict[str, Candidate] = {}
        for candidate in candidates:
            key = candidate.artifact.relative_path
            existing = by_artifact.get(key)
            if not existing:
                by_artifact[key] = candidate
                continue
            existing.reason = f"{existing.reason}; {candidate.reason}"
            existing.patch_text = self._merge_patch_text(existing.patch_text, candidate.patch_text)
            existing.source_delta = "\n".join(part for part in [existing.source_delta, candidate.source_delta] if part)
        return list(by_artifact.values())

    def _merge_patch_text(self, first: str, second: str) -> str:
        first_body = self._strip_patch_markers(first)
        second_body = self._strip_patch_markers(second)
        if second_body in first_body:
            merged_body = first_body
        else:
            merged_body = f"{first_body}\n{second_body}".strip()
        return "# SLO AUTO-OPTIMIZATION PATCH\n" + merged_body + "\n# END SLO AUTO-OPTIMIZATION PATCH"

    def _strip_patch_markers(self, text: str) -> str:
        lines = []
        for line in text.splitlines():
            stripped = line.strip()
            if stripped in {"# SLO AUTO-OPTIMIZATION PATCH", "# END SLO AUTO-OPTIMIZATION PATCH"}:
                continue
            lines.append(line)
        return "\n".join(lines).strip()

    def _write_memory_lesson(self, signals: List[ErrorSignal], candidates: List[Candidate]) -> None:
        title = "auto optimization lesson"
        errors = "\n".join(f"- {signal.message}" for signal in signals if signal.message)
        edits = "\n".join(f"- {candidate.artifact.relative_path}: {candidate.reason}" for candidate in candidates)
        self._memory.write_lesson(title, f"## Error signals\n{errors}\n\n## Applied edits\n{edits}")

    def _taxonomy_summary(self, patterns) -> Dict[str, int]:
        summary: Dict[str, int] = {}
        for pattern in patterns:
            summary[pattern.taxonomy] = summary.get(pattern.taxonomy, 0) + pattern.frequency
        return summary

    def _candidate_previews(self, candidates: List[Candidate]) -> List[Dict[str, object]]:
        previews = []
        for candidate in candidates:
            previews.append(
                {
                    "artifact": candidate.artifact.relative_path,
                    "artifact_kind": candidate.artifact.kind.value,
                    "target_node_id": candidate.target_node_id,
                    "target_start_line": candidate.target_start_line,
                    "target_end_line": candidate.target_end_line,
                    "reason": candidate.reason,
                    "patch_text": candidate.patch_text,
                    "source_delta": candidate.source_delta,
                }
            )
        return previews
