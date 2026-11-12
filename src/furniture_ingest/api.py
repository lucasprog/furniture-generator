"""HTTP API: submit a product, poll its asset status, download the results.

Run:  uv run furniture-ingest serve        (docs at http://127.0.0.1:8000/docs)

Processing happens in a background task after the response is sent. A lock serializes
pipeline runs: Blender is CPU/GPU-heavy and SQLite allows one writer at a time. A
production deployment would replace this with a job queue (Celery/RQ/SQS) and workers.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.responses import FileResponse

from furniture_ingest import __version__
from furniture_ingest.blender import BlenderRunner
from furniture_ingest.config import Settings
from furniture_ingest.db import Database
from furniture_ingest.ingest import normalize_record
from furniture_ingest.logging import get_logger
from furniture_ingest.metrics import Metrics
from furniture_ingest.pipeline import Runner, generate_assets, validate_assets

log = get_logger(__name__)


def process_product(sku: str, settings: Settings, runner: Runner, lock: threading.Lock) -> None:
    """Background job: generate then validate one product. Never raises."""
    with lock:
        db = Database(settings.db_path)
        try:
            products = db.list_products(skus=[sku])
            metrics = Metrics()
            generated = generate_assets(db, settings, runner, metrics, products)
            if generated and generated[0].ok:
                validate_assets(db, settings, runner, metrics, products)
            log.info("api_job_finished", sku=sku, status=db.product_status(sku))
        except Exception:  # noqa: BLE001 - a background job must record, not crash
            log.exception("api_job_crashed", sku=sku)
            db.set_product_status(sku, "error")
        finally:
            db.close()


def create_app(
    settings: Settings | None = None,
    runner_factory: Callable[[Settings], Runner] | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    runner_factory = runner_factory or BlenderRunner
    lock = threading.Lock()
    app = FastAPI(title="furniture-ingest", version=__version__)

    def open_db() -> Database:
        return Database(settings.db_path)

    def asset_file(sku: str, column: str, media_type: str) -> FileResponse:
        db = open_db()
        try:
            asset = db.latest_asset(sku)
        finally:
            db.close()
        if asset is None or not asset[column] or not Path(asset[column]).exists():
            raise HTTPException(404, f"no {column.removesuffix('_path')} for '{sku}' yet")
        return FileResponse(asset[column], media_type=media_type)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.post("/products", status_code=202)
    def submit_product(record: dict[str, Any], background: BackgroundTasks) -> dict[str, Any]:
        """Submit one catalog record (same fields as a JSON catalog row). Invalid records
        get a 422 with every field error; valid ones are queued for generation."""
        outcome = normalize_record(record, source_file="api", source_row=1)
        if isinstance(outcome, list):
            raise HTTPException(
                422,
                detail=[e.model_dump(include={"field", "code", "message", "suggestion"})
                        for e in outcome],
            )  # fmt: skip
        db = open_db()
        try:
            db.upsert_product(outcome)
            db.set_product_status(outcome.sku, "queued")
        finally:
            db.close()
        background.add_task(process_product, outcome.sku, settings, runner_factory(settings), lock)
        log.info("api_product_queued", sku=outcome.sku)
        return {"sku": outcome.sku, "status": "queued", "status_url": f"/products/{outcome.sku}"}

    @app.get("/products/{sku}")
    def product_status(sku: str) -> dict[str, Any]:
        db = open_db()
        try:
            product = db.get_product(sku)
            if product is None:
                raise HTTPException(404, f"unknown sku '{sku}'")
            asset = db.latest_asset(sku)
            checks = db.asset_checks(asset["id"]) if asset else []
            status = db.product_status(sku)
        finally:
            db.close()
        body: dict[str, Any] = {
            "sku": sku,
            "status": status,
            "category": product.category.value,
            "dimensions_m": product.dimensions.model_dump(),
            "asset": None,
        }
        if asset:
            body["asset"] = {
                "id": asset["id"],
                "status": asset["status"],
                "triangle_count": asset["triangle_count"],
                "attempts": asset["attempts"],
                "error": asset["error"],
                "timings_s": json.loads(asset["timings"] or "{}"),
                "failed_checks": [
                    {
                        "check": c["check_name"],
                        "severity": c["code"],
                        "message": c["message"],
                        "suggestion": c["suggestion"],
                    }
                    for c in checks
                    if not c["passed"]
                ],  # fmt: skip
                "links": {
                    "glb": f"/products/{sku}/glb",
                    "thumbnail": f"/products/{sku}/thumbnail",
                    "report": f"/products/{sku}/report",
                },
            }
        return body

    @app.get("/products/{sku}/report")
    def product_report(sku: str) -> FileResponse:
        return asset_file(sku, "report_path", "application/json")

    @app.get("/products/{sku}/glb")
    def product_glb(sku: str) -> FileResponse:
        return asset_file(sku, "glb_path", "model/gltf-binary")

    @app.get("/products/{sku}/thumbnail")
    def product_thumbnail(sku: str) -> FileResponse:
        return asset_file(sku, "thumbnail_path", "image/png")

    return app
