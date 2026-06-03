# -*- coding: utf-8 -*-
"""Automatic host-project asset discovery."""

from __future__ import annotations

import fnmatch
import shlex
from pathlib import Path
from typing import Iterable

from self_loop_optimizer.embedded.config import EmbeddedConfig
from self_loop_optimizer.embedded.models import Artifact, ArtifactKind, ArtifactRegistry


_TEXT_SUFFIXES = {".md", ".txt", ".yaml", ".yml", ".json", ".toml", ".ini", ".py"}
_SKIP_DIRS = {
    ".git",
    ".slo",
    ".pytest_cache",
    "__pycache__",
    ".venv",
    "venv",
    "node_modules",
    "dist",
    "build",
}


class ProjectScanner:
    """Discover editable artifacts in a host project."""

    def __init__(self, config: EmbeddedConfig):
        self._config = config

    def scan(self) -> ArtifactRegistry:
        root = self._config.project_root
        artifacts = []
        seen = set()
        for rel, kind_value in self._config.marked_artifacts.items():
            path = (root / rel).resolve()
            if not self._is_scannable_path(root, path):
                continue
            kind = self._artifact_kind(kind_value)
            if kind == ArtifactKind.UNKNOWN:
                continue
            canonical_rel = path.relative_to(root).as_posix()
            artifacts.append(self._artifact(path, canonical_rel, kind, marked=True))
            seen.add(canonical_rel)
        if not self._config.auto_discover:
            artifacts.sort(key=lambda item: (item.kind.value, item.relative_path))
            return ArtifactRegistry(root=root, artifacts=artifacts)
        for path in self._iter_candidate_files(root):
            rel = path.relative_to(root).as_posix()
            if rel in seen:
                continue
            kind = self._classify(path, rel)
            if kind == ArtifactKind.UNKNOWN:
                continue
            artifacts.append(self._artifact(path, rel, kind, marked=False))
        artifacts.sort(key=lambda item: (item.kind.value, item.relative_path))
        return ArtifactRegistry(root=root, artifacts=artifacts)

    def _iter_candidate_files(self, root: Path) -> Iterable[Path]:
        runner_files = self._runner_files(root)
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            if path in runner_files:
                continue
            if any(part in _SKIP_DIRS for part in path.relative_to(root).parts):
                continue
            if path.suffix.lower() not in _TEXT_SUFFIXES:
                continue
            rel = path.relative_to(root).as_posix()
            if self._config.include and not any(fnmatch.fnmatch(rel, pattern) for pattern in self._config.include):
                continue
            if any(fnmatch.fnmatch(rel, pattern) for pattern in self._config.exclude):
                continue
            yield path

    def _is_scannable_path(self, root: Path, path: Path) -> bool:
        if not path.exists() or not path.is_file():
            return False
        try:
            rel_parts = path.relative_to(root).parts
        except ValueError:
            return False
        if any(part in _SKIP_DIRS for part in rel_parts):
            return False
        if path.suffix.lower() not in _TEXT_SUFFIXES:
            return False
        rel = path.relative_to(root).as_posix()
        if any(fnmatch.fnmatch(rel, pattern) for pattern in self._config.exclude):
            return False
        return True

    def _artifact(self, path: Path, rel: str, kind: ArtifactKind, marked: bool) -> Artifact:
        metadata = {"suffix": path.suffix.lower()}
        if marked:
            metadata["marked"] = True
        return Artifact(
            artifact_id=f"{kind.value}:{rel}",
            kind=kind,
            path=path,
            relative_path=rel,
            metadata=metadata,
        )

    def _artifact_kind(self, value: str) -> ArtifactKind:
        normalized = value.strip().lower().replace("-", "_")
        for kind in ArtifactKind:
            if kind.value == normalized:
                return kind
        return ArtifactKind.UNKNOWN

    def _runner_files(self, root: Path) -> set[Path]:
        if not self._config.runner_command:
            return set()
        files = set()
        try:
            tokens = shlex.split(self._config.runner_command)
        except ValueError:
            return files
        for token in tokens:
            if "{" in token or "}" in token:
                continue
            if not token.endswith(".py"):
                continue
            path = Path(token)
            if not path.is_absolute():
                path = root / path
            files.add(path.resolve())
        return files

    def _classify(self, path: Path, rel: str) -> ArtifactKind:
        lowered = rel.lower()
        name = path.name.lower()
        parent_parts = {part.lower() for part in path.parent.parts}

        if name.endswith(".skill.md") or "skills" in parent_parts or "/skills/" in lowered:
            return ArtifactKind.SKILL
        if "memory" in parent_parts or "/memory/" in lowered or "lesson" in name:
            return ArtifactKind.MEMORY
        if "workflow" in name or "agent" in name or "graph" in name:
            return ArtifactKind.WORKFLOW
        if "tool" in name and ("policy" in name or path.suffix.lower() in {".yaml", ".yml", ".json"}):
            return ArtifactKind.TOOL_POLICY
        if "eval" in name or "judge" in name or "reviewer_checklist" in name or "checklist" in name:
            return ArtifactKind.EVAL_TEMPLATE
        if ("rule" in name or "config" in parent_parts) and path.suffix.lower() in {".yaml", ".yml", ".json", ".toml"}:
            return ArtifactKind.RULE_CONFIG
        if "prompt" in name or "prompts" in parent_parts or path.suffix.lower() == ".md":
            return ArtifactKind.PROMPT
        return ArtifactKind.UNKNOWN
