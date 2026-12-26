"""Test utilities for workbench UI tests.

This module provides fake executors and helper functions used by
tests/gui/test_workbench_ui.py for UI integration testing.
"""

from pathlib import Path


class FakeExecutor:
    """Minimal fake executor for UI testing."""
    verdicts = {}
    max_reworks = -1

    def __init__(self, verdicts=None, max_reworks=-1):
        if verdicts:
            self.verdicts = verdicts
        self.max_reworks = max_reworks

    def __call__(self, shot, bench, cancel=None):
        return {"ok": True, "quality": {"verdict": "pass"}}


class FakeGenerative:
    """Minimal fake generative model for UI testing."""
    def generate(self, *args, **kwargs):
        return {"ok": True, "output": "/tmp/output.jpg"}


def make_clip(target, frames=10, fps=10.0):
    """Create a minimal clip file for testing."""
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    Path(target).write_text(f"clip_{frames}f_{fps}fps")


def make_image(target, size=(64, 64)):
    """Create a minimal image file for testing."""
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    Path(target).write_text(f"image_{size[0]}x{size[1]}")


def fake_ref_analyzer(*args, **kwargs):
    """Fake reference analyzer returning basic analysis."""
    return {"faces": 0, "quality": 0.8, "pose": "frontal"}


def fake_target_analyzer(*args, **kwargs):
    """Fake target analyzer returning basic analysis."""
    return {"faces": 0, "quality": 0.8, "pose": "frontal"}