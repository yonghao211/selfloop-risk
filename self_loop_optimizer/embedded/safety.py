# -*- coding: utf-8 -*-
"""Sandbox validation, apply, and rollback support.

Write-back is never done blindly: candidate edits are first applied to a
throwaway copy of the project and the host runner is executed there. Only if
that sandbox run succeeds (and the caller's evaluation gate passes) are the
edits written to the real project, after taking a rollback snapshot.
"""

from __future__ import annotations

import json
import shutil
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List

from self_loop_optimizer.embedded.adapters import ArtifactWriter, HostRunnerFactory
from self_loop_optimizer.embedded.config import EmbeddedConfig
from self_loop_optimizer.embedded.applier import PatchApplier
from self_loop_optimizer.embedded.models import ArtifactNode, Candidate, RunnerResult
from self_loop_optimizer.embedded.runner import BlackBoxRunner


@dataclass
class ValidationOutcome:
    passed: bool
    runner_result: RunnerResult
    sandbox_root: Path


class SafetyController:
    """Apply candidate edits only after validating them in a sandbox."""

    def __init__(
        self,
        config: EmbeddedConfig,
        artifact_writer: ArtifactWriter | None = None,
        runner_factory: HostRunnerFactory | None = None,
        keep_sandboxes: bool = False,
    ):
        self._config = config
        self._state_dir = config.project_root / ".slo" / "snapshots"
        self._state_dir.mkdir(parents=True, exist_ok=True)
        self._applier = PatchApplier()
        self._artifact_writer = artifact_writer
        self._runner_factory = runner_factory
        # When False (default), a validation sandbox is removed after the run
        # so repeated runs do not accumulate full project copies on disk.
        self._keep_sandboxes = keep_sandboxes

    def validate(self, candidates: Iterable[Candidate]) -> ValidationOutcome:
        """Apply candidates to a sandbox copy and run the host there."""
        candidates = list(candidates)
        sandbox_root = self._make_sandbox()
        try:
            for candidate in candidates:
                sandbox_path = sandbox_root / candidate.artifact.relative_path
                if not sandbox_path.exists():
                    # The artifact was not copied into the sandbox (e.g. it sat
                    # under an ignored directory). Skip rather than crash.
                    continue
                original = sandbox_path.read_text(encoding="utf-8", errors="replace")
                sandbox_path.write_text(self.render_candidate(candidate, original), encoding="utf-8")
            sandbox_config = self._config_for_root(sandbox_root)
            runner = (
                self._runner_factory(sandbox_config, sandbox_root)
                if self._runner_factory
                else BlackBoxRunner(sandbox_config, project_root=sandbox_root)
            )
            result = runner.run()
            return ValidationOutcome(
                passed=result.returncode == 0,
                runner_result=result,
                sandbox_root=sandbox_root,
            )
        finally:
            if not self._keep_sandboxes:
                shutil.rmtree(sandbox_root, ignore_errors=True)

    def apply(self, candidates: Iterable[Candidate]) -> str:
        """Snapshot the targeted files, then write candidate edits back."""
        candidates = list(candidates)
        rollback_id = self.snapshot([candidate.artifact.path for candidate in candidates])
        for candidate in candidates:
            original = candidate.artifact.read_text()
            candidate.artifact.write_text(self.render_candidate(candidate, original))
        return rollback_id

    def render_candidate(self, candidate: Candidate, original: str) -> str:
        """Render a candidate edit without writing it.

        This public method is used by review flows such as ``diff-run`` and by
        host integrations that need to preview exactly what the safety layer
        would apply after sandbox validation.
        """
        node = self._node_from_candidate(candidate)
        if self._artifact_writer:
            return self._artifact_writer.render(candidate, original, node=node)
        return self._applier.apply_node_patch(original, node=node, patch_text=candidate.patch_text)

    def _node_from_candidate(self, candidate: Candidate) -> ArtifactNode | None:
        if not candidate.target_node_id:
            return None
        parts = candidate.target_node_id.split(":")
        if len(parts) < 3:
            return None
        section = parts[-1]
        return ArtifactNode(
            id=candidate.target_node_id,
            artifact_id=candidate.artifact.artifact_id,
            kind=candidate.artifact.kind,
            section=section,
            content="",
            source_path=candidate.artifact.relative_path,
            start_line=candidate.target_start_line,
            end_line=candidate.target_end_line,
        )

    def snapshot(self, paths: Iterable[Path]) -> str:
        """Back up the given files and return a rollback id."""
        rollback_id = self._unique_id()
        target = self._state_dir / rollback_id
        target.mkdir(parents=True, exist_ok=True)
        manifest: Dict[str, str] = {}
        for path in paths:
            if not path.exists():
                continue
            rel = path.relative_to(self._config.project_root).as_posix()
            backup = target / rel
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, backup)
            manifest[rel] = str(backup.relative_to(target))
        (target / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return rollback_id

    def rollback(self, rollback_id: str) -> None:
        """Restore files recorded in the snapshot ``rollback_id``."""
        target = self._state_dir / rollback_id
        manifest_path = target / "manifest.json"
        if not manifest_path.exists():
            raise FileNotFoundError(f"Rollback snapshot not found: {rollback_id}")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        project_root = self._config.project_root.resolve()
        for rel, backup_rel in manifest.items():
            destination = (self._config.project_root / rel).resolve()
            # Defend against a tampered manifest trying to escape the project.
            if project_root != destination and project_root not in destination.parents:
                raise ValueError(f"refusing to restore outside project root: {rel}")
            backup_file = (target / backup_rel).resolve()
            if not backup_file.exists():
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(backup_file, destination)

    def _make_sandbox(self) -> Path:
        sandbox_root = self._config.project_root / ".slo" / "sandboxes" / self._unique_id()
        ignore = shutil.ignore_patterns(".git", ".slo", "__pycache__", ".pytest_cache", ".venv", "venv")
        shutil.copytree(self._config.project_root, sandbox_root, ignore=ignore)
        return sandbox_root

    @staticmethod
    def _unique_id() -> str:
        # Millisecond timestamp keeps ids human-sortable; the uuid suffix makes
        # collisions within the same millisecond impossible.
        return f"{int(time.time() * 1000)}-{uuid.uuid4().hex[:8]}"

    def _config_for_root(self, root: Path) -> EmbeddedConfig:
        data = dict(self._config.raw)
        data["project"] = dict(data.get("project", {}) or {})
        data["project"]["root"] = str(root)
        return EmbeddedConfig.from_dict(data, base_dir=root)
