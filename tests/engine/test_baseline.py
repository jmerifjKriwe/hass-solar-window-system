"""Baseline smoke test for the clean-cut task."""

import json
from pathlib import Path

MANIFEST_PATH = (
    Path(__file__).resolve().parents[2]
    / "custom_components"
    / "solar_window_system"
    / "manifest.json"
)


def test_manifest_baseline() -> None:
    """The integration manifest keeps its domain and a version."""
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))

    assert manifest["domain"] == "solar_window_system"
    assert isinstance(manifest["version"], str)
    assert manifest["version"]
