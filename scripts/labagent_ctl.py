#!/usr/bin/env python3
"""Entry point: python scripts/labagent_runtime.py doctor|status|verify|report|run|resume"""
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from labagent_runtime.__main__ import main  # noqa: E402
if __name__ == "__main__":
    sys.exit(main())
