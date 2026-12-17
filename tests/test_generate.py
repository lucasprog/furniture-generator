"""Generation bookkeeping and retry logic, tested with fakes (no Blender)."""

from pathlib import Path

import pytest

from furniture_ingest.blender.runner import BlenderError, BlenderRunner, ItemResult
from furniture_ingest.config import Settings
from furniture_ingest.db import Database
from furniture_ingest.ingest import normalize_record
from furniture_ingest.metrics import Metrics
from furniture_ingest.pipeline import generate_assets, select_products


class FakeRunner:
    """Pretends to be Blender: succeeds for every SKU except those in `fail`."""

    def __init__(self, fail: set[str] = frozenset()):
        self.fail = fail
        self.calls: list[tuple[str, list[dict]]] = []

    def to_blender_path(self, path: Path) -> str:
        return str(path)

    def run(self, action, items):
        self.calls.append((action, items))
        return {
            i["sku"]: ItemResult(i["sku"], False, 3, {"error_type": "ValueError", "error": "bad"})
            if i["sku"] in self.fail
            else ItemResult(i["sku"], True, 1, {"triangle_count": 100, "timings": {"x": 0.1}})
            for i in items
        }


@pytest.fixture
def db():
    database = Database(":memory:")
    for sku, cat in [("T-1", "table"), ("C-1", "chair")]:
        record = {"sku": sku, "name": sku, "category": cat, "unit": "m"}
        record.update({"width": 0.5, "depth": 0.5, "height": 0.8})
        database.upsert_product(normalize_record(record, source_file="f", source_row=1))
    yield database
    database.close()


def test_generate_records_success_and_failure(db, tmp_path):
    settings = Settings(output_dir=tmp_path)
    runner = FakeRunner(fail={"C-1"})
    outcomes = generate_assets(db, settings, runner, Metrics(), select_products(db))

    assert {o.sku: o.ok for o in outcomes} == {"T-1": True, "C-1": False}
    assert len(runner.calls) == 1  # one Blender batch for all products
    sent = next(i for i in runner.calls[0][1] if i["sku"] == "T-1")
    assert sent["dimensions"] == [0.5, 0.5, 0.8]
    assert sent["blend_path"].endswith("T-1.blend")

    ok, bad = db.latest_asset("T-1"), db.latest_asset("C-1")
    assert (ok["status"], ok["triangle_count"]) == ("generated", 100)
    assert (bad["status"], bad["attempts"]) == ("failed", 3)
    assert "bad" in bad["error"]
    assert db.product_status("T-1") == "generated"
    assert db.product_status("C-1") == "generation_failed"
    # Already-generated products are skipped unless forced.
    assert [p.sku for p in select_products(db)] == []
    assert len(select_products(db, force=True)) == 2


# --------------------------------------------------------------------------- retries
class ScriptedRunner(BlenderRunner):
    """BlenderRunner whose Blender process is replaced by a script of outcomes."""

    def __init__(self, script, retries=2):
        settings = Settings(blender_path="/usr/bin/blender", blender_retries=retries)
        self.settings, self.executable, self._windows = settings, "blender", False
        self.script = list(script)
        self.batches: list[list[str]] = []

    def _run_once(self, action, items):
        self.batches.append([i["sku"] for i in items])
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return [step(i["sku"]) for i in items]


def ok(sku):
    return {"sku": sku, "ok": True}


def io_error_for(bad):
    def step(sku):
        if sku == bad:
            return {"sku": sku, "ok": False, "error_type": "PermissionError", "error": "locked"}
        return ok(sku)

    return step


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr("furniture_ingest.blender.runner.time.sleep", lambda s: None)


def test_process_crash_is_retried_for_the_whole_batch():
    runner = ScriptedRunner([BlenderError("crash"), ok])
    results = runner.run("generate", [{"sku": "A"}, {"sku": "B"}])
    assert all(r.ok and r.attempts == 2 for r in results.values())
    assert runner.batches == [["A", "B"], ["A", "B"]]


def test_only_the_failed_item_is_retried():
    runner = ScriptedRunner([io_error_for("B"), ok])
    results = runner.run("generate", [{"sku": "A"}, {"sku": "B"}])
    assert runner.batches == [["A", "B"], ["B"]]
    assert (results["A"].attempts, results["B"].attempts) == (1, 2)
    assert results["B"].ok


def test_deterministic_errors_are_not_retried():
    def value_error(sku):
        return {"sku": sku, "ok": False, "error_type": "ValueError", "error": "no layout"}

    runner = ScriptedRunner([value_error])
    results = runner.run("generate", [{"sku": "A"}])
    assert runner.batches == [["A"]]
    assert results["A"].error == "ValueError: no layout"


def test_gives_up_after_max_attempts():
    runner = ScriptedRunner([BlenderError("crash")] * 3, retries=2)
    results = runner.run("generate", [{"sku": "A"}])
    assert len(runner.batches) == 3
    assert not results["A"].ok and "crash" in results["A"].error


def test_generate_sends_glb_and_optional_thumbnail_paths(db, tmp_path):
    settings = Settings(output_dir=tmp_path)
    runner = FakeRunner()
    generate_assets(db, settings, runner, Metrics(), select_products(db), thumbnails=False)
    item = next(i for i in runner.calls[0][1] if i["sku"] == "T-1")
    assert item["glb_path"].endswith("T-1.glb")
    assert item["thumbnail_path"] is None
    asset = db.latest_asset("T-1")
    assert asset["glb_path"].endswith("T-1.glb")
    assert asset["thumbnail_path"] is None


def test_variant_and_leg_style_reach_blender():
    from furniture_ingest.models import Product
    from furniture_ingest.pipeline import generation_params

    record = {"sku": "AC-1", "name": "Armchair", "category": "chair", "unit": "cm",
              "width": 60, "depth": 55, "height": 90, "variant": "armchair",
              "leg_style": "turned"}  # fmt: skip
    product = normalize_record(record, source_file="f", source_row=1)
    assert isinstance(product, Product)
    assert generation_params(product)["params"] == {"variant": "armchair", "leg_style": "turned"}
