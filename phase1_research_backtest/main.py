"""Run the Phase 1 project without requiring an editable package install."""

from __future__ import annotations

from pathlib import Path
import sys


SOURCE_DIR = Path(__file__).resolve().parent / "src"
sys.path.insert(0, str(SOURCE_DIR))

from quantlab.cli import main


if __name__ == "__main__":
    raise SystemExit(main())
