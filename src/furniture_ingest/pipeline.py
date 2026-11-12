"""Pipeline use-cases, shared by the CLI and the HTTP API."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from furniture_ingest.db import Database
from furniture_ingest.ingest import IngestResult, normalize_batch, read_catalog
from furniture_ingest.logging import get_logger
from furniture_ingest.metrics import Metrics
from furniture_ingest.models import IngestError

log = get_logger(__name__)


@dataclass
class IngestSummary:
    source_file: str
    accepted: int = 0
    rejected_rows: int = 0
    errors: list[IngestError] = field(default_factory=list)


def persist_ingest_result(db: Database, result: IngestResult) -> None:
    db.upsert_products(result.products)
    for product in result.products:
        log.info(
            "product_ingested",
            sku=product.sku,
            category=product.category.value,
            dims_m=product.dimensions.as_tuple(),
        )
    for error in result.errors:
        log.warning(
            "record_rejected",
            source_file=error.source_file,
            row=error.source_row,
            sku=error.sku,
            field=error.field,
            code=error.code,
            reason=error.message,
        )
    db.add_ingest_errors(result.errors)


def ingest_catalog(db: Database, path: Path, metrics: Metrics) -> IngestSummary:
    """Read, normalize and persist one catalog file. Raises CatalogReadError only for the file."""
    with metrics.stage("ingest.read_normalize", source_file=path.name):
        result = normalize_batch(read_catalog(path), source_file=path.name)
    with metrics.stage("ingest.persist", source_file=path.name):
        persist_ingest_result(db, result)
    return IngestSummary(
        source_file=path.name,
        accepted=len(result.products),
        rejected_rows=result.rejected_rows,
        errors=result.errors,
    )
