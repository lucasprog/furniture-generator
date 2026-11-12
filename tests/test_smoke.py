from typer.testing import CliRunner

from furniture_ingest import __version__
from furniture_ingest.cli import app
from furniture_ingest.config import Settings


def test_cli_version() -> None:
    result = CliRunner().invoke(app, ["version"])
    assert result.exit_code == 0
    assert __version__ in result.stdout


def test_settings_from_env(monkeypatch) -> None:
    monkeypatch.setenv("FI_BBOX_REL_TOLERANCE", "0.05")
    assert Settings.from_env().bbox_rel_tolerance == 0.05
