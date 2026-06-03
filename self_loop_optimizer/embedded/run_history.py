# -*- coding: utf-8 -*-
"""Persistent optimization run history for the embedded CLI."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List

from self_loop_optimizer.embedded.config import EmbeddedConfig
from self_loop_optimizer.embedded.models import OptimizationReport


@dataclass
class RunHistoryStore:
    """Store CLI run reports under ``.slo/runs`` for later inspection."""

    config: EmbeddedConfig

    @property
    def run_dir(self) -> Path:
        path = self.config.project_root / ".slo" / "runs"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def save(self, report: OptimizationReport) -> str:
        run_id = self._run_id(report)
        payload = report.to_dict()
        payload["run_id"] = run_id
        payload["created_at_ms"] = int(time.time() * 1000)
        path = self.run_dir / f"{run_id}.json"
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return run_id

    def list_runs(self, limit: int = 20) -> List[Dict[str, Any]]:
        runs = []
        for path in sorted(self.run_dir.glob("*.json"), key=lambda item: item.stat().st_mtime, reverse=True):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                # Skip an unreadable/corrupt run file rather than break listing.
                continue
            runs.append(
                {
                    "run_id": data.get("run_id", path.stem),
                    "status": data.get("status", ""),
                    "rollback_id": data.get("rollback_id", ""),
                    "candidate_count": data.get("candidate_count", 0),
                    "modified_artifact_count": data.get("modified_artifact_count", 0),
                    "evaluation_score": data.get("evaluation_score", 0.0),
                    "publish_passed": data.get("publish_passed", False),
                    "created_at_ms": data.get("created_at_ms", 0),
                }
            )
            if len(runs) >= limit:
                break
        return runs

    def load(self, run_id: str) -> Dict[str, Any]:
        path = self.run_dir / f"{run_id}.json"
        if not path.exists():
            raise FileNotFoundError(f"Run report not found: {run_id}")
        return json.loads(path.read_text(encoding="utf-8"))

    def update(self, run_id: str, updates: Dict[str, Any]) -> Dict[str, Any]:
        data = self.load(run_id)
        data.update(updates)
        data["updated_at_ms"] = int(time.time() * 1000)
        path = self.run_dir / f"{run_id}.json"
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return data

    def _run_id(self, report: OptimizationReport) -> str:
        suffix = report.rollback_id or str(int(time.time() * 1000))
        return f"run-{suffix}"
