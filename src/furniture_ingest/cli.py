"""Command-line interface: ``furniture-ingest <command>``."""

from __future__ import annotations

from typing import Annotated

import typer

from furniture_ingest import __version__
from furniture_ingest.logging import LogFormat, configure_logging

app = typer.Typer(
    help="Catalog data -> validated procedural 3D furniture assets.",
    no_args_is_help=True,
)


@app.callback()
def main(
    log_format: Annotated[LogFormat, typer.Option(help="Log format: console | json.")] = "console",
    log_level: Annotated[str, typer.Option(help="Minimum log level.")] = "INFO",
) -> None:
    configure_logging(log_format, log_level)


@app.command()
def version() -> None:
    """Print the package version."""
    typer.echo(__version__)
