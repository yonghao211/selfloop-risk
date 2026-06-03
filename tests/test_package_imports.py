# -*- coding: utf-8 -*-
"""Smoke tests for the public package surface."""


def test_top_level_exports_embedded_api():
    import self_loop_optimizer as slo

    # Core public entry points must be importable from the top-level package.
    for name in (
        "EmbeddedConfig",
        "OptimizerAgent",
        "ProjectScanner",
        "SafetyController",
        "RunHistoryStore",
        "LLMProvider",
        "ArtifactKind",
        "TextGradient",
    ):
        assert hasattr(slo, name), f"missing public export: {name}"

    assert isinstance(slo.__version__, str) and slo.__version__


def test_embedded_subpackage_imports():
    from self_loop_optimizer.embedded import EmbeddedConfig, OptimizerAgent

    assert EmbeddedConfig.__name__ == "EmbeddedConfig"
    assert OptimizerAgent.__name__ == "OptimizerAgent"


def test_cli_module_is_importable():
    from self_loop_optimizer.embedded import cli

    assert hasattr(cli, "main")
