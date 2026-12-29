from pathlib import Path

from typer.testing import CliRunner

from furniture_ingest.cli import app
from furniture_ingest.config import Settings
from furniture_ingest.db import Database
from furniture_ingest.html_report import write_html
from furniture_ingest.metrics import Metrics
from furniture_ingest.pipeline import generate_assets, ingest_catalog, validate_assets
from furniture_ingest.reporting import build_report, format_report
from tests.test_validation import GOOD_FACTS, MeasuringFakeRunner

SAMPLES = Path(__file__).parent.parent / "data" / "samples"


def test_report_counts_failures_and_timings(tmp_path):
    db = Database(":memory:")
    ingest_catalog(db, SAMPLES / "catalog.csv", Metrics())  # 3 products, 2 rejected rows
    settings = Settings(output_dir=tmp_path)
    facts = {
        sku: {**GOOD_FACTS, "bbox_min": [-w / 2, -d / 2, 0], "bbox_max": [w / 2, d / 2, h]}
        for sku, (w, d, h) in {
            "DSK-WHT-120": (1.2, 0.6, 0.74),
            "SHF-OAK-3": (1.0, 0.35, 0.9),
            "SOF-BLU-2S": (1.5748, 0.8636, 0.8382),
        }.items()
    }
    facts["SOF-BLU-2S"]["non_manifold_edges"] = 7
    runner = MeasuringFakeRunner(facts)
    generate_assets(db, settings, runner, Metrics(), db.list_products())
    for product in db.list_products():  # the fake runner writes no files
        asset = db.latest_asset(product.sku)
        for key in ("glb_path", "obj_path", "fbx_path", "thumbnail_path"):
            Path(asset[key]).parent.mkdir(parents=True, exist_ok=True)
            Path(asset[key]).write_bytes(b"x")
    validate_assets(db, settings, runner, Metrics(), db.list_products())

    report = build_report(db)
    assert report["products_by_status"] == {"invalid": 1, "validated": 2}
    sofa = next(p for p in report["products"] if p["sku"] == "SOF-BLU-2S")
    assert [c["check"] for c in sofa["failed_checks"]] == ["mesh_is_manifold"]
    assert "Non Manifold" in sofa["failed_checks"][0]["suggestion"]
    assert len(report["rejected_records"]) == 4
    assert report["stage_timings_s"]["x"]["count"] == 3  # FakeRunner's fake stage

    text = format_report(report)
    assert "SOF-BLU-2S" in text and "mesh_is_manifold" in text
    assert "furlongs" in text


def test_reingesting_a_file_does_not_duplicate_its_errors():
    db = Database(":memory:")
    for _ in range(2):
        ingest_catalog(db, SAMPLES / "catalog.csv", Metrics())
    assert len(build_report(db)["rejected_records"]) == 4
    assert len(db.list_products()) == 3


def test_cli_report_writes_json(tmp_path):
    db_file = tmp_path / "r.db"
    runner = CliRunner()
    runner.invoke(app, ["ingest", str(SAMPLES / "catalog.json"), "--db", str(db_file)])
    out = tmp_path / "report.json"
    result = runner.invoke(app, ["report", "--db", str(db_file), "--json", str(out)])
    assert result.exit_code == 0, result.output
    assert "ingested" in result.stdout
    assert out.exists()


def _report_with(products, rejected=(), timings=None):
    return {
        "generated_at": "2026-11-17T00:00:00+00:00",
        "products_by_status": {},
        "products": products,
        "rejected_records": list(rejected),
        "stage_timings_s": timings or {},
    }


def _product(sku, status, **extra):
    return {
        "sku": sku, "name": f"<b>{sku}</b>", "category": "chair", "status": status,
        "dimensions_m": [0.45, 0.5, 0.8], "generator_version": "1.1.0", "triangles": 1032,
        "checks_total": 11, "checks_passed": 11, "attempts": 1, "glb": None, "thumbnail": None,
        "report": None, "error": None, "failed_checks": [], **extra,
    }  # fmt: skip


def test_html_report_is_self_contained_and_escaped(tmp_path):
    thumb = tmp_path / "assets" / "A" / "thumbnail.png"
    thumb.parent.mkdir(parents=True)
    thumb.write_bytes(b"\x89PNG fake")
    glb = thumb.parent / "A.glb"
    glb.write_bytes(b"glb")
    failing = _product(
        "B",
        "invalid",
        checks_passed=10,
        failed_checks=[{"check": "mesh_is_manifold", "severity": "error",
                        "message": "7 non-manifold edge(s)", "suggestion": "Merge by Distance"}],
    )  # fmt: skip
    report = _report_with(
        [_product("A", "validated", thumbnail=str(thumb), glb=str(glb)), failing],
        rejected=[{"source_file": "c.csv", "source_row": 3, "sku": None, "check_name": "unit",
                   "code": "invalid", "message": "unknown unit 'furlongs'", "suggestion": None}],
        timings={"blender.render_thumbnail": {"count": 2, "avg": 0.5, "max": 0.6},
                 "blender.build": {"count": 2, "avg": 0.02, "max": 0.03}},
    )  # fmt: skip
    out = write_html(report, tmp_path / "out" / "report.html")
    page = out.read_text(encoding="utf-8")

    assert page.startswith("<!DOCTYPE html>")
    assert "data:image/png;base64," in page  # thumbnail embedded, not linked
    assert 'href="../assets/A/A.glb"' in page  # links relative to the HTML file
    assert "&lt;b&gt;A&lt;/b&gt;" in page and "<b>A</b>" not in page  # catalog text escaped
    assert "mesh_is_manifold" in page and "Merge by Distance" in page
    assert "furlongs" in page
    assert page.index("<h3>B</h3>") < page.index("<h3>A</h3>")  # failing products first
    assert "blender.render_thumbnail</strong> takes" in page  # slowest stage headline
    assert "http://" not in page and "https://" not in page  # no external resources


def test_html_report_handles_an_empty_database(tmp_path):
    page = write_html(_report_with([]), tmp_path / "r.html").read_text(encoding="utf-8")
    assert "No products yet" in page and "No timings recorded yet" in page


def test_cli_report_writes_html(tmp_path):
    db_file = tmp_path / "r.db"
    runner = CliRunner()
    runner.invoke(app, ["ingest", str(SAMPLES / "catalog.json"), "--db", str(db_file)])
    out = tmp_path / "report.html"
    result = runner.invoke(app, ["report", "--db", str(db_file), "--html", str(out)])
    assert result.exit_code == 0, result.output
    assert "Not generated yet" in out.read_text(encoding="utf-8")
