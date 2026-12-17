from pathlib import Path

import pytest
from typer.testing import CliRunner

from furniture_ingest.cli import app
from furniture_ingest.db import Database
from furniture_ingest.ingest import normalize_record
from furniture_ingest.metrics import Metrics
from furniture_ingest.models import Product
from furniture_ingest.pipeline import ingest_catalog

SAMPLES = Path(__file__).parent.parent / "data" / "samples"


@pytest.fixture
def db():
    database = Database(":memory:")
    yield database
    database.close()


def _product(**overrides) -> Product:
    record = {"sku": "T-1", "name": "Table", "category": "table", "unit": "cm"}
    record.update({"width": 120, "depth": 60, "height": 75, **overrides})
    product = normalize_record(record, source_file="f.json", source_row=1)
    assert isinstance(product, Product)
    return product


def test_upsert_roundtrip_and_evidence_history(db):
    first = db.upsert_product(_product())
    second = db.upsert_product(_product(width=140))
    assert first == second  # same SKU -> same product row

    stored = db.get_product("T-1")
    assert stored is not None
    assert stored.dimensions.width == pytest.approx(1.4)
    assert stored.evidence.raw_width == "140"
    count = db.conn.execute("SELECT COUNT(*) FROM source_evidence").fetchone()[0]
    assert count == 2  # both observations kept


def test_status_and_asset_lifecycle(db):
    db.upsert_product(_product())
    assert db.product_status("T-1") == "ingested"
    asset_id = db.create_asset("T-1", generator_version="1", params={"a": 1})
    db.update_asset(asset_id, status="generated", triangle_count=120, timings={"gen": 1.5})
    row = db.latest_asset("T-1")
    assert row["status"] == "generated"
    assert row["triangle_count"] == 120
    with pytest.raises(ValueError):
        db.update_asset(asset_id, not_a_column=1)


def test_ingest_catalog_persists_errors(db):
    summary = ingest_catalog(db, SAMPLES / "catalog.json", Metrics())
    assert summary.accepted == 6
    assert len(db.list_products()) == 6
    errors = db.ingest_errors_for("CHR-BAD-UNIT")
    assert {e["check_name"] for e in errors} == {"width", "depth", "height"}
    assert all(e["suggestion"] for e in errors)


def test_cli_ingest(tmp_path):
    db_file = tmp_path / "t.db"
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "ingest",
            str(SAMPLES / "catalog.json"),
            str(SAMPLES / "catalog.csv"),
            "--db",
            str(db_file),
        ],
    )
    assert result.exit_code == 0, result.output
    assert "Total: 9 accepted, 6 rejected rows, 0 unreadable" in result.stdout

    strict = runner.invoke(
        app, ["ingest", str(SAMPLES / "catalog.csv"), "--db", str(db_file), "--strict"]
    )
    assert strict.exit_code == 2

    missing = runner.invoke(app, ["ingest", str(tmp_path / "nope.json"), "--db", str(db_file)])
    assert missing.exit_code == 1


def test_nested_transaction_is_all_or_nothing(db):
    with pytest.raises(RuntimeError), db.transaction():
        db.upsert_product(_product(sku="A-1"))  # nested transaction: must not commit alone
        raise RuntimeError("crash after the first write")
    assert db.get_product("A-1") is None

    with db.transaction():
        db.upsert_product(_product(sku="A-1"))
        db.upsert_product(_product(sku="A-2"))
    assert len(db.list_products()) == 2


def test_variant_and_leg_style_roundtrip(db):
    record = {"category": "chair", "width": 60, "depth": 55, "height": 90,
              "variant": "armchair", "leg_style": "square"}  # fmt: skip
    db.upsert_product(_product(**record))
    stored = db.get_product("T-1")
    assert (stored.variant, stored.leg_style) == ("armchair", "square")


def test_old_database_gets_new_columns(tmp_path):
    """A database created before variant/leg_style/obj/fbx existed is upgraded in place."""
    import sqlite3

    path = tmp_path / "old.db"
    Database(path).close()
    old = sqlite3.connect(path)  # turn it back into the old schema
    old.executescript(
        "ALTER TABLE products DROP COLUMN variant;"
        "ALTER TABLE products DROP COLUMN leg_style;"
        "ALTER TABLE generated_assets DROP COLUMN obj_path;"
        "ALTER TABLE generated_assets DROP COLUMN fbx_path;"
    )
    old.close()
    database = Database(path)
    try:
        expected = [
            ("products", "variant"),
            ("products", "leg_style"),
            ("generated_assets", "obj_path"),
            ("generated_assets", "fbx_path"),
        ]
        for table, column in expected:
            names = {r["name"] for r in database.conn.execute(f"PRAGMA table_info({table})")}
            assert column in names, (table, column)
    finally:
        database.close()
