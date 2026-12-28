"""Shared test configuration and fixture loader for ha-auspost."""

from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests._ha_stubs import install_stubs_if_needed  # noqa: E402

install_stubs_if_needed()

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


def load_fixture(name: str) -> bytes:
    """Load an anonymized .eml fixture as raw bytes."""
    return (FIXTURES_DIR / name).read_bytes()
