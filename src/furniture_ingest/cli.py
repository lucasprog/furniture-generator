"""Command-line interface: ``furniture-ingest <command>``."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from furniture_ingest import __version__
from furniture_ingest.config import Settings
from furniture_ingest.db import Database
from furniture_ingest.ingest import CatalogReadError
from furniture_ingest.logging import LogFormat, configure_logging, get_logger
from furniture_ingest.metrics import Metrics
from furniture_ingest.pipeline import ingest_catalog

app = typer.Typer(
    help="Catalog data -> validated procedural 3D furniture assets.",
    no_args_is_help=True,
)
log = get_logger("cli")

DbOption = Annotated[
    Path | None, typer.Option("--db", help="SQLite path (default: $FI_DB_PATH or var/furniture.db)")
]


def _open_db(db_path: Path | None) -> Database:
    return Database(db_path or Settings.from_env().db_path)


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


@app.command()
def ingest(
    catalogs: Annotated[list[Path], typer.Argument(help="Catalog files (.json or .csv).")],
    db_path: DbOption = None,
    strict: Annotated[
        bool, typer.Option(help="Exit with code 2 if any record was rejected (useful in CI).")
    ] = False,
) -> None:
    """Read catalogs, normalize to meters, validate fields and store products in SQLite."""
    db = _open_db(db_path)
    metrics = Metrics()
    accepted = rejected = unreadable = 0
    try:
        for path in catalogs:
            try:
                summary = ingest_catalog(db, path, metrics)
            except CatalogReadError as exc:
                unreadable += 1
                log.error("catalog_unreadable", path=str(path), error=str(exc))
                continue
            accepted += summary.accepted
            rejected += summary.rejected_rows
            typer.echo(
                f"{summary.source_file}: {summary.accepted} accepted, "
                f"{summary.rejected_rows} rejected rows"
            )
            for e in summary.errors:
                hint = f"  -> {e.suggestion}" if e.suggestion else ""
                typer.echo(f"  row {e.source_row} [{e.sku or '?'}] {e.field}: {e.message}{hint}")
    finally:
        db.close()

    typer.echo(f"Total: {accepted} accepted, {rejected} rejected rows, {unreadable} unreadable")
    log.info("ingest_finished", accepted=accepted, rejected=rejected, metrics=metrics.summary())
    if unreadable:
        raise typer.Exit(1)
    if strict and rejected:
        raise typer.Exit(2)
