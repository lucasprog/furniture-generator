"""End-to-end test with a REAL Blender: ingest -> generate -> validate -> inspect the GLB.

Run with:  uv run pytest -m blender
Skipped automatically when Blender is not installed (FI_BLENDER_PATH).
"""

import json
import shutil
import struct
import uuid
from pathlib import Path

import pytest

from furniture_ingest.blender import BlenderRunner
from furniture_ingest.config import Settings
from furniture_ingest.db import Database
from furniture_ingest.metrics import Metrics
from furniture_ingest.pipeline import generate_assets, ingest_catalog, validate_assets
from furniture_ingest.validation import evaluate

pytestmark = pytest.mark.blender

ROOT = Path(__file__).parent.parent
CATALOG = [
    {"sku": "IT-TABLE", "name": "Test Table", "category": "table",
     "width": 140, "depth": 80, "height": 74, "unit": "cm", "material": "oak"},
    {"sku": "IT-SOFA", "name": "Test Sofa", "category": "sofa",
     "width": 72, "depth": 35, "height": 33, "unit": "in", "material": "fabric",
     "color": "#2F4A6D"},
    {"sku": "IT-ARMCHAIR", "name": "Test Armchair", "category": "chair", "variant": "armchair",
     "leg_style": "turned", "width": 62, "depth": 58, "height": 88, "unit": "cm",
     "material": "walnut"},
    {"sku": "IT-BAD", "name": "Bad Row", "category": "table", "unit": "cm"},
]  # fmt: skip


def read_glb(path: Path) -> dict:
    """Parse a .glb's JSON chunk with the stdlib only - an independent check of the
    exporter's output that does not rely on Blender's own importer."""
    data = path.read_bytes()
    magic, version, _length = struct.unpack_from("<4sII", data, 0)
    assert magic == b"glTF" and version == 2
    chunk_length, chunk_type = struct.unpack_from("<I4s", data, 12)
    assert chunk_type == b"JSON"
    return json.loads(data[20 : 20 + chunk_length])


@pytest.fixture(scope="module")
def pipeline_run():
    settings = Settings.from_env()
    if not (Path(settings.blender_path).exists() or shutil.which(settings.blender_path)):
        pytest.skip(f"Blender not found at {settings.blender_path}")
    # Inside the repo (not /tmp) so a Windows Blender can reach it through D:\...
    work = ROOT / "var" / "test-runs" / uuid.uuid4().hex[:8]
    work.mkdir(parents=True)
    settings = Settings(
        blender_path=settings.blender_path, output_dir=work / "assets", db_path=work / "t.db"
    )
    catalog = work / "catalog.json"
    catalog.write_text(json.dumps(CATALOG))

    db = Database(settings.db_path)
    runner = BlenderRunner(settings, work_dir=work / "jobs")
    metrics = Metrics()
    summary = ingest_catalog(db, catalog, metrics)
    generated = generate_assets(db, settings, runner, metrics, db.list_products())
    validated = validate_assets(db, settings, runner, metrics, db.list_products())
    yield {
        "settings": settings,
        "db": db,
        "runner": runner,
        "summary": summary,
        "generated": generated,
        "validated": validated,
        "work": work,
    }
    db.close()
    shutil.rmtree(work, ignore_errors=True)


def test_bad_row_rejected_good_rows_pass(pipeline_run):
    assert pipeline_run["summary"].accepted == 3
    assert pipeline_run["summary"].rejected_rows == 1
    assert all(o.ok for o in pipeline_run["generated"])
    for outcome in pipeline_run["validated"]:
        failed = [c.name for c in outcome.report.checks if not c.passed]
        assert outcome.ok, f"{outcome.sku} failed {failed}"


def test_deliverables_exist(pipeline_run):
    db = pipeline_run["db"]
    for sku in ("IT-TABLE", "IT-SOFA", "IT-ARMCHAIR"):
        asset = db.latest_asset(sku)
        for key in (
            "blend_path",
            "glb_path",
            "obj_path",
            "fbx_path",
            "thumbnail_path",
            "report_path",
        ):
            assert Path(asset[key]).stat().st_size > 0, (sku, key)
        assert db.product_status(sku) == "validated"


