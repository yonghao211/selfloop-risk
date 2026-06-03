# -*- coding: utf-8 -*-
"""Load optional embedded adapters from host-project plugin modules."""

from __future__ import annotations

import importlib
import inspect
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Callable

from self_loop_optimizer.embedded.adapters import EmbeddedAdapters
from self_loop_optimizer.embedded.config import EmbeddedConfig


def load_embedded_adapters(config: EmbeddedConfig) -> EmbeddedAdapters:
    """Load adapters declared by ``adapters.path`` in ``slo.yaml``.

    The path format is ``module.submodule:factory``. The target may be:

    - an ``EmbeddedAdapters`` instance
    - a callable accepting ``config`` and returning ``EmbeddedAdapters``
    - a callable accepting no arguments and returning ``EmbeddedAdapters``
    """

    if not config.adapters_path:
        return EmbeddedAdapters()
    module_name, sep, object_name = config.adapters_path.partition(":")
    if not sep or not module_name or not object_name:
        raise ValueError("adapters.path must use 'module:factory' format")
    with _project_import_path(config.project_root):
        module = importlib.import_module(module_name)
    target = getattr(module, object_name)
    if isinstance(target, EmbeddedAdapters):
        return target
    if callable(target):
        return _call_factory(target, config)
    raise TypeError("adapter target must be EmbeddedAdapters or a factory function")


def summarize_embedded_adapters(config: EmbeddedConfig, adapters: EmbeddedAdapters | None = None) -> dict:
    """Return a small, serializable summary of the adapter state."""

    adapters = adapters or load_embedded_adapters(config)
    return {
        "path": config.adapters_path,
        "scanner": bool(adapters.scanner),
        "runner_factory": bool(adapters.runner_factory),
        "evaluator": bool(adapters.evaluator),
        "artifact_writer": bool(adapters.artifact_writer),
        "plugin_loaded": bool(config.adapters_path),
    }


def _call_factory(factory: Callable, config: EmbeddedConfig) -> EmbeddedAdapters:
    # Choose arity by inspecting the signature rather than catching TypeError,
    # so a genuine TypeError raised *inside* the factory is not masked.
    try:
        takes_config = len(inspect.signature(factory).parameters) >= 1
    except (TypeError, ValueError):
        takes_config = True
    adapters = factory(config) if takes_config else factory()
    if not isinstance(adapters, EmbeddedAdapters):
        raise TypeError("adapter factory must return EmbeddedAdapters")
    return adapters


@contextmanager
def _project_import_path(project_root: Path):
    root = str(project_root)
    inserted = False
    if root not in sys.path:
        sys.path.insert(0, root)
        inserted = True
    try:
        yield
    finally:
        if inserted:
            try:
                sys.path.remove(root)
            except ValueError:
                pass
