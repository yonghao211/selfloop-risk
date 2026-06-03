# -*- coding: utf-8 -*-
"""Execution layer: run the host, apply patches, sandbox/snapshot/rollback.

- ``runner``: ``BlackBoxRunner`` runs the host via a command template (with
  timeout and temp-file cleanup).
- ``applier``: ``PatchApplier`` inserts edits at the addressed node.
- ``safety``: ``SafetyController`` validates in a sandbox, then writes back
  with a rollback snapshot.
"""

from selfloop.execution.runner import BlackBoxRunner
from selfloop.execution.applier import PatchApplier
from selfloop.execution.safety import (
    SafetyController,
    ValidationOutcome,
)

__all__ = [
    "BlackBoxRunner",
    "PatchApplier",
    "SafetyController",
    "ValidationOutcome",
]
