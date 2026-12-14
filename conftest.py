"""Pytest configuration: make the src-layout package importable in tests
without requiring an editable install."""

import sys
from pathlib import Path

SRC = Path(__file__).parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))