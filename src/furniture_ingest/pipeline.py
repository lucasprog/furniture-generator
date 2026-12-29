"""Pipeline use-cases, shared by the CLI and the HTTP API."""

from __future__ import annotations

import json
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
from furniture_ingest.validation import ValidationReport, evaluate

log = get_logger(__name__)


@dataclass
class IngestSummary:
    source_file: str
    accepted: int = 0
    rejected_rows: int = 0
    errors: list[IngestError] = field(default_factory=list)


def persist_ingest_result(db: Database, result: IngestResult, source_file: str) -> None:
    with db.transaction():
        db.upsert_products(result.products)
        db.clear_ingest_errors(source_file)
        db.add_ingest_errors(result.errors)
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


def ingest_catalog(db: Database, path: Path, metrics: Metrics) -> IngestSummary:
    """Read, normalize and persist one catalog file. Raises CatalogReadError only for the file."""
    with metrics.stage("ingest.read_normalize", source_file=path.name):
        result = normalize_batch(read_catalog(path), source_file=path.name)
    with metrics.stage("ingest.persist", source_file=path.name):
        persist_ingest_result(db, result, path.name)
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

    @property
    def glb(self) -> Path:
        return self.folder / f"{self.sku}.glb"

    @property
    def obj(self) -> Path:
        """Wavefront OBJ; Blender writes the matching .mtl (materials) next to it."""
        return self.folder / f"{self.sku}.obj"

    @property
    def mtl(self) -> Path:
        return self.obj.with_suffix(".mtl")

    @property
    def fbx(self) -> Path:
        """Autodesk FBX for game engines; materials are embedded, so one file."""
        return self.folder / f"{self.sku}.fbx"

    @property
    def thumbnail(self) -> Path:
        return self.folder / "thumbnail.png"

    @property
    def report(self) -> Path:
        return self.folder / "validation_report.json"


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
        "params": {
            key: value
            for key, value in (
                ("shelf_count", product.shelf_count),
                ("variant", product.variant),
                ("leg_style", product.leg_style),
            )
            if value is not None
        },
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
    *,
    thumbnails: bool = True,
) -> list[GenerateOutcome]:
    """Build .blend/.glb/.obj/.fbx (+ thumbnail) per product in one Blender batch; record them."""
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
            items.append(
                {
                    **params,
                    "blend_path": runner.to_blender_path(paths.blend),
                    "glb_path": runner.to_blender_path(paths.glb),
                    "obj_path": runner.to_blender_path(paths.obj),
                    "fbx_path": runner.to_blender_path(paths.fbx),
                    "thumbnail_path": runner.to_blender_path(paths.thumbnail)
                    if thumbnails
                    else None,
                }
            )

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
                    glb_path=str(paths.glb),
                    obj_path=str(paths.obj),
                    fbx_path=str(paths.fbx),
                    thumbnail_path=str(paths.thumbnail) if thumbnails else None,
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


# --------------------------------------------------------------------------- validate
@dataclass
class ValidateOutcome:
    sku: str
    ok: bool  # measured AND passed every error-level check
    report: ValidationReport | None = None
    report_path: Path | None = None
    error: str | None = None  # Blender could not measure the asset


def select_for_validation(
    db: Database, skus: list[str] | None = None, *, force: bool = False
) -> list[Product]:
    if skus:
        return db.list_products(skus=skus)
    products = db.list_products(status="generated")
    if force:
        products += db.list_products(status="validated") + db.list_products(status="invalid")
    return sorted(products, key=lambda p: p.sku)


def _deliverables(asset: Any) -> dict[str, int | None]:
    """Size in bytes of each expected output file (None = no path recorded, 0 = missing)."""
    out: dict[str, int | None] = {}
    for key in ("glb_path", "obj_path", "fbx_path", "thumbnail_path"):
        name = key.removesuffix("_path")
        if asset[key]:
            path = Path(asset[key])
            out[name] = path.stat().st_size if path.exists() else 0
        else:
            out[name] = None
    return out


def validate_assets(
    db: Database,
    settings: Settings,
    runner: Runner,
    metrics: Metrics,
    products: list[Product],
) -> list[ValidateOutcome]:
    """Measure each product's latest asset in Blender, judge it, write a JSON report."""
    outcomes: list[ValidateOutcome] = []
    items, assets = [], {}
    for product in products:
        asset = db.latest_asset(product.sku)
        # Validate what ships: the GLB. Fall back to the .blend for assets without one.
        path = asset and (asset["glb_path"] or asset["blend_path"])
        if not path:
            outcomes.append(ValidateOutcome(product.sku, False, error="no generated asset"))
            continue
        assets[product.sku] = asset
        item = {"sku": product.sku, "path": runner.to_blender_path(Path(path))}
        if asset["glb_path"] and asset["blend_path"]:
            item["topology_path"] = runner.to_blender_path(Path(asset["blend_path"]))
        items.append(item)
    if not items:
        return outcomes

    with metrics.stage("validate.blender_measure", items=len(items)):
        results = runner.run("measure", items)

    with db.transaction(), metrics.stage("validate.judge", items=len(items)):
        for product in products:
            if product.sku not in assets:
                continue
            asset, result = assets[product.sku], results.get(product.sku)
            if result is None or not result.ok:
                error = result.error if result else "no result returned"
                db.update_asset(asset["id"], status="validation_error", error=error)
                log.error("asset_measure_failed", sku=product.sku, error=error)
                outcomes.append(ValidateOutcome(product.sku, False, error=error))
                continue

            facts = {**result.data["facts"], "deliverables": _deliverables(asset)}
            report = evaluate(
                facts,
                product,
                settings,
                asset_id=asset["id"],
                generator_version=asset["generator_version"],
            )
            report_path = AssetPaths.for_sku(settings.output_dir, product.sku).report
            report_path.parent.mkdir(parents=True, exist_ok=True)
            report_path.write_text(report.model_dump_json(indent=2), encoding="utf-8")

            status = "validated" if report.passed else "invalid"
            db.add_asset_checks(product.sku, asset["id"], report.checks)
            timings = {**json.loads(asset["timings"] or "{}"), **result.data.get("timings", {})}
            db.update_asset(
                asset["id"], status=status, report_path=str(report_path), timings=timings
            )
            db.set_product_status(product.sku, status)
            failed = [c.name for c in report.checks if not c.passed]
            log.info("asset_validated", sku=product.sku, status=report.status, failed=failed)
            outcomes.append(ValidateOutcome(product.sku, report.passed, report, report_path))
    return outcomes
