"""Ensure project root is on sys.path for unittest discovery."""

from pathlib import Path
import sys

ROOT = str(Path(__file__).resolve().parent.parent)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
