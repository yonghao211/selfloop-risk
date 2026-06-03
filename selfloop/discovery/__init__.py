# -*- coding: utf-8 -*-
"""Discovery layer: find host assets, address them as nodes, ingest data.

- ``scanner``: ``ProjectScanner`` auto-discovers editable artifacts.
- ``artifact_tree``: ``ArtifactRuleTree`` splits artifacts into addressable nodes.
- ``data``: ``AdaptiveDataAdapter`` ingests JSONL/JSON/CSV/TSV/text.
"""

from selfloop.discovery.scanner import ProjectScanner
from selfloop.discovery.artifact_tree import ArtifactRuleTree
from selfloop.discovery.data import AdaptiveDataAdapter, Case

__all__ = [
    "ProjectScanner",
    "ArtifactRuleTree",
    "AdaptiveDataAdapter",
    "Case",
]
