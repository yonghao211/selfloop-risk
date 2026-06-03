# -*- coding: utf-8 -*-
"""Test path + environment setup for the standalone package.

The embedded framework now uses a real LLM by default. Tests must stay
hermetic and deterministic, so we force the heuristic fallback path here by
setting ``SLO_LLM_DISABLED`` before any provider is constructed. Integration
tests that want to exercise the live gateway can override this explicitly.
"""

import os
import sys


ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# Default the whole suite to the offline/heuristic path unless a test opts in.
os.environ.setdefault("SLO_LLM_DISABLED", "1")
