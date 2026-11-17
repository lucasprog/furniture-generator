"""Command-line interface: ``furniture-ingest <command>``."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer

from furniture_ingest import __version__
from furniture_ingest.blender import BlenderError, BlenderRunner
from furniture_ingest.config import Settings
from furniture_ingest.db import Database
from furniture_ingest.html_report import write_html
from furniture_ingest.ingest import CatalogReadError
from furniture_ingest.logging import LogFormat, configure_logging, get_logger
from furniture_ingest.metrics import Metrics
from furniture_ingest.pipeline import (
    generate_assets,
    ingest_catalog,
    select_for_validation,
    select_products,
    validate_assets,
)
from furniture_ingest.reporting import build_report, format_report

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


@app.command()
def generate(
    skus: Annotated[
        list[str] | None, typer.Argument(help="SKUs to generate (default: all not yet generated).")
    ] = None,
    force: Annotated[bool, typer.Option(help="Regenerate every product.")] = False,
    thumbnails: Annotated[
        bool, typer.Option(help="Render a PNG thumbnail per asset (slowest step).")
    ] = True,
    db_path: DbOption = None,
) -> None:
    """Build each product's 3D model in headless Blender: .blend, .glb and thumbnail."""
    settings = Settings.from_env()
    db = _open_db(db_path)
    try:
        products = select_products(db, skus, force=force)
        if not products:
            typer.echo("Nothing to generate (use --force to regenerate everything).")
            return
        runner = BlenderRunner(settings)
        try:
            runner.check_available()
        except BlenderError as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(1) from exc

        metrics = Metrics()
        outcomes = generate_assets(db, settings, runner, metrics, products, thumbnails=thumbnails)
    finally:
        db.close()

    for o in outcomes:
        status = f"ok   {o.triangle_count:>6} tris" if o.ok else f"FAIL {o.error}"
        typer.echo(f"{o.sku:<16} {status}  (attempts: {o.attempts})")
    failed = sum(not o.ok for o in outcomes)
    typer.echo(f"Generated {len(outcomes) - failed}/{len(outcomes)}")
    log.info("generate_finished", failed=failed, metrics=metrics.summary())
    if failed:
        raise typer.Exit(1)


@app.command()
def validate(
    skus: Annotated[
        list[str] | None, typer.Argument(help="SKUs to validate (default: all generated).")
    ] = None,
    force: Annotated[bool, typer.Option(help="Re-validate already validated assets.")] = False,
    db_path: DbOption = None,
) -> None:
    """Measure each generated asset in Blender and check it against the product data."""
    settings = Settings.from_env()
    db = _open_db(db_path)
    try:
        products = select_for_validation(db, skus, force=force)
        if not products:
            typer.echo("Nothing to validate (use --force to re-validate).")
            return
        runner = BlenderRunner(settings)
        try:
            runner.check_available()
        except BlenderError as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(1) from exc
        metrics = Metrics()
        outcomes = validate_assets(db, settings, runner, metrics, products)
    finally:
        db.close()

    for o in outcomes:
        if o.report is None:
            typer.echo(f"{o.sku:<16} ERROR {o.error}")
            continue
        typer.echo(f"{o.sku:<16} {o.report.status.upper():<5} -> {o.report_path}")
        for c in o.report.checks:
            if not c.passed:
                typer.echo(f"    [{c.severity}] {c.name}: {c.message}")
                if c.suggestion:
                    typer.echo(f"        fix: {c.suggestion}")
    failed = sum(not o.ok for o in outcomes)
    typer.echo(f"Valid {len(outcomes) - failed}/{len(outcomes)}")
    log.info("validate_finished", failed=failed, metrics=metrics.summary())
    if failed:
        raise typer.Exit(1)


@app.command()
def report(
    json_out: Annotated[
        Path | None, typer.Option("--json", help="Also write the full report to this JSON file.")
    ] = None,
    html_out: Annotated[
        Path | None,
        typer.Option(
            "--html", help="Also write a self-contained HTML page (thumbnails, failures, timings)."
        ),
    ] = None,
    db_path: DbOption = None,
) -> None:
    """Summarize the pipeline: status per product, failures with fixes, stage timings."""
    db = _open_db(db_path)
    try:
        data = build_report(db)
    finally:
        db.close()
    typer.echo(format_report(data))
    if json_out:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        json_out.write_text(json.dumps(data, indent=2), encoding="utf-8")
        typer.echo(f"\nFull report written to {json_out}")
    if html_out:
        write_html(data, html_out)
        typer.echo(f"\nHTML report written to {html_out}")


@app.command()
def serve(
    host: Annotated[str, typer.Option(help="Interface to bind.")] = "127.0.0.1",
    port: Annotated[int, typer.Option(help="Port to listen on.")] = 8000,
) -> None:
    """Start the HTTP API (needs the 'api' extra: uv sync --extra api)."""
    try:
        import uvicorn

        from furniture_ingest.api import create_app
    except ImportError as exc:
        typer.echo("The API needs extra packages: uv sync --extra api", err=True)
        raise typer.Exit(1) from exc
    uvicorn.run(create_app(), host=host, port=port)
