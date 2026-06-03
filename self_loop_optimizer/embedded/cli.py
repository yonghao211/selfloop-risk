# -*- coding: utf-8 -*-
"""Command line interface for embedded self-optimization."""

from __future__ import annotations

import argparse
import difflib
import json
import sys
from pathlib import Path

from self_loop_optimizer.embedded.config import VALID_SAFETY_MODES, EmbeddedConfig
from self_loop_optimizer.embedded.models import ArtifactKind, Candidate
from self_loop_optimizer.embedded.optimizer import OptimizerAgent
from self_loop_optimizer.embedded.plugin_loader import load_embedded_adapters
from self_loop_optimizer.embedded.run_history import RunHistoryStore
from self_loop_optimizer.embedded.runner import BlackBoxRunner
from self_loop_optimizer.embedded.safety import SafetyController
from self_loop_optimizer.embedded.scanner import ProjectScanner


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="slo", description="Low-touch embedded self-optimizer")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("scan", "run", "auto", "history"):
        p = sub.add_parser(name)
        p.add_argument("--config", default="slo.yaml")
    p = sub.add_parser("doctor")
    p.add_argument("--config", default="slo.yaml")
    p.add_argument("--strict", action="store_true", help="Return non-zero when configuration warnings are present")
    p = sub.add_parser("show-run")
    p.add_argument("--config", default="slo.yaml")
    p.add_argument("run_id")
    p = sub.add_parser("apply-run")
    p.add_argument("--config", default="slo.yaml")
    p.add_argument("run_id")
    p = sub.add_parser("rollback-run")
    p.add_argument("--config", default="slo.yaml")
    p.add_argument("run_id")
    p = sub.add_parser("diff-run")
    p.add_argument("--config", default="slo.yaml")
    p.add_argument("run_id")
    p = sub.add_parser("init")
    p.add_argument("--root", default=".")
    p.add_argument("--name", default="host-project")
    p = sub.add_parser("rollback")
    p.add_argument("--config", default="slo.yaml")
    p.add_argument("rollback_id")
    args = parser.parse_args(argv)

    if args.command == "init":
        return _init(args)

    try:
        config = EmbeddedConfig.load(args.config)
    except (FileNotFoundError, OSError, ValueError) as exc:
        print(json.dumps({"status": "config_error", "message": str(exc)}, ensure_ascii=False, indent=2))
        return 1
    try:
        adapters = load_embedded_adapters(config)
    except Exception as exc:  # plugin import/factory errors must not dump a traceback
        print(json.dumps({"status": "adapter_error", "message": str(exc)}, ensure_ascii=False, indent=2))
        return 1
    if args.command == "scan":
        registry = adapters.scanner.scan() if adapters.scanner else ProjectScanner(config).scan()
        print(json.dumps(registry.to_dict(), ensure_ascii=False, indent=2))
        return 0
    if args.command == "doctor":
        registry = adapters.scanner.scan() if adapters.scanner else ProjectScanner(config).scan()
        doctor = {
            "config": {
                "project_root": str(config.project_root),
                "project_name": config.project_name,
                "runner_command": config.runner_command,
                "cases_path": config.cases_path,
                "outputs_path": config.outputs_path,
                "error_signals_path": config.error_signals_path,
                "traces_path": config.traces_path,
                "auto_discover": config.auto_discover,
                "safety_mode": config.safety_mode,
                "min_evaluation_score": config.min_evaluation_score,
                "adapters_path": config.adapters_path,
            },
            "adapters": {
                "scanner": bool(adapters.scanner),
                "runner_factory": bool(adapters.runner_factory),
                "evaluator": bool(adapters.evaluator),
                "artifact_writer": bool(adapters.artifact_writer),
            },
            "artifact_count": len(registry.artifacts),
            "trace_enabled": bool(config.traces_path),
            "runner_command_enabled": bool(config.runner_command),
            "runner_factory_enabled": bool(adapters.runner_factory),
            "runner_enabled": bool(config.runner_command or adapters.runner_factory),
            "outputs_enabled": bool(config.outputs_path),
        }
        doctor["warnings"] = _doctor_warnings(config, adapters, registry)
        doctor["ok"] = not doctor["warnings"]
        print(json.dumps(doctor, ensure_ascii=False, indent=2))
        return 1 if args.strict and doctor["warnings"] else 0
    if args.command == "run":
        runner = adapters.runner_factory(config, None) if adapters.runner_factory else BlackBoxRunner(config)
        result = runner.run()
        print(json.dumps(_runner_to_dict(result), ensure_ascii=False, indent=2))
        return 0 if result.returncode == 0 else result.returncode
    if args.command == "auto":
        if config.safety_mode not in VALID_SAFETY_MODES:
            print(json.dumps(_invalid_safety_mode(config), ensure_ascii=False, indent=2))
            return 1
        report = OptimizerAgent(config, adapters=adapters).auto()
        data = report.to_dict()
        data["run_id"] = RunHistoryStore(config).save(report)
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0 if report.status in {"applied", "validated", "no_candidates"} else 1
    if args.command == "history":
        print(json.dumps({"runs": RunHistoryStore(config).list_runs()}, ensure_ascii=False, indent=2))
        return 0
    if args.command == "show-run":
        print(json.dumps(RunHistoryStore(config).load(args.run_id), ensure_ascii=False, indent=2))
        return 0
    if args.command == "apply-run":
        if config.safety_mode not in VALID_SAFETY_MODES:
            print(json.dumps(_invalid_safety_mode(config), ensure_ascii=False, indent=2))
            return 1
        if _outputs_only(config, adapters):
            print(json.dumps(_outputs_only_publish_error(), ensure_ascii=False, indent=2))
            return 1
        result = _apply_run(config, adapters, args.run_id)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("status") == "applied" else 1
    if args.command == "rollback-run":
        result = _rollback_run(config, adapters, args.run_id)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("status") == "rolled_back" else 1
    if args.command == "diff-run":
        result = _diff_run(config, adapters, args.run_id)
        if result["status"] != "ok":
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 1
        print(result["diff"])
        return 0
    if args.command == "rollback":
        if config.safety_mode not in VALID_SAFETY_MODES:
            print(json.dumps(_invalid_safety_mode(config), ensure_ascii=False, indent=2))
            return 1
        if _outputs_only(config, adapters):
            print(json.dumps(_outputs_only_publish_error(), ensure_ascii=False, indent=2))
            return 1
        SafetyController(
            config,
            artifact_writer=adapters.artifact_writer,
            runner_factory=adapters.runner_factory,
        ).rollback(args.rollback_id)
        print(json.dumps({"status": "rolled_back", "rollback_id": args.rollback_id}, ensure_ascii=False))
        return 0
    return 2


