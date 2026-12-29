"""Fixtures shared by the tests that run a real Blender."""

import shutil
import uuid
from pathlib import Path

import pytest

from furniture_ingest.config import Settings

ROOT = Path(__file__).parent.parent


@pytest.fixture(scope="module")
def blender_settings():
    """Settings pointing at a throwaway folder; skips when Blender is not installed."""
    blender_path = Settings.from_env().blender_path
    if not (Path(blender_path).exists() or shutil.which(blender_path)):
        pytest.skip(f"Blender not found at {blender_path}")
    # Inside the repo (not /tmp) so a Windows Blender can reach it through the D: drive
    work = ROOT / "var" / "test-runs" / uuid.uuid4().hex[:8]
    work.mkdir(parents=True)
    yield Settings(blender_path=blender_path, output_dir=work / "assets", db_path=work / "t.db")
    shutil.rmtree(work, ignore_errors=True)
