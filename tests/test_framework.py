# -*- coding: utf-8 -*-
"""Tests for the low-touch embeddable optimization framework."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from selfloop import (
    ArtifactRuleTree,
    ArtifactKind,
    BlackBoxRunner,
    EmbeddedAdapters,
    EmbeddedConfig,
    MarkdownGrepMemoryBackend,
    OptimizerAgent,
    ProjectScanner,
    SafetyController,
)
from selfloop.reasoning.analysis import EmbeddedErrorAnalyzer
from selfloop.execution.applier import PatchApplier
from selfloop.discovery.data import AdaptiveDataAdapter
from selfloop.reasoning.evaluator import HeuristicEvaluator
from selfloop.foundation.models import Candidate, ErrorSignal, RunnerResult
from selfloop.reasoning.reflection import EmbeddedReflector


def _write_jsonl_for_test(rows) -> Path:
    path = Path(tempfile.mkdtemp()) / "rows.jsonl"
    path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
        encoding="utf-8",
    )
    return path


def _write_host_project(root: Path) -> Path:
    (root / "prompts").mkdir()
    (root / "skills").mkdir()
    (root / "config").mkdir()
    (root / "data").mkdir()
    (root / "memory").mkdir()

    (root / "prompts" / "planner_prompt.md").write_text(
        "Plan the cash-loan risk review and assign evidence checks.\n",
        encoding="utf-8",
    )
    (root / "skills" / "worker.SKILL.md").write_text(
        "---\nname: risk_analyst\n---\n# Risk Analyst Skill\nReview cash-loan applications from verified risk evidence.\n",
        encoding="utf-8",
    )
    (root / "config" / "tool_policy.yaml").write_text(
        "tools:\n  read_credit_profile: required\n  check_blacklist: required\n",
        encoding="utf-8",
    )
    (root / "config" / "workflow.yaml").write_text(
        "agents:\n  - intake\n  - risk_analyst\n  - compliance_reviewer\n",
        encoding="utf-8",
    )
    (root / "config" / "reviewer_checklist.md").write_text(
        "# Compliance Reviewer Checklist\nBlock approvals missing risk evidence.\n",
        encoding="utf-8",
    )
    (root / "memory" / "lessons.md").write_text(
        "# Lessons\nAlways require credit, fraud, and compliance evidence.\n",
        encoding="utf-8",
    )

    (root / "data" / "cases.jsonl").write_text(
        json.dumps({"id": "case-1", "input": "review a cash-loan application"}, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    (root / "data" / "errors.jsonl").write_text(
        json.dumps(
            {
                "case_id": "case-1",
                "message": "risk workflow missed a compliance reviewer gate and risk_analyst skill lacks credit evidence rules",
                "source": "human",
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    run_agent = root / "run_agent.py"
    run_agent.write_text(
        "\n".join(
            [
                "import argparse, json",
                "parser = argparse.ArgumentParser()",
                "parser.add_argument('--input')",
                "parser.add_argument('--output')",
                "args = parser.parse_args()",
                "rows = []",
                "with open(args.input, encoding='utf-8') as f:",
                "    for line in f:",
                "        if line.strip():",
                "            case = json.loads(line)",
                "            rows.append({'id': case.get('id'), 'decision': 'draft approval without risk evidence or compliance reviewer gate'})",
                "with open(args.output, 'w', encoding='utf-8') as f:",
                "    for row in rows:",
                "        f.write(json.dumps(row, ensure_ascii=False) + '\\n')",
            ]
        ),
        encoding="utf-8",
    )
    return run_agent


def test_project_scanner_discovers_multiple_artifact_kinds(tmp_path):
    _write_host_project(tmp_path)
    (tmp_path / ".slo" / "sandboxes" / "old" / "prompts").mkdir(parents=True)
    (tmp_path / ".slo" / "sandboxes" / "old" / "prompts" / "ghost_prompt.md").write_text(
        "do not scan runtime state",
        encoding="utf-8",
    )
    config = EmbeddedConfig.from_dict(
        {
            "project": {"root": str(tmp_path), "name": "demo"},
            "artifacts": {"auto_discover": True},
        }
    )

    registry = ProjectScanner(config).scan()

    kinds = {artifact.kind for artifact in registry.artifacts}
    assert ArtifactKind.PROMPT in kinds
    assert ArtifactKind.SKILL in kinds
    assert ArtifactKind.TOOL_POLICY in kinds
    assert ArtifactKind.WORKFLOW in kinds
    assert ArtifactKind.EVAL_TEMPLATE in kinds
    assert ArtifactKind.MEMORY in kinds
    assert not any(".slo/" in artifact.relative_path for artifact in registry.artifacts)


def test_project_scanner_skips_configured_runner_script(tmp_path):
    _write_host_project(tmp_path)
    config = EmbeddedConfig.from_dict(
        {
            "project": {"root": str(tmp_path), "name": "demo"},
            "runner": {"command": f"{sys.executable} run_agent.py --input {{input_file}} --output {{output_file}}"},
        }
    )

    registry = ProjectScanner(config).scan()

    assert "run_agent.py" not in {artifact.relative_path for artifact in registry.artifacts}


def test_embedded_config_loads_yaml_block_and_inline_lists(tmp_path):
    config_path = tmp_path / "slo.yaml"
    config_path.write_text(
        "\n".join(
            [
                "project:",
                "  root: .",
                "  name: demo",
                "artifacts:",
                "  include:",
                "    - prompts/*.md",
                "    - skills/*.SKILL.md",
                "  exclude: [memory/*.md, \"config/private*.yaml\"]",
                "",
            ]
        ),
        encoding="utf-8",
    )

    config = EmbeddedConfig.load(config_path)

    assert config.include == ["prompts/*.md", "skills/*.SKILL.md"]
    assert config.exclude == ["memory/*.md", "config/private*.yaml"]


def test_project_scanner_honors_yaml_include_exclude_patterns(tmp_path):
    _write_host_project(tmp_path)
    config_path = tmp_path / "slo.yaml"
    config_path.write_text(
        "\n".join(
            [
                "project:",
                "  root: .",
                "  name: demo",
                "artifacts:",
                "  include:",
                "    - prompts/*.md",
                "    - skills/*.SKILL.md",
                "    - config/*.yaml",
                "  exclude:",
                "    - config/workflow.yaml",
                "",
            ]
        ),
        encoding="utf-8",
    )

    registry = ProjectScanner(EmbeddedConfig.load(config_path)).scan()
    paths = {artifact.relative_path for artifact in registry.artifacts}

    assert "prompts/planner_prompt.md" in paths
    assert "skills/worker.SKILL.md" in paths
    assert "config/tool_policy.yaml" in paths
    assert "config/workflow.yaml" not in paths
    assert "memory/lessons.md" not in paths


def test_project_scanner_uses_marked_artifacts_when_auto_discover_is_off(tmp_path):
    _write_host_project(tmp_path)
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "agent_contract.txt").write_text(
        "This text describes when the risk analyst should require credit evidence.\n",
        encoding="utf-8",
    )
    config_path = tmp_path / "slo.yaml"
    config_path.write_text(
        "\n".join(
            [
                "project:",
                "  root: .",
                "  name: demo",
                "artifacts:",
                "  auto_discover: false",
                "  marked:",
                "    docs/agent_contract.txt: skill",
                "",
            ]
        ),
        encoding="utf-8",
    )

    registry = ProjectScanner(EmbeddedConfig.load(config_path)).scan()

    assert len(registry.artifacts) == 1
    artifact = registry.artifacts[0]
    assert artifact.relative_path == "docs/agent_contract.txt"
    assert artifact.kind == ArtifactKind.SKILL
    assert artifact.metadata["marked"] is True


def test_project_scanner_marked_artifacts_override_auto_classification(tmp_path):
    _write_host_project(tmp_path)
    config = EmbeddedConfig.from_dict(
        {
            "project": {"root": str(tmp_path), "name": "demo"},
            "artifacts": {
                "auto_discover": True,
                "marked": {
                    "config/workflow.yaml": "tool_policy",
                },
            },
        }
    )

    registry = ProjectScanner(config).scan()
    workflow = next(artifact for artifact in registry.artifacts if artifact.relative_path == "config/workflow.yaml")

    assert workflow.kind == ArtifactKind.TOOL_POLICY
    assert workflow.metadata["marked"] is True
    assert len([artifact for artifact in registry.artifacts if artifact.relative_path == "config/workflow.yaml"]) == 1


def test_black_box_runner_executes_host_command(tmp_path):
    _write_host_project(tmp_path)
    config = EmbeddedConfig.from_dict(
        {
            "project": {"root": str(tmp_path), "name": "demo"},
            "runner": {
                "command": f"{sys.executable} run_agent.py --input {{input_file}} --output {{output_file}}"
            },
            "data": {"cases": "data/cases.jsonl", "error_signals": "data/errors.jsonl"},
        }
    )

    result = BlackBoxRunner(config).run()

    assert result.returncode == 0
    assert result.outputs == [{"id": "case-1", "decision": "draft approval without risk evidence or compliance reviewer gate"}]


def test_adaptive_data_adapter_accepts_dialogue_csv_and_plain_text_errors(tmp_path):
    cases_path = tmp_path / "cases.csv"
    cases_path.write_text(
        "id,dialogue,ground_truth\n1,用户问怎么还款,应该回答还款路径\n",
        encoding="utf-8",
    )
    errors_path = tmp_path / "errors.txt"
    errors_path.write_text("对话归因错误，需要修改 skill 和提示词\n", encoding="utf-8")

    adapter = AdaptiveDataAdapter()
    cases = adapter.load_cases(cases_path)
    errors = adapter.load_error_signals(errors_path)

    assert cases[0].case_id == "1"
    assert cases[0].input == "用户问怎么还款"
    assert errors[0].message == "对话归因错误，需要修改 skill 和提示词"


def test_adaptive_data_adapter_loads_provided_outputs(tmp_path):
    outputs_path = tmp_path / "outputs.jsonl"
    outputs_path.write_text(
        json.dumps({"id": "case-1", "decision": "draft approval without risk evidence or compliance reviewer gate"}, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    text_outputs_path = tmp_path / "outputs.txt"
    text_outputs_path.write_text("plain text output\n", encoding="utf-8")

    outputs = AdaptiveDataAdapter().load_outputs(outputs_path)
    text_outputs = AdaptiveDataAdapter().load_outputs(text_outputs_path)

    assert outputs[0] == {"id": "case-1", "decision": "draft approval without risk evidence or compliance reviewer gate"}
    assert text_outputs[0] == {"text": "plain text output"}


def test_adaptive_data_adapter_loads_agent_tool_traces(tmp_path):
    traces_path = tmp_path / "traces.jsonl"
    traces_path.write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "case_id": "case-1",
                        "step_id": "1",
                        "agent": "risk_analyst",
                        "event_type": "tool_call",
                        "tool": "read_credit_profile",
                        "status": "failed",
                        "message": "missing credit evidence",
                    },
                    ensure_ascii=False,
                )
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    events = AdaptiveDataAdapter().load_traces(traces_path)
    summary = EmbeddedErrorAnalyzer().summarize_traces(events)

    assert events[0].agent == "risk_analyst"
    assert events[0].tool == "read_credit_profile"
    assert summary["failed_agents"] == ["risk_analyst"]
    assert summary["failed_tools"] == ["read_credit_profile"]


def test_artifact_rule_tree_parses_prompt_skill_tool_and_workflow_nodes(tmp_path):
    _write_host_project(tmp_path)
    config = EmbeddedConfig.from_dict({"project": {"root": str(tmp_path), "name": "demo"}})
    registry = ProjectScanner(config).scan()

    tree = ArtifactRuleTree.from_registry(registry)

    node_ids = [node.id for node in tree.nodes]
    assert "prompt:prompts/planner_prompt.md:line-1" in node_ids
    assert "skill:skills/worker.SKILL.md:heading-risk-analyst-skill" in node_ids
    assert "tool_policy:config/tool_policy.yaml:key-tools" in node_ids
    assert "workflow:config/workflow.yaml:key-agents" in node_ids


def test_artifact_rule_tree_ignores_existing_slo_patch_blocks(tmp_path):
    _write_host_project(tmp_path)
    (tmp_path / "prompts" / "planner_prompt.md").write_text(
        "# Planner Prompt\nPlan the task.\n\n"
        "# SLO AUTO-OPTIMIZATION PATCH\n"
        "- Target node: prompt:prompts/planner_prompt.md:heading-slo-auto-optimization-patch\n"
        "- Required change: old patch\n"
        "# END SLO AUTO-OPTIMIZATION PATCH\n",
        encoding="utf-8",
    )
    config = EmbeddedConfig.from_dict({"project": {"root": str(tmp_path), "name": "demo"}})
    tree = ArtifactRuleTree.from_registry(ProjectScanner(config).scan())

    assert not any("heading-slo-auto-optimization-patch" in node.id for node in tree.nodes)


def test_artifact_rule_tree_prefers_matching_node_for_error_pattern(tmp_path):
    _write_host_project(tmp_path)
    config = EmbeddedConfig.from_dict({"project": {"root": str(tmp_path), "name": "demo"}})
    tree = ArtifactRuleTree.from_registry(ProjectScanner(config).scan())
    pattern = EmbeddedErrorAnalyzer().analyze(
        [
            EmbeddedErrorAnalyzer.signal_from_dict(
                {
                    "case_id": "case-1",
                    "message": "compliance reviewer gate failed because credit evidence and reject reasons were missing",
                    "source": "human",
                }
            )
        ]
    )[0]

    node = tree.best_node_for_pattern(pattern)

    assert node is not None
    assert node.kind in {ArtifactKind.WORKFLOW, ArtifactKind.SKILL, ArtifactKind.EVAL_TEMPLATE}
    assert "review" in node.section or "checklist" in node.section or "risk" in node.section


def test_embedded_error_analyzer_builds_taxonomy_and_fingerprint():
    signals = [
        {
            "case_id": "case-1",
            "message": "risk workflow missed compliance reviewer gate and risk_analyst lacks credit evidence",
            "source": "human",
        },
        {
            "case_id": "case-2",
            "message": "compliance reviewer approved cash-loan decision without blacklist evidence",
            "source": "judge",
        },
    ]
    errors = [EmbeddedErrorAnalyzer.signal_from_dict(item) for item in signals]

    patterns = EmbeddedErrorAnalyzer().analyze(errors)

    assert patterns
    assert patterns[0].taxonomy in {"workflow_gap", "evidence_gap", "review_gap"}
    assert "::" in patterns[0].fingerprint
    assert patterns[0].frequency >= 1


def test_embedded_error_analyzer_fuses_trace_events_into_patterns():
    signal = EmbeddedErrorAnalyzer.signal_from_dict(
        {"case_id": "case-1", "message": "answer failed", "source": "human"}
    )
    traces = AdaptiveDataAdapter().load_traces(
        _write_jsonl_for_test(
            [
                {
                    "case_id": "case-1",
                    "agent": "risk_analyst",
                    "event_type": "tool_call",
                    "tool": "read_credit_profile",
                    "status": "failed",
                    "message": "read_credit_profile missing credit evidence",
                }
            ]
        )
    )

    badcases = EmbeddedErrorAnalyzer().from_signals(
        [ErrorSignal(case_id=signal.case_id, message=signal.message, source=signal.source)],
        traces=traces,
    )
    patterns = EmbeddedErrorAnalyzer().analyze(badcases)

    assert patterns[0].taxonomy in {"evidence_gap", "tool_policy_gap"}
    assert ArtifactKind.TOOL_POLICY in patterns[0].target_kinds
    assert patterns[0].trace_summary["failed_tools"] == ["read_credit_profile"]


def test_embedded_reflector_fallback_generates_verified_textgradient_delta(tmp_path):
    _write_host_project(tmp_path)
    config = EmbeddedConfig.from_dict({"project": {"root": str(tmp_path), "name": "demo"}})
    tree = ArtifactRuleTree.from_registry(ProjectScanner(config).scan())
    pattern = EmbeddedErrorAnalyzer().analyze(
        [
            EmbeddedErrorAnalyzer.signal_from_dict(
                {
                    "case_id": "case-1",
                    "message": "risk_analyst skill lacks credit evidence rules and tool policy skipped read_credit_profile",
                    "source": "human",
                }
            )
        ]
    )[0]

    result = EmbeddedReflector(llm_provider=None).reflect([pattern], tree, memory_prompt="")

    assert result.gradients
    assert result.deltas
    assert all(delta.verification_notes == "accepted" for delta in result.deltas)
    assert not any("whole prompt" in delta.delta_content.lower() for delta in result.deltas)
    assert all(delta.target_node_id for delta in result.deltas)


def test_patch_applier_inserts_patch_after_target_node_not_file_end(tmp_path):
    _write_host_project(tmp_path)
    config = EmbeddedConfig.from_dict({"project": {"root": str(tmp_path), "name": "demo"}})
    tree = ArtifactRuleTree.from_registry(ProjectScanner(config).scan())
    node = tree.get_node("skill:skills/worker.SKILL.md:heading-risk-analyst-skill")

    patched = PatchApplier().apply_node_patch(
        original=(tmp_path / "skills" / "worker.SKILL.md").read_text(encoding="utf-8"),
        node=node,
        patch_text="# SLO AUTO-OPTIMIZATION PATCH\n- node-aware patch\n# END SLO AUTO-OPTIMIZATION PATCH",
    )

    assert "# Risk Analyst Skill\n# SLO AUTO-OPTIMIZATION PATCH" in patched
    assert patched.index("# SLO AUTO-OPTIMIZATION PATCH") < patched.index("Review cash-loan")


def test_patch_applier_comments_code_like_artifacts(tmp_path):
    (tmp_path / "run_agent.py").write_text("print('hello')\n", encoding="utf-8")
    source = "print('hello')\n"
    config = EmbeddedConfig.from_dict({"project": {"root": str(tmp_path), "name": "demo"}})
    node = ArtifactRuleTree.from_registry(ProjectScanner(config).scan()).get_node("workflow:run_agent.py:body")

    patched = PatchApplier().apply_node_patch(
        original=source,
        node=node,
        patch_text="# SLO AUTO-OPTIMIZATION PATCH\n- observed error\n# END SLO AUTO-OPTIMIZATION PATCH",
    )

    assert "# SLO AUTO-OPTIMIZATION PATCH" in patched
    assert "observed error" in patched
    assert "print('hello')" in patched


def test_patch_applier_replaces_existing_patch_block(tmp_path):
    original = (
        "# Title\n"
        "# SLO AUTO-OPTIMIZATION PATCH\n"
        "- old patch\n"
        "# END SLO AUTO-OPTIMIZATION PATCH\n"
        "body\n"
    )
    patched = PatchApplier().apply_node_patch(
        original=original,
        node=None,
        patch_text="# SLO AUTO-OPTIMIZATION PATCH\n- new patch\n# END SLO AUTO-OPTIMIZATION PATCH",
    )

    assert patched.count("SLO AUTO-OPTIMIZATION PATCH") == 2
    assert "old patch" not in patched
    assert "new patch" in patched


def test_optimizer_agent_keeps_single_patch_block_per_artifact(tmp_path):
    _write_host_project(tmp_path)
    config = EmbeddedConfig.from_dict(
        {
            "project": {"root": str(tmp_path), "name": "demo"},
            "runner": {
                "command": f"{sys.executable} run_agent.py --input {{input_file}} --output {{output_file}}"
            },
            "data": {
                "cases": "data/cases.jsonl",
                "error_signals": "data/errors.jsonl",
                "traces": "data/traces.jsonl",
            },
            "artifacts": {"auto_discover": True},
        }
    )
    # prime trace file so optimizer has the stronger attribution path
    (tmp_path / "data" / "traces.jsonl").write_text(
        json.dumps(
            {
                "case_id": "case-1",
                "agent": "risk_analyst",
                "event_type": "tool_call",
                "tool": "read_credit_profile",
                "status": "failed",
                "message": "missing credit evidence",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    agent = OptimizerAgent(config, registry=ProjectScanner(config).scan())
    agent.auto()
    agent.auto()

    planner_prompt = (tmp_path / "prompts" / "planner_prompt.md").read_text(encoding="utf-8")
    assert planner_prompt.count("SLO AUTO-OPTIMIZATION PATCH") == 2


def test_heuristic_evaluator_scores_outputs_against_error_signals():
    signals = [
        EmbeddedErrorAnalyzer.signal_from_dict(
            {"case_id": "case-1", "message": "missing compliance reviewer gate and risk evidence", "source": "human"}
        )
    ]
    evaluator = HeuristicEvaluator()

    weak = evaluator.evaluate(outputs=[{"decision": "draft approval without reviewer gate"}], badcases=signals)
    strong = evaluator.evaluate(outputs=[{"decision": "compliance reviewer gate passed with risk evidence"}], badcases=signals)

    assert weak.score < strong.score
    assert weak.failure_count > strong.failure_count


def test_optimizer_agent_modifies_three_artifact_types_after_sandbox_validation(tmp_path):
    _write_host_project(tmp_path)
    config = EmbeddedConfig.from_dict(
        {
            "project": {"root": str(tmp_path), "name": "demo"},
            "runner": {
                "command": f"{sys.executable} run_agent.py --input {{input_file}} --output {{output_file}}"
            },
            "data": {"cases": "data/cases.jsonl", "error_signals": "data/errors.jsonl"},
            "artifacts": {"auto_discover": True},
            "safety": {"mode": "auto_with_rollback"},
        }
    )
    registry = ProjectScanner(config).scan()
    safety = SafetyController(config)

    report = OptimizerAgent(config, registry=registry, safety=safety).auto()

    assert report.status == "applied"
    assert report.modified_artifact_count >= 4
    assert report.taxonomy_summary
    assert report.gradients_generated > 0
    assert report.deltas_verified > 0
    assert report.evaluation_score >= 0.0
    assert "evaluation" in report.report_details
    assert report.touched_artifacts
    assert "SLO AUTO-OPTIMIZATION PATCH" in (tmp_path / "prompts" / "planner_prompt.md").read_text(
        encoding="utf-8"
    )
    assert "SLO AUTO-OPTIMIZATION PATCH" in (tmp_path / "skills" / "worker.SKILL.md").read_text(
        encoding="utf-8"
    )
    assert "SLO AUTO-OPTIMIZATION PATCH" in (tmp_path / "config" / "tool_policy.yaml").read_text(
        encoding="utf-8"
    )
    assert report.rollback_id

    safety.rollback(report.rollback_id)
    assert "SLO AUTO-OPTIMIZATION PATCH" not in (tmp_path / "prompts" / "planner_prompt.md").read_text(
        encoding="utf-8"
    )


def test_optimizer_agent_report_includes_trace_attribution(tmp_path):
    _write_host_project(tmp_path)
    (tmp_path / "data" / "traces.jsonl").write_text(
        json.dumps(
            {
                "case_id": "case-1",
                "agent": "risk_analyst",
                "event_type": "tool_call",
                "tool": "read_credit_profile",
                "status": "failed",
                "message": "read_credit_profile missing credit evidence before compliance reviewer handoff",
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    config = EmbeddedConfig.from_dict(
        {
            "project": {"root": str(tmp_path), "name": "demo"},
            "runner": {
                "command": f"{sys.executable} run_agent.py --input {{input_file}} --output {{output_file}}"
            },
            "data": {
                "cases": "data/cases.jsonl",
                "error_signals": "data/errors.jsonl",
                "traces": "data/traces.jsonl",
            },
            "artifacts": {"auto_discover": True},
        }
    )

    report = OptimizerAgent(config, registry=ProjectScanner(config).scan()).auto()

    assert report.status == "applied"
    assert report.trace_summary["failed_agents"] == ["risk_analyst"]
    assert report.trace_summary["failed_tools"] == ["read_credit_profile"]
    assert any(pattern["trace_summary"]["failed_tools"] == ["read_credit_profile"] for pattern in report.report_details["patterns"])


def test_optimizer_agent_merges_multiple_deltas_per_artifact(tmp_path):
    _write_host_project(tmp_path)
    config = EmbeddedConfig.from_dict(
        {
            "project": {"root": str(tmp_path), "name": "demo"},
            "runner": {
                "command": f"{sys.executable} run_agent.py --input {{input_file}} --output {{output_file}}"
            },
            "data": {"cases": "data/cases.jsonl", "error_signals": "data/errors.jsonl"},
            "artifacts": {"auto_discover": True},
        }
    )
    agent = OptimizerAgent(config, registry=ProjectScanner(config).scan())

    candidates = agent.generate_candidates(
        [
            EmbeddedErrorAnalyzer.signal_from_dict(
                {
                    "case_id": "case-1",
                    "message": "risk workflow compliance reviewer gate and credit evidence gap should be fixed",
                    "source": "human",
                }
            )
        ]
    )

    assert candidates
    assert any(candidate.target_node_id for candidate in candidates)
    assert len({candidate.artifact.relative_path for candidate in candidates}) == len(candidates)


def test_failed_validation_does_not_modify_host_project(tmp_path):
    _write_host_project(tmp_path)
    config = EmbeddedConfig.from_dict(
        {
            "project": {"root": str(tmp_path), "name": "demo"},
            "runner": {"command": "python missing_runner.py --input {input_file} --output {output_file}"},
            "data": {"cases": "data/cases.jsonl", "error_signals": "data/errors.jsonl"},
            "artifacts": {"auto_discover": True},
        }
    )
    original = (tmp_path / "skills" / "worker.SKILL.md").read_text(encoding="utf-8")

    report = OptimizerAgent(config, registry=ProjectScanner(config).scan()).auto()

    assert report.status == "validation_failed"
    assert (tmp_path / "skills" / "worker.SKILL.md").read_text(encoding="utf-8") == original


def test_evaluation_gate_blocks_writeback_when_score_below_threshold(tmp_path):
    _write_host_project(tmp_path)
    config = EmbeddedConfig.from_dict(
        {
            "project": {"root": str(tmp_path), "name": "demo"},
            "runner": {
                "command": f"{sys.executable} run_agent.py --input {{input_file}} --output {{output_file}}"
            },
            "data": {"cases": "data/cases.jsonl", "error_signals": "data/errors.jsonl"},
            "artifacts": {"auto_discover": True},
            "safety": {"mode": "auto_with_rollback", "min_evaluation_score": 1.0},
        }
    )
    original = (tmp_path / "prompts" / "planner_prompt.md").read_text(encoding="utf-8")

    report = OptimizerAgent(config, registry=ProjectScanner(config).scan()).auto()

    assert report.status == "evaluation_failed"
    assert report.evaluation_score < 1.0
    assert (tmp_path / "prompts" / "planner_prompt.md").read_text(encoding="utf-8") == original


def test_default_evaluation_threshold_does_not_block(tmp_path):
    _write_host_project(tmp_path)
    config = EmbeddedConfig.from_dict(
        {
            "project": {"root": str(tmp_path), "name": "demo"},
            "runner": {
                "command": f"{sys.executable} run_agent.py --input {{input_file}} --output {{output_file}}"
            },
            "data": {"cases": "data/cases.jsonl", "error_signals": "data/errors.jsonl"},
            "artifacts": {"auto_discover": True},
            "safety": {"mode": "auto_with_rollback"},
        }
    )

    report = OptimizerAgent(config, registry=ProjectScanner(config).scan()).auto()

    assert report.status == "applied"
    assert report.evaluation_passed is True
    assert report.publish_passed is True


def test_dry_run_validates_without_writeback(tmp_path):
    _write_host_project(tmp_path)
    config = EmbeddedConfig.from_dict(
        {
            "project": {"root": str(tmp_path), "name": "demo"},
            "runner": {
                "command": f"{sys.executable} run_agent.py --input {{input_file}} --output {{output_file}}"
            },
            "data": {"cases": "data/cases.jsonl", "error_signals": "data/errors.jsonl"},
            "artifacts": {"auto_discover": True},
            "safety": {"mode": "dry_run"},
        }
    )
    original = (tmp_path / "prompts" / "planner_prompt.md").read_text(encoding="utf-8")

    report = OptimizerAgent(config, registry=ProjectScanner(config).scan()).auto()

    assert report.status == "validated"
    assert report.candidate_count > 0
    assert report.candidate_previews
    assert "SLO AUTO-OPTIMIZATION PATCH" in report.candidate_previews[0]["patch_text"]
    assert report.modified_artifact_count == 0
    assert report.publish_passed is False
    assert "dry_run" in report.publish_block_reason
    assert (tmp_path / "prompts" / "planner_prompt.md").read_text(encoding="utf-8") == original


def test_optimizer_agent_uses_provided_outputs_without_runner_for_dry_run(tmp_path):
    _write_host_project(tmp_path)
    (tmp_path / "data" / "outputs.jsonl").write_text(
        json.dumps({"id": "case-1", "decision": "draft approval without risk evidence or compliance reviewer gate"}, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    config = EmbeddedConfig.from_dict(
        {
            "project": {"root": str(tmp_path), "name": "demo"},
            "data": {
                "cases": "data/cases.jsonl",
                "outputs": "data/outputs.jsonl",
                "error_signals": "data/errors.jsonl",
            },
            "artifacts": {"auto_discover": True},
            "safety": {"mode": "dry_run"},
        }
    )
    original = (tmp_path / "prompts" / "planner_prompt.md").read_text(encoding="utf-8")

    report = OptimizerAgent(config, registry=ProjectScanner(config).scan()).auto()

    assert report.status == "validated"
    assert report.candidate_count > 0
    assert report.validation_returncode == 0
    assert report.publish_passed is False
    assert "data.outputs" in report.publish_block_reason
    assert report.report_details["input_mode"] == "outputs"
    assert (tmp_path / "prompts" / "planner_prompt.md").read_text(encoding="utf-8") == original


def test_optimizer_agent_rejects_outputs_only_auto_writeback(tmp_path):
    _write_host_project(tmp_path)
    (tmp_path / "data" / "outputs.jsonl").write_text(
        json.dumps({"id": "case-1", "decision": "draft approval without compliance reviewer gate"}, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    config = EmbeddedConfig.from_dict(
        {
            "project": {"root": str(tmp_path), "name": "demo"},
            "data": {"outputs": "data/outputs.jsonl", "error_signals": "data/errors.jsonl"},
            "artifacts": {"auto_discover": True},
            "safety": {"mode": "auto_with_rollback"},
        }
    )

    report = OptimizerAgent(config, registry=ProjectScanner(config).scan()).auto()

    assert report.status == "configuration_failed"
    assert report.publish_block_reason == "outputs-only mode cannot auto write back"


def test_optimizer_agent_rejects_invalid_safety_mode_without_writeback(tmp_path):
    _write_host_project(tmp_path)
    config = EmbeddedConfig.from_dict(
        {
            "project": {"root": str(tmp_path), "name": "demo"},
            "runner": {
                "command": f"{sys.executable} run_agent.py --input {{input_file}} --output {{output_file}}"
            },
            "data": {"cases": "data/cases.jsonl", "error_signals": "data/errors.jsonl"},
            "artifacts": {"auto_discover": True},
            "safety": {"mode": "dryrun"},
        }
    )
    original = (tmp_path / "prompts" / "planner_prompt.md").read_text(encoding="utf-8")

    report = OptimizerAgent(config, registry=ProjectScanner(config).scan()).auto()

    assert report.status == "configuration_failed"
    assert report.publish_passed is False
    assert report.publish_block_reason == "invalid safety.mode"
    assert (tmp_path / "prompts" / "planner_prompt.md").read_text(encoding="utf-8") == original


def test_safety_controller_public_render_candidate_matches_node_patch(tmp_path):
    _write_host_project(tmp_path)
    config = EmbeddedConfig.from_dict(
        {
            "project": {"root": str(tmp_path), "name": "demo"},
            "artifacts": {"auto_discover": True},
        }
    )
    registry = ProjectScanner(config).scan()
    artifact = next(artifact for artifact in registry.artifacts if artifact.relative_path == "prompts/planner_prompt.md")
    node = next(node for node in ArtifactRuleTree.from_registry(registry).nodes if node.artifact_id == artifact.artifact_id)
    patch_text = "<!-- SLO AUTO-OPTIMIZATION PATCH: reviewer_gate -->\nRequire compliance reviewer gate.\n<!-- END SLO AUTO-OPTIMIZATION PATCH -->"
    candidate = Candidate(
        artifact=artifact,
        reason="preview before apply",
        patch_text=patch_text,
        target_node_id=node.id,
        target_start_line=node.start_line,
        target_end_line=node.end_line,
    )

    original = artifact.read_text()
    rendered = SafetyController(config).render_candidate(candidate, original)

    assert patch_text in rendered
    assert rendered == PatchApplier().apply_node_patch(original, node=node, patch_text=patch_text)
    assert artifact.read_text() == original


def test_optimizer_agent_uses_embedded_adapters_for_runner_evaluator_and_writer(tmp_path):
    _write_host_project(tmp_path)
    calls = {"runner": 0, "evaluator": 0, "writer": 0}

    class FakeRunner:
        def __init__(self, outputs):
            self.outputs = outputs

        def run(self):
            calls["runner"] += 1
            return RunnerResult(returncode=0, outputs=self.outputs)

    class FakeEvaluator:
        def evaluate(self, outputs, badcases):
            calls["evaluator"] += 1
            return HeuristicEvaluator().evaluate(outputs, badcases)

    class FakeWriter:
        def render(self, candidate, original, node=None):
            calls["writer"] += 1
            return PatchApplier().apply_node_patch(
                original,
                node=node,
                patch_text=candidate.patch_text + "\n- Written by custom adapter",
            )

    def runner_factory(config, project_root):
        return FakeRunner(outputs=[{"decision": "risk workflow compliance reviewer gate with evidence"}])

    config = EmbeddedConfig.from_dict(
        {
            "project": {"root": str(tmp_path), "name": "demo"},
            "data": {"cases": "data/cases.jsonl", "error_signals": "data/errors.jsonl"},
            "artifacts": {"auto_discover": True},
        }
    )

    report = OptimizerAgent(
        config,
        adapters=EmbeddedAdapters(
            runner_factory=runner_factory,
            evaluator=FakeEvaluator(),
            artifact_writer=FakeWriter(),
        ),
    ).auto()

    assert report.status == "applied"
    assert calls["runner"] >= 2
    assert calls["evaluator"] >= 2
    assert calls["writer"] > 0
    assert "Written by custom adapter" in (tmp_path / "prompts" / "planner_prompt.md").read_text(encoding="utf-8")


def test_cli_loads_embedded_adapters_from_config(tmp_path):
    _write_host_project(tmp_path)
    (tmp_path / "host_plugin.py").write_text(
        "\n".join(
            [
                "from selfloop import EmbeddedAdapters",
                "from selfloop.foundation.models import RunnerResult",
                "",
                "class PluginRunner:",
                "    def run(self):",
                "        return RunnerResult(returncode=0, stdout='plugin-runner', outputs=[{'decision': 'risk reviewer evidence workflow'}])",
                "",
                "def runner_factory(config, project_root):",
                "    return PluginRunner()",
                "",
                "def get_adapters(config):",
                "    return EmbeddedAdapters(runner_factory=runner_factory)",
            ]
        ),
        encoding="utf-8",
    )
    config_path = tmp_path / "slo.yaml"
    config_path.write_text(
        "\n".join(
            [
                "project:",
                "  root: .",
                "  name: demo",
                "data:",
                "  cases: data/cases.jsonl",
                "  error_signals: data/errors.jsonl",
                "adapters:",
                "  path: host_plugin:get_adapters",
            ]
        ),
        encoding="utf-8",
    )

    result = subprocess.run(
        [sys.executable, "-m", "selfloop.cli", "run", "--config", str(config_path)],
        cwd=str(tmp_path),
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0
    data = json.loads(result.stdout)
    assert data["stdout"] == "plugin-runner"
    assert data["outputs"] == [{"decision": "risk reviewer evidence workflow"}]


def test_markdown_grep_memory_backend_limits_and_searches_lessons(tmp_path):
    memory_dir = tmp_path / "memory"
    memory = MarkdownGrepMemoryBackend(memory_dir=memory_dir, max_docs=3)

    memory.write_lesson("alpha", "Risk plans should require credit evidence.")
    memory.write_lesson("beta", "Risk analysts should call read_credit_profile before deciding.")
    memory.write_lesson("gamma", "Compliance reviewers must reject missing evidence.")
    memory.write_lesson("delta", "Tool policy should ban unrelated web calls.")

    assert len(list(memory_dir.glob("*.md"))) == 3
    results = memory.search("Compliance evidence")
    assert results
    assert any("reviewer" in result.content.lower() for result in results)


def test_slo_cli_can_scan_project(tmp_path):
    _write_host_project(tmp_path)
    config_path = tmp_path / "slo.yaml"
    config_path.write_text(
        "\n".join(
            [
                "project:",
                "  root: .",
                "  name: demo",
                "artifacts:",
                "  auto_discover: true",
            ]
        ),
        encoding="utf-8",
    )

    result = subprocess.run(
        [sys.executable, "-m", "selfloop.cli", "scan", "--config", str(config_path)],
        cwd=str(tmp_path),
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0
    data = json.loads(result.stdout)
    assert data["artifact_count"] >= 5


def test_slo_cli_doctor_reports_adapter_and_trace_state(tmp_path):
    _write_host_project(tmp_path)
    (tmp_path / "data" / "traces.jsonl").write_text(
        json.dumps({"case_id": "case-1", "agent": "risk_analyst", "tool": "read_credit_profile", "status": "failed"}, ensure_ascii=False)
        + "\n",
        encoding="utf-8",
    )
    config_path = tmp_path / "slo.yaml"
    config_path.write_text(
        "\n".join(
            [
                "project:",
                "  root: .",
                "  name: demo",
                "data:",
                "  cases: data/cases.jsonl",
                "  error_signals: data/errors.jsonl",
                "  traces: data/traces.jsonl",
                "adapters:",
                "  path: host_plugin:get_adapters",
            ]
        ),
        encoding="utf-8",
    )
    (tmp_path / "host_plugin.py").write_text(
        "\n".join(
            [
                "from selfloop import EmbeddedAdapters",
                "def get_adapters(config):",
                "    return EmbeddedAdapters()",
            ]
        ),
        encoding="utf-8",
    )

    result = subprocess.run(
        [sys.executable, "-m", "selfloop.cli", "doctor", "--config", str(config_path)],
        cwd=str(tmp_path),
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0
    data = json.loads(result.stdout)
    assert data["config"]["traces_path"] == "data/traces.jsonl"
    assert data["adapters"]["scanner"] is False
    assert data["trace_enabled"] is True
    assert data["runner_command_enabled"] is False
    assert data["runner_factory_enabled"] is False
    assert data["runner_enabled"] is False
    assert [warning["code"] for warning in data["warnings"]] == ["runner_missing"]
    assert data["ok"] is False


def test_slo_cli_doctor_reports_configuration_warnings(tmp_path):
    _write_host_project(tmp_path)
    config_path = tmp_path / "slo.yaml"
    config_path.write_text(
        "\n".join(
            [
                "project:",
                "  root: .",
                "  name: demo",
                "runner:",
                f"  command: \"{sys.executable} run_agent.py --input {{input_file}} --output {{output_file}}\"",
                "safety:",
                "  mode: dryrun",
                "data:",
                "  cases: data/missing_cases.jsonl",
                "  error_signals: data/missing_errors.jsonl",
                "  traces: data/missing_traces.jsonl",
                "artifacts:",
                "  auto_discover: false",
                "  marked:",
                "    docs/missing_contract.txt: skill",
                "    prompts/planner_prompt.md: not_a_kind",
            ]
        ),
        encoding="utf-8",
    )

    result = subprocess.run(
        [sys.executable, "-m", "selfloop.cli", "doctor", "--config", str(config_path)],
        cwd=str(tmp_path),
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0
    data = json.loads(result.stdout)
    codes = {warning["code"] for warning in data["warnings"]}
    assert data["ok"] is False
    assert "cases_missing" in codes
    assert "error_signals_missing" in codes
    assert "traces_missing" in codes
    assert "marked_path_missing" in codes
    assert "marked_kind_invalid" in codes
    assert "no_artifacts" in codes
    assert "safety_mode_invalid" in codes


def test_slo_cli_doctor_ok_for_complete_minimal_config(tmp_path):
    _write_host_project(tmp_path)
    config_path = tmp_path / "slo.yaml"
    config_path.write_text(
        "\n".join(
            [
                "project:",
                "  root: .",
                "  name: demo",
                "runner:",
                f"  command: \"{sys.executable} run_agent.py --input {{input_file}} --output {{output_file}}\"",
                "data:",
                "  cases: data/cases.jsonl",
                "  error_signals: data/errors.jsonl",
                "artifacts:",
                "  auto_discover: true",
            ]
        ),
        encoding="utf-8",
    )

    result = subprocess.run(
        [sys.executable, "-m", "selfloop.cli", "doctor", "--config", str(config_path)],
        cwd=str(tmp_path),
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0
    data = json.loads(result.stdout)
    assert data["ok"] is True
    assert data["warnings"] == []


def test_slo_cli_doctor_accepts_outputs_without_runner(tmp_path):
    _write_host_project(tmp_path)
    (tmp_path / "data" / "outputs.jsonl").write_text(
        json.dumps({"id": "case-1", "decision": "provided risk decision"}, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    config_path = tmp_path / "slo.yaml"
    config_path.write_text(
        "\n".join(
            [
                "project:",
                "  root: .",
                "  name: demo",
                "data:",
                "  outputs: data/outputs.jsonl",
                "  error_signals: data/errors.jsonl",
                "artifacts:",
                "  auto_discover: true",
                "safety:",
                "  mode: dry_run",
            ]
        ),
        encoding="utf-8",
    )

    result = subprocess.run(
        [sys.executable, "-m", "selfloop.cli", "doctor", "--strict", "--config", str(config_path)],
        cwd=str(tmp_path),
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0
    data = json.loads(result.stdout)
    assert data["ok"] is True
    assert data["config"]["outputs_path"] == "data/outputs.jsonl"
    assert data["outputs_enabled"] is True
    assert data["runner_enabled"] is False


def test_slo_cli_doctor_strict_fails_on_warnings_and_passes_when_ok(tmp_path):
    _write_host_project(tmp_path)
    bad_config = tmp_path / "bad-slo.yaml"
    bad_config.write_text(
        "\n".join(
            [
                "project:",
                "  root: .",
                "  name: demo",
                "artifacts:",
                "  auto_discover: false",
            ]
        ),
        encoding="utf-8",
    )
    good_config = tmp_path / "good-slo.yaml"
    good_config.write_text(
        "\n".join(
            [
                "project:",
                "  root: .",
                "  name: demo",
                "runner:",
                f"  command: \"{sys.executable} run_agent.py --input {{input_file}} --output {{output_file}}\"",
                "data:",
                "  cases: data/cases.jsonl",
                "  error_signals: data/errors.jsonl",
                "artifacts:",
                "  auto_discover: true",
            ]
        ),
        encoding="utf-8",
    )

    bad = subprocess.run(
        [sys.executable, "-m", "selfloop.cli", "doctor", "--strict", "--config", str(bad_config)],
        cwd=str(tmp_path),
        text=True,
        capture_output=True,
        check=False,
    )
    good = subprocess.run(
        [sys.executable, "-m", "selfloop.cli", "doctor", "--strict", "--config", str(good_config)],
        cwd=str(tmp_path),
        text=True,
        capture_output=True,
        check=False,
    )

    assert bad.returncode == 1
    assert json.loads(bad.stdout)["ok"] is False
    assert good.returncode == 0
    assert json.loads(good.stdout)["ok"] is True


def test_slo_cli_auto_rejects_invalid_safety_mode_without_writeback(tmp_path):
    _write_host_project(tmp_path)
    config_path = tmp_path / "slo.yaml"
    config_path.write_text(
        "\n".join(
            [
                "project:",
                "  root: .",
                "  name: demo",
                "runner:",
                f"  command: \"{sys.executable} run_agent.py --input {{input_file}} --output {{output_file}}\"",
                "data:",
                "  cases: data/cases.jsonl",
                "  error_signals: data/errors.jsonl",
                "artifacts:",
                "  auto_discover: true",
                "safety:",
                "  mode: dryrun",
            ]
        ),
        encoding="utf-8",
    )
    original = (tmp_path / "prompts" / "planner_prompt.md").read_text(encoding="utf-8")

    result = subprocess.run(
        [sys.executable, "-m", "selfloop.cli", "auto", "--config", str(config_path)],
        cwd=str(tmp_path),
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 1
    data = json.loads(result.stdout)
    assert data["code"] == "safety_mode_invalid"
    assert data["mode"] == "dryrun"
    assert (tmp_path / "prompts" / "planner_prompt.md").read_text(encoding="utf-8") == original


def test_slo_cli_persists_auto_run_history(tmp_path):
    _write_host_project(tmp_path)
    config_path = tmp_path / "slo.yaml"
    config_path.write_text(
        "\n".join(
            [
                "project:",
                "  root: .",
                "  name: demo",
                "runner:",
                f"  command: \"{sys.executable} run_agent.py --input {{input_file}} --output {{output_file}}\"",
                "data:",
                "  cases: data/cases.jsonl",
                "  error_signals: data/errors.jsonl",
                "artifacts:",
                "  auto_discover: true",
            ]
        ),
        encoding="utf-8",
    )

    auto_result = subprocess.run(
        [sys.executable, "-m", "selfloop.cli", "auto", "--config", str(config_path)],
        cwd=str(tmp_path),
        text=True,
        capture_output=True,
        check=False,
    )

    assert auto_result.returncode == 0
    auto_report = json.loads(auto_result.stdout)
    run_id = auto_report["run_id"]
    assert run_id

    history_result = subprocess.run(
        [sys.executable, "-m", "selfloop.cli", "history", "--config", str(config_path)],
        cwd=str(tmp_path),
        text=True,
        capture_output=True,
        check=False,
    )
    assert history_result.returncode == 0
    history = json.loads(history_result.stdout)
    assert history["runs"][0]["run_id"] == run_id

    show_result = subprocess.run(
        [sys.executable, "-m", "selfloop.cli", "show-run", run_id, "--config", str(config_path)],
        cwd=str(tmp_path),
        text=True,
        capture_output=True,
        check=False,
    )
    assert show_result.returncode == 0
    shown = json.loads(show_result.stdout)
    assert shown["run_id"] == run_id
    assert shown["status"] == auto_report["status"]


def test_slo_cli_dry_run_returns_success_and_history(tmp_path):
    _write_host_project(tmp_path)
    config_path = tmp_path / "slo.yaml"
    config_path.write_text(
        "\n".join(
            [
                "project:",
                "  root: .",
                "  name: demo",
                "runner:",
                f"  command: \"{sys.executable} run_agent.py --input {{input_file}} --output {{output_file}}\"",
                "data:",
                "  cases: data/cases.jsonl",
                "  error_signals: data/errors.jsonl",
                "artifacts:",
                "  auto_discover: true",
                "safety:",
                "  mode: dry_run",
            ]
        ),
        encoding="utf-8",
    )
    original = (tmp_path / "skills" / "worker.SKILL.md").read_text(encoding="utf-8")

    result = subprocess.run(
        [sys.executable, "-m", "selfloop.cli", "auto", "--config", str(config_path)],
        cwd=str(tmp_path),
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0
    report = json.loads(result.stdout)
    assert report["status"] == "validated"
    assert report["run_id"]
    assert report["candidate_previews"]
    assert (tmp_path / "skills" / "worker.SKILL.md").read_text(encoding="utf-8") == original


def test_slo_cli_outputs_only_auto_can_generate_candidates_but_not_apply(tmp_path):
    _write_host_project(tmp_path)
    (tmp_path / "data" / "outputs.jsonl").write_text(
        json.dumps({"id": "case-1", "decision": "draft approval without risk evidence or compliance reviewer gate"}, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    config_path = tmp_path / "slo.yaml"
    config_path.write_text(
        "\n".join(
            [
                "project:",
                "  root: .",
                "  name: demo",
                "data:",
                "  outputs: data/outputs.jsonl",
                "  error_signals: data/errors.jsonl",
                "artifacts:",
                "  auto_discover: true",
                "safety:",
                "  mode: dry_run",
            ]
        ),
        encoding="utf-8",
    )
    original = (tmp_path / "prompts" / "planner_prompt.md").read_text(encoding="utf-8")

    auto = subprocess.run(
        [sys.executable, "-m", "selfloop.cli", "auto", "--config", str(config_path)],
        cwd=str(tmp_path),
        text=True,
        capture_output=True,
        check=False,
    )
    assert auto.returncode == 0
    report = json.loads(auto.stdout)
    run_id = report["run_id"]
    assert report["status"] == "validated"
    assert report["candidate_previews"]
    assert (tmp_path / "prompts" / "planner_prompt.md").read_text(encoding="utf-8") == original

    apply = subprocess.run(
        [sys.executable, "-m", "selfloop.cli", "apply-run", run_id, "--config", str(config_path)],
        cwd=str(tmp_path),
        text=True,
        capture_output=True,
        check=False,
    )
    assert apply.returncode == 1
    assert json.loads(apply.stdout)["code"] == "outputs_only_requires_review"
    assert (tmp_path / "prompts" / "planner_prompt.md").read_text(encoding="utf-8") == original


def test_slo_cli_apply_run_publishes_reviewed_candidates(tmp_path):
    _write_host_project(tmp_path)
    config_path = tmp_path / "slo.yaml"
    config_path.write_text(
        "\n".join(
            [
                "project:",
                "  root: .",
                "  name: demo",
                "runner:",
                f"  command: \"{sys.executable} run_agent.py --input {{input_file}} --output {{output_file}}\"",
                "data:",
                "  cases: data/cases.jsonl",
                "  error_signals: data/errors.jsonl",
                "artifacts:",
                "  auto_discover: true",
                "safety:",
                "  mode: dry_run",
            ]
        ),
        encoding="utf-8",
    )
    original = (tmp_path / "prompts" / "planner_prompt.md").read_text(encoding="utf-8")

    dry_run = subprocess.run(
        [sys.executable, "-m", "selfloop.cli", "auto", "--config", str(config_path)],
        cwd=str(tmp_path),
        text=True,
        capture_output=True,
        check=False,
    )
    assert dry_run.returncode == 0
    run_id = json.loads(dry_run.stdout)["run_id"]
    assert (tmp_path / "prompts" / "planner_prompt.md").read_text(encoding="utf-8") == original

    applied = subprocess.run(
        [sys.executable, "-m", "selfloop.cli", "apply-run", run_id, "--config", str(config_path)],
        cwd=str(tmp_path),
        text=True,
        capture_output=True,
        check=False,
    )

    assert applied.returncode == 0
    apply_report = json.loads(applied.stdout)
    assert apply_report["status"] == "applied"
    assert apply_report["rollback_id"]
    assert "SLO AUTO-OPTIMIZATION PATCH" in (tmp_path / "prompts" / "planner_prompt.md").read_text(
        encoding="utf-8"
    )

    shown = subprocess.run(
        [sys.executable, "-m", "selfloop.cli", "show-run", run_id, "--config", str(config_path)],
        cwd=str(tmp_path),
        text=True,
        capture_output=True,
        check=False,
    )
    updated = json.loads(shown.stdout)
    assert updated["apply_status"] == "applied"
    assert updated["rollback_id"] == apply_report["rollback_id"]

    rolled_back = subprocess.run(
        [sys.executable, "-m", "selfloop.cli", "rollback-run", run_id, "--config", str(config_path)],
        cwd=str(tmp_path),
        text=True,
        capture_output=True,
        check=False,
    )
    assert rolled_back.returncode == 0
    rollback_report = json.loads(rolled_back.stdout)
    assert rollback_report["status"] == "rolled_back"
    assert (tmp_path / "prompts" / "planner_prompt.md").read_text(encoding="utf-8") == original

    shown_after_rollback = subprocess.run(
        [sys.executable, "-m", "selfloop.cli", "show-run", run_id, "--config", str(config_path)],
        cwd=str(tmp_path),
        text=True,
        capture_output=True,
        check=False,
    )
    rollback_history = json.loads(shown_after_rollback.stdout)
    assert rollback_history["rollback_status"] == "rolled_back"


def test_slo_cli_diff_run_outputs_unified_diff_without_writeback(tmp_path):
    _write_host_project(tmp_path)
    config_path = tmp_path / "slo.yaml"
    config_path.write_text(
        "\n".join(
            [
                "project:",
                "  root: .",
                "  name: demo",
                "runner:",
                f"  command: \"{sys.executable} run_agent.py --input {{input_file}} --output {{output_file}}\"",
                "data:",
                "  cases: data/cases.jsonl",
                "  error_signals: data/errors.jsonl",
                "artifacts:",
                "  auto_discover: true",
                "safety:",
                "  mode: dry_run",
            ]
        ),
        encoding="utf-8",
    )
    original = (tmp_path / "prompts" / "planner_prompt.md").read_text(encoding="utf-8")

    dry_run = subprocess.run(
        [sys.executable, "-m", "selfloop.cli", "auto", "--config", str(config_path)],
        cwd=str(tmp_path),
        text=True,
        capture_output=True,
        check=False,
    )
    run_id = json.loads(dry_run.stdout)["run_id"]

    diff_result = subprocess.run(
        [sys.executable, "-m", "selfloop.cli", "diff-run", run_id, "--config", str(config_path)],
        cwd=str(tmp_path),
        text=True,
        capture_output=True,
        check=False,
    )

    assert diff_result.returncode == 0
    assert "--- a/prompts/planner_prompt.md" in diff_result.stdout
    assert "SLO AUTO-OPTIMIZATION PATCH" in diff_result.stdout
    assert (tmp_path / "prompts" / "planner_prompt.md").read_text(encoding="utf-8") == original


def test_embedded_example_quickstart_review_apply_rollback_loop(tmp_path):
    repo_root = Path(__file__).resolve().parents[1]
    example_root = repo_root / "examples" / "embedded_multi_agent"
    host_root = tmp_path / "embedded_multi_agent"
    shutil.copytree(example_root, host_root)

    python_cmd = f"{sys.executable} run_agent.py --input {{input_file}} --output {{output_file}}"
    config_path = host_root / "slo.yaml"
    config_text = config_path.read_text(encoding="utf-8").replace(
        'command: "python3 run_agent.py --input {input_file} --output {output_file}"',
        f'command: "{python_cmd}"',
    )
    config_path.write_text(config_text, encoding="utf-8")

    original_prompt = (host_root / "prompts" / "planner_prompt.md").read_text(encoding="utf-8")

    doctor = subprocess.run(
        [sys.executable, "-m", "selfloop.cli", "doctor", "--strict", "--config", str(config_path)],
        cwd=str(host_root),
        text=True,
        capture_output=True,
        check=False,
    )
    assert doctor.returncode == 0
    doctor_report = json.loads(doctor.stdout)
    assert doctor_report["ok"] is True

    auto = subprocess.run(
        [sys.executable, "-m", "selfloop.cli", "auto", "--config", str(config_path)],
        cwd=str(host_root),
        text=True,
        capture_output=True,
        check=False,
    )
    assert auto.returncode == 0
    auto_report = json.loads(auto.stdout)
    run_id = auto_report["run_id"]
    assert auto_report["status"] == "validated"
    assert run_id
    assert (host_root / "prompts" / "planner_prompt.md").read_text(encoding="utf-8") == original_prompt

    diff_result = subprocess.run(
        [sys.executable, "-m", "selfloop.cli", "diff-run", run_id, "--config", str(config_path)],
        cwd=str(host_root),
        text=True,
        capture_output=True,
        check=False,
    )
    assert diff_result.returncode == 0
    assert "SLO AUTO-OPTIMIZATION PATCH" in diff_result.stdout

    applied = subprocess.run(
        [sys.executable, "-m", "selfloop.cli", "apply-run", run_id, "--config", str(config_path)],
        cwd=str(host_root),
        text=True,
        capture_output=True,
        check=False,
    )
    assert applied.returncode == 0
    apply_report = json.loads(applied.stdout)
    assert apply_report["status"] == "applied"
    assert "SLO AUTO-OPTIMIZATION PATCH" in (host_root / "prompts" / "planner_prompt.md").read_text(encoding="utf-8")

    rolled_back = subprocess.run(
        [sys.executable, "-m", "selfloop.cli", "rollback-run", run_id, "--config", str(config_path)],
        cwd=str(host_root),
        text=True,
        capture_output=True,
        check=False,
    )
    assert rolled_back.returncode == 0
    rollback_report = json.loads(rolled_back.stdout)
    assert rollback_report["status"] == "rolled_back"
    assert (host_root / "prompts" / "planner_prompt.md").read_text(encoding="utf-8") == original_prompt


def test_local_test_project_quickstart_loop(tmp_path):
    repo_root = Path(__file__).resolve().parents[1]
    test_root = tmp_path / "dialogue_to_config"
    shutil.copytree(repo_root / "examples" / "dialogue_to_config", test_root)

    config_path = test_root / "slo.yaml"
    doctor = subprocess.run(
        [sys.executable, "-m", "selfloop.cli", "doctor", "--strict", "--config", str(config_path)],
        cwd=str(test_root),
        text=True,
        capture_output=True,
        check=False,
    )
    assert doctor.returncode == 0

    auto = subprocess.run(
        [sys.executable, "-m", "selfloop.cli", "auto", "--config", str(config_path)],
        cwd=str(test_root),
        text=True,
        capture_output=True,
        check=False,
    )
    assert auto.returncode == 0
    auto_report = json.loads(auto.stdout)
    assert auto_report["status"] == "validated"
    run_id = auto_report["run_id"]

    diff = subprocess.run(
        [sys.executable, "-m", "selfloop.cli", "diff-run", run_id, "--config", str(config_path)],
        cwd=str(test_root),
        text=True,
        capture_output=True,
        check=False,
    )
    assert diff.returncode == 0
    assert "SLO AUTO-OPTIMIZATION PATCH" in diff.stdout

    applied = subprocess.run(
        [sys.executable, "-m", "selfloop.cli", "apply-run", run_id, "--config", str(config_path)],
        cwd=str(test_root),
        text=True,
        capture_output=True,
        check=False,
    )
    assert applied.returncode == 0
    assert json.loads(applied.stdout)["status"] == "applied"

    rolled_back = subprocess.run(
        [sys.executable, "-m", "selfloop.cli", "rollback-run", run_id, "--config", str(config_path)],
        cwd=str(test_root),
        text=True,
        capture_output=True,
        check=False,
    )
    assert rolled_back.returncode == 0
    assert json.loads(rolled_back.stdout)["status"] == "rolled_back"