def _init(args) -> int:
    root = Path(args.root)
    root.mkdir(parents=True, exist_ok=True)
    config_path = root / "slo.yaml"
    if config_path.exists():
        print(f"{config_path} already exists", file=sys.stderr)
        return 1
    config_path.write_text(
        "\n".join(
            [
                "project:",
                "  root: .",
                f"  name: {args.name}",
                "runner:",
                "  command: \"python run_agent.py --input {input_file} --output {output_file}\"",
                "data:",
                "  cases: data/cases.jsonl",
                "  error_signals: data/errors.jsonl",
                "artifacts:",
                "  auto_discover: true",
                "safety:",
                "  mode: auto_with_rollback",
                "",
            ]
        ),
        encoding="utf-8",
    )
    print(json.dumps({"status": "created", "path": str(config_path)}, ensure_ascii=False))
    return 0


def _runner_to_dict(result) -> dict:
    return {
        "returncode": result.returncode,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "output_path": str(result.output_path) if result.output_path else "",
        "outputs": result.outputs,
    }


def _doctor_warnings(config: EmbeddedConfig, adapters, registry) -> list[dict]:
    warnings = []
    if config.safety_mode not in VALID_SAFETY_MODES:
        warnings.append(_invalid_safety_mode(config))
    if not (config.runner_command or adapters.runner_factory or config.outputs_path):
        warnings.append(
            {
                "code": "runner_missing",
                "message": "No runner.command, adapter runner_factory, or data.outputs is configured; auto cannot observe host behavior.",
            }
        )
    if config.outputs_path and not config.resolve(config.outputs_path).exists():
        warnings.append(
            {
                "code": "outputs_missing",
                "path": config.outputs_path,
                "message": "Configured data.outputs path does not exist.",
            }
        )
    if _outputs_only(config, adapters) and config.safety_mode == "auto_with_rollback":
        warnings.append(_outputs_only_publish_error())
    if config.cases_path and not config.resolve(config.cases_path).exists():
        warnings.append(
            {
                "code": "cases_missing",
                "path": config.cases_path,
                "message": "Configured data.cases path does not exist.",
            }
        )
    if config.error_signals_path and not config.resolve(config.error_signals_path).exists():
        warnings.append(
            {
                "code": "error_signals_missing",
                "path": config.error_signals_path,
                "message": "Configured data.error_signals path does not exist.",
            }
        )
    if config.traces_path and not config.resolve(config.traces_path).exists():
        warnings.append(
            {
                "code": "traces_missing",
                "path": config.traces_path,
                "message": "Configured data.traces path does not exist; trace-aware optimization will be disabled.",
            }
        )
    valid_kinds = {kind.value for kind in ArtifactKind}
    for rel, kind in config.marked_artifacts.items():
        normalized = kind.strip().lower().replace("-", "_")
        path = config.resolve(rel)
        if normalized not in valid_kinds:
            warnings.append(
                {
                    "code": "marked_kind_invalid",
                    "path": rel,
                    "kind": kind,
                    "message": f"Marked artifact kind must be one of: {', '.join(sorted(valid_kinds))}.",
                }
            )
        if not path.exists():
            warnings.append(
                {
                    "code": "marked_path_missing",
                    "path": rel,
                    "kind": kind,
                    "message": "Marked artifact path does not exist.",
                }
            )
    if not registry.artifacts:
        warnings.append(
            {
                "code": "no_artifacts",
                "message": "No editable artifacts were discovered; check artifacts.include/exclude/marked or project.root.",
            }
        )
    return warnings


