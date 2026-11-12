"""Pipeline use-cases, shared by the CLI and the HTTP API."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from furniture_ingest.blender.runner import ItemResult
from furniture_ingest.blender_side.layouts import GENERATOR_VERSION
from furniture_ingest.config import Settings
from furniture_ingest.db import Database
from furniture_ingest.ingest import IngestResult, normalize_batch, read_catalog
from furniture_ingest.logging import get_logger
from furniture_ingest.metrics import Metrics
from furniture_ingest.models import IngestError, Product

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


# --------------------------------------------------------------------------- generate
class Runner(Protocol):
    """What the pipeline needs from BlenderRunner (lets tests use a fake, no Blender)."""

    def to_blender_path(self, path: Path) -> str: ...

    def run(self, action: str, items: list[dict[str, Any]]) -> dict[str, ItemResult]: ...


@dataclass
class AssetPaths:
    """Where every file of one product's asset lives (host paths)."""

    folder: Path

    @classmethod
    def for_sku(cls, output_dir: Path, sku: str) -> AssetPaths:
        return cls(output_dir / sku)

    @property
    def sku(self) -> str:
        return self.folder.name

    @property
    def blend(self) -> Path:
        return self.folder / f"{self.sku}.blend"


@dataclass
class GenerateOutcome:
    sku: str
    asset_id: int
    ok: bool
    triangle_count: int | None = None
    attempts: int = 1
    error: str | None = None


def generation_params(product: Product) -> dict[str, Any]:
    """Everything that determines the geometry. Stored with the asset for reproducibility."""
    return {
        "sku": product.sku,
        "category": product.category.value,
        "dimensions": list(product.dimensions.as_tuple()),
        "params": {"shelf_count": product.shelf_count} if product.shelf_count else {},
        "material": product.material,
        "color": product.color,
        "generator_version": GENERATOR_VERSION,
    }


def select_products(
    db: Database, skus: list[str] | None = None, *, force: bool = False
) -> list[Product]:
    """Explicit SKUs, or every product not generated yet (or all of them with force)."""
    if skus:
        return db.list_products(skus=skus)
    return db.list_products() if force else db.list_products(status="ingested")


def generate_assets(
    db: Database,
    settings: Settings,
    runner: Runner,
    metrics: Metrics,
    products: list[Product],
) -> list[GenerateOutcome]:
    """Build one .blend per product in a single Blender batch and record the results."""
    if not products:
        return []
    items, asset_ids = [], {}
    with db.transaction():  # one commit for the whole batch
        for product in products:
            params = generation_params(product)
            paths = AssetPaths.for_sku(settings.output_dir, product.sku)
            asset_ids[product.sku] = db.create_asset(
                product.sku, generator_version=GENERATOR_VERSION, params=params
            )
            items.append({**params, "blend_path": runner.to_blender_path(paths.blend)})

    with metrics.stage("generate.blender_batch", items=len(items)):
        results = runner.run("generate", items)

    outcomes = []
    with db.transaction():
        for product in products:
            sku, asset_id = product.sku, asset_ids[product.sku]
            result = results.get(sku) or ItemResult(sku, False, 0, {"error": "no result returned"})
            paths = AssetPaths.for_sku(settings.output_dir, sku)
            if result.ok:
                db.update_asset(
                    asset_id,
                    status="generated",
                    blend_path=str(paths.blend),
                    triangle_count=result.data["triangle_count"],
                    timings=result.data.get("timings", {}),
                    attempts=result.attempts,
                )
                db.set_product_status(sku, "generated")
                log.info("asset_generated", sku=sku, triangles=result.data["triangle_count"])
            else:
                db.update_asset(
                    asset_id, status="failed", error=result.error, attempts=result.attempts
                )
                db.set_product_status(sku, "generation_failed")
                log.error("asset_generation_failed", sku=sku, error=result.error)
            outcomes.append(
                GenerateOutcome(
                    sku=sku,
                    asset_id=asset_id,
                    ok=result.ok,
                    triangle_count=result.data.get("triangle_count"),
                    attempts=result.attempts,
                    error=result.error,
                )
            )
    return outcomes
