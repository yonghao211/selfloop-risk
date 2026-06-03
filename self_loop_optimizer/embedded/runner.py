# -*- coding: utf-8 -*-
"""Black-box host project runner.

Runs a host project through a command template without importing host code.
The command and its working directory come from the host's own ``slo.yaml``;
running ``slo`` on an untrusted repository therefore executes that repo's
configured command. See the trust-boundary note in the README.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import tempfile
from pathlib import Path

from self_loop_optimizer.embedded.config import EmbeddedConfig
from self_loop_optimizer.embedded.models import RunnerResult

# Cap how much host output we ingest, to avoid loading a runaway file into
# memory. 64 MiB is far more than any realistic JSONL output set.
_MAX_OUTPUT_BYTES = 64 * 1024 * 1024


class BlackBoxRunner:
    """Run a host project through a command template."""

    def __init__(self, config: EmbeddedConfig, project_root: Path | None = None):
        self._config = config
        self._project_root = project_root or config.project_root

    def run(self) -> RunnerResult:
        if not self._config.runner_command:
            return RunnerResult(returncode=0, stdout="", stderr="no runner command configured")

        input_file = self._resolve_for_root(self._config.cases_path)
        output_fd, output_name = tempfile.mkstemp(suffix=".jsonl")
        os.close(output_fd)
        output_path = Path(output_name)

        try:
            command = self._config.runner_command.format(
                input_file=str(input_file),
                output_file=str(output_path),
            )
            try:
                argv = shlex.split(command)
            except ValueError as exc:
                return RunnerResult(
                    returncode=1,
                    stderr=f"invalid runner.command (could not parse): {exc}",
                    output_path=output_path,
                )
            if not argv:
                return RunnerResult(returncode=1, stderr="runner.command is empty after parsing")

            try:
                completed = subprocess.run(
                    argv,
                    cwd=str(self._project_root),
                    text=True,
                    capture_output=True,
                    check=False,
                    timeout=self._config.runner_timeout,
                )
            except FileNotFoundError as exc:
                return RunnerResult(returncode=127, stderr=f"runner executable not found: {exc}")
            except subprocess.TimeoutExpired:
                return RunnerResult(
                    returncode=124,
                    stderr=f"runner timed out after {self._config.runner_timeout}s",
                )
            except OSError as exc:
                return RunnerResult(returncode=1, stderr=f"failed to start runner: {exc}")

            outputs = self._read_outputs(output_path)
            return RunnerResult(
                returncode=completed.returncode,
                stdout=completed.stdout,
                stderr=completed.stderr,
                output_path=output_path,
                outputs=outputs,
            )
        finally:
            # The outputs are already parsed into memory; the temp file is no
            # longer needed and must not be left behind.
            try:
                output_path.unlink()
            except OSError:
                pass

    def _resolve_for_root(self, value: str) -> Path:
        path = Path(value)
        if path.is_absolute():
            return path
        return self._project_root / path

    def _read_outputs(self, path: Path) -> list[dict]:
        if not path.exists():
            return []
        try:
            if path.stat().st_size > _MAX_OUTPUT_BYTES:
                return [{"text": f"<runner output exceeded {_MAX_OUTPUT_BYTES} bytes; skipped>"}]
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return []
        rows = []
        for line in text.splitlines():
            if not line.strip():
                continue
            try:
                item = json.loads(line)
                rows.append(item if isinstance(item, dict) else {"value": item})
            except json.JSONDecodeError:
                rows.append({"text": line})
        return rows
