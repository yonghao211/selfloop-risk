# -*- coding: utf-8 -*-
"""Pipeline layer: the optimizer agent, run history, and plugin loading.

- ``optimizer``: ``OptimizerAgent`` orchestrates the full loop.
- ``run_history``: ``RunHistoryStore`` persists run reports under ``.slo/runs``.
- ``plugin_loader``: load host-declared ``EmbeddedAdapters`` from ``slo.yaml``.
"""

from selfloop.pipeline.optimizer import OptimizerAgent
from selfloop.pipeline.run_history import RunHistoryStore
from selfloop.pipeline.plugin_loader import (
    load_embedded_adapters,
    summarize_embedded_adapters,
)

__all__ = [
    "OptimizerAgent",
    "RunHistoryStore",
    "load_embedded_adapters",
    "summarize_embedded_adapters",
]
