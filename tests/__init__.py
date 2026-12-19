"""Test package for RikOSD. Adds src/ to sys.path so tests run from a checkout."""

import sys
from pathlib import Path

_SRC = str(Path(__file__).resolve().parents[1] / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)
