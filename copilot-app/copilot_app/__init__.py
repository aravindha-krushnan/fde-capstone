"""Analyst-facing CLI for the copilot. Read models live in data-pipeline."""

import sys
from pathlib import Path

# The gold layer is in the sibling data-pipeline project. Make it importable
# when this CLI is run from its own folder.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "data-pipeline"))