def test_glb_is_y_up_with_real_size_and_sku(pipeline_run):
    db = pipeline_run["db"]
    gltf = read_glb(Path(db.latest_asset("IT-SOFA")["glb_path"]))
    node = gltf["nodes"][0]
    assert node["extras"]["sku"] == "IT-SOFA"
    assert "scale" not in node and "rotation" not in node  # transforms baked into the mesh

    lo, hi = [float("inf")] * 3, [float("-inf")] * 3
    for primitive in gltf["meshes"][node["mesh"]]["primitives"]:
        accessor = gltf["accessors"][primitive["attributes"]["POSITION"]]
        lo = [min(a, b) for a, b in zip(lo, accessor["min"], strict=True)]
        hi = [max(a, b) for a, b in zip(hi, accessor["max"], strict=True)]
    size = [h - low for h, low in zip(hi, lo, strict=True)]
    # glTF is Y-up: X = width, Y = height, Z = depth. 72 x 35 x 33 inches.
    assert size == pytest.approx([72 * 0.0254, 33 * 0.0254, 35 * 0.0254], abs=1e-4)
    assert lo[1] == pytest.approx(0, abs=1e-5)  # resting on the floor


def test_obj_is_y_up_with_real_size_and_materials(pipeline_run):
    obj_path = Path(pipeline_run["db"].latest_asset("IT-TABLE")["obj_path"])
    lines = obj_path.read_text().splitlines()
    vertices = [tuple(map(float, ln.split()[1:4])) for ln in lines if ln.startswith("v ")]
    lo = [min(v[i] for v in vertices) for i in range(3)]
    hi = [max(v[i] for v in vertices) for i in range(3)]
    # Y-up like glTF: X = width, Y = height, Z = depth. 140 x 80 x 74 cm.
    size = [h - low for h, low in zip(hi, lo, strict=True)]
    assert size == pytest.approx([1.40, 0.74, 0.80], abs=1e-4)
    assert lo[1] == pytest.approx(0, abs=1e-5)
    # The .obj points to its material library by file name only (no machine paths).
    assert f"mtllib {obj_path.with_suffix('.mtl').name}" in lines
    assert "newmtl" in obj_path.with_suffix(".mtl").read_text()


def test_fbx_reimports_at_real_size_without_transforms(pipeline_run):
    """Import the FBX back into Blender: the unit and axis settings must round-trip, so
    the table is 1.40 x 0.80 x 0.74 m, resting on the floor, with clean transforms."""
    db, runner, settings = pipeline_run["db"], pipeline_run["runner"], pipeline_run["settings"]
    fbx = Path(db.latest_asset("IT-TABLE")["fbx_path"])
    measured = runner.run("measure", [{"sku": "fbx", "path": runner.to_blender_path(fbx)}])
    facts = measured["fbx"].data["facts"]
    assert facts["source_format"] == "fbx"
    lo, hi = facts["bbox_min"], facts["bbox_max"]
    size = [h - low for h, low in zip(hi, lo, strict=True)]
    assert size == pytest.approx([1.40, 0.80, 0.74], abs=1e-3)  # Z-up again inside Blender
    assert lo[2] == pytest.approx(0, abs=1e-4)
    report = evaluate(facts, db.get_product("IT-TABLE"), settings)
    transforms = next(c for c in report.checks if c.name == "transforms_applied")
    assert transforms.passed, transforms.message


def test_validator_catches_injected_defects(pipeline_run):
    db, runner, settings = pipeline_run["db"], pipeline_run["runner"], pipeline_run["settings"]
    good = Path(db.latest_asset("IT-TABLE")["blend_path"])
    broken = pipeline_run["work"] / "broken.blend"
    item = {"sku": "broken", "path": runner.to_blender_path(good),
            "out_path": runner.to_blender_path(broken),
            "defects": ["hole", "flipped_face", "unapplied_scale", "bloat"]}  # fmt: skip
    assert runner.run("inject_defects", [item])["broken"].ok

    measured = runner.run("measure", [{"sku": "broken", "path": runner.to_blender_path(broken)}])
    report = evaluate(measured["broken"].data["facts"], db.get_product("IT-TABLE"), settings)
    failed = {c.name for c in report.checks if not c.passed}
    assert report.status == "fail"
    assert {
        "bbox_matches_declared",
        "transforms_applied",
        "mesh_is_manifold",
        "normals_consistent_outward",
        "polycount_within_budget",
    } <= failed