def _invalid_safety_mode(config: EmbeddedConfig) -> dict:
    return {
        "code": "safety_mode_invalid",
        "mode": config.safety_mode,
        "allowed": sorted(VALID_SAFETY_MODES),
        "message": "Invalid safety.mode; refusing to run commands that may write to the host project.",
    }


def _outputs_only(config: EmbeddedConfig, adapters) -> bool:
    return bool(config.outputs_path and not (config.runner_command or adapters.runner_factory))


def _outputs_only_publish_error() -> dict:
    return {
        "code": "outputs_only_requires_review",
        "message": "data.outputs without a runner can generate dry-run candidates, but cannot sandbox-validate or write back automatically.",
    }


def _apply_run(config: EmbeddedConfig, adapters, run_id: str) -> dict:
    store = RunHistoryStore(config)
    candidates_or_error = _candidates_from_run(config, adapters, run_id)
    if isinstance(candidates_or_error, dict):
        return candidates_or_error
    candidates = candidates_or_error
    safety = SafetyController(
        config,
        artifact_writer=adapters.artifact_writer,
        runner_factory=adapters.runner_factory,
    )
    validation = safety.validate(candidates)
    if not validation.passed:
        updates = {
            "apply_status": "validation_failed",
            "apply_validation_returncode": validation.runner_result.returncode,
            "apply_reason": validation.runner_result.stderr or "sandbox validation failed",
        }
        store.update(run_id, updates)
        return {"status": "validation_failed", "run_id": run_id, **updates}
    rollback_id = safety.apply(candidates)
    updates = {
        "apply_status": "applied",
        "applied_from_run": run_id,
        "rollback_id": rollback_id,
        "publish_passed": True,
        "publish_block_reason": "",
        "modified_artifact_count": len({candidate.artifact.relative_path for candidate in candidates}),
        "touched_artifacts": sorted({candidate.artifact.relative_path for candidate in candidates}),
        "apply_validation_returncode": validation.runner_result.returncode,
    }
    store.update(run_id, updates)
    return {"status": "applied", "run_id": run_id, **updates}


def _rollback_run(config: EmbeddedConfig, adapters, run_id: str) -> dict:
    store = RunHistoryStore(config)
    report = store.load(run_id)
    rollback_id = report.get("rollback_id", "")
    if not rollback_id:
        updates = {
            "rollback_status": "missing_rollback_id",
            "rollback_reason": "run has no rollback_id",
        }
        store.update(run_id, updates)
        return {"status": "missing_rollback_id", "run_id": run_id, **updates}
    safety = SafetyController(
        config,
        artifact_writer=adapters.artifact_writer,
        runner_factory=adapters.runner_factory,
    )
    safety.rollback(str(rollback_id))
    updates = {
        "rollback_status": "rolled_back",
        "rolled_back_from_run": run_id,
        "rollback_id": rollback_id,
    }
    store.update(run_id, updates)
    return {"status": "rolled_back", "run_id": run_id, **updates}


def _diff_run(config: EmbeddedConfig, adapters, run_id: str) -> dict:
    candidates_or_error = _candidates_from_run(config, adapters, run_id)
    if isinstance(candidates_or_error, dict):
        return candidates_or_error
    safety = SafetyController(
        config,
        artifact_writer=adapters.artifact_writer,
        runner_factory=adapters.runner_factory,
    )
    chunks = []
    for candidate in candidates_or_error:
        original = candidate.artifact.read_text()
        rendered = safety.render_candidate(candidate, original)
        diff = difflib.unified_diff(
            original.splitlines(keepends=True),
            rendered.splitlines(keepends=True),
            fromfile=f"a/{candidate.artifact.relative_path}",
            tofile=f"b/{candidate.artifact.relative_path}",
        )
        chunks.extend(diff)
    return {"status": "ok", "run_id": run_id, "diff": "".join(chunks)}


def _candidates_from_run(config: EmbeddedConfig, adapters, run_id: str):
    report = RunHistoryStore(config).load(run_id)
    previews = report.get("candidate_previews", [])
    if not previews:
        return {"status": "no_candidates", "run_id": run_id, "reason": "run has no candidate_previews"}
    registry = adapters.scanner.scan() if adapters.scanner else ProjectScanner(config).scan()
    artifacts = {artifact.relative_path: artifact for artifact in registry.artifacts}
    candidates = []
    for preview in previews:
        artifact = artifacts.get(preview.get("artifact", ""))
        if not artifact:
            return {
                "status": "artifact_missing",
                "run_id": run_id,
                "reason": f"artifact not found: {preview.get('artifact', '')}",
            }
        candidates.append(
            Candidate(
                artifact=artifact,
                reason=str(preview.get("reason", "")),
                patch_text=str(preview.get("patch_text", "")),
                target_node_id=str(preview.get("target_node_id", "")),
                target_start_line=int(preview.get("target_start_line", 1) or 1),
                target_end_line=int(preview.get("target_end_line", 1) or 1),
                source_delta=str(preview.get("source_delta", "")),
            )
        )
    return candidates


if __name__ == "__main__":
    raise SystemExit(main())
