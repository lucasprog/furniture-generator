"""Validation rules, tested with fact dictionaries (no Blender)."""

import copy
import json
from pathlib import Path

import pytest

from furniture_ingest.config import Settings
from furniture_ingest.db import Database
from furniture_ingest.ingest import normalize_record
from furniture_ingest.metrics import Metrics
from furniture_ingest.models import Product
from furniture_ingest.pipeline import generate_assets, validate_assets
from furniture_ingest.validation import Severity, evaluate
from furniture_ingest.validation.rules import DELIVERABLES
from tests.test_generate import FakeRunner

# Real facts measured by Blender on the generated TBL-OAK-160 (1.6 x 0.9 x 0.75 m).
# Note the float32 noise (0.800000011920929): Blender stores vertices in single precision.
GOOD_FACTS = {
    "mesh_object_count": 1,
    "object_name": "TBL-OAK-160",
    "bbox_min": [-0.800000011920929, -0.44999998807907104, 0.0],
    "bbox_max": [0.800000011920929, 0.44999998807907104, 0.75],
    "location": [0.0, 0.0, 0.0],
    "rotation_euler": [0.0, 0.0, 0.0],
    "scale": [1.0, 1.0, 1.0],
    "vertex_count": 504,
    "face_count": 486,
    "triangle_count": 972,
    "non_manifold_edges": 0,
    "loose_vertices": 0,
    "inconsistent_normal_edges": 0,
    "shell_count": 9,
    "inward_shells": 0,
    "degenerate_faces": 0,
    "uv_layers": ["UVMap"],
    "zero_area_uv_faces": 0,
    "material_slots": ["TBL-OAK-160_oak", "TBL-OAK-160_oak"],
    "source_format": "glb",
    # Added by the host: file sizes in bytes.
    "deliverables": {"glb": 43152, "obj": 61440, "fbx": 52480, "thumbnail": 125810},
}


def _table() -> Product:
    record = {"sku": "TBL-OAK-160", "name": "Table", "category": "table", "unit": "cm"}
    record.update({"width": 160, "depth": 90, "height": 75})
    product = normalize_record(record, source_file="f", source_row=1)
    assert isinstance(product, Product)
    return product


def _facts(**changes):
    facts = copy.deepcopy(GOOD_FACTS)
    facts.update(changes)
    return facts


def _failed(report) -> dict[str, object]:
    return {c.name: c for c in report.checks if not c.passed}


def test_good_asset_passes_every_check():
    report = evaluate(GOOD_FACTS, _table(), Settings())
    assert report.status == "pass", _failed(report)
    assert report.summary == {"checks": 11, "errors": 0, "warnings": 0}
    assert report.measured_dimensions_m == {"width": 1.6, "depth": 0.9, "height": 0.75}


def test_uniform_scale_error_suggests_unit_or_scale_fix():
    # Everything 10x too big: classic cm-vs-mm mix-up somewhere upstream.
    facts = _facts(bbox_min=[-8.0, -4.5, 0.0], bbox_max=[8.0, 4.5, 7.5])
    check = _failed(evaluate(facts, _table(), Settings()))["bbox_matches_declared"]
    assert "10.000x" in check.suggestion
    assert "0.1000" in check.suggestion
    assert set(check.details["out_of_tolerance"]) == {"width", "depth", "height"}


def test_single_axis_error_points_to_layout():
    facts = _facts(bbox_max=[0.8, 0.47, 0.75])  # a part sticks out 2 cm at the back
    check = _failed(evaluate(facts, _table(), Settings()))["bbox_matches_declared"]
    assert set(check.details["out_of_tolerance"]) == {"depth"}
    assert "layout" in check.suggestion


def test_tolerance_absorbs_float32_noise_and_small_deltas():
    facts = _facts(bbox_max=[0.8007, 0.45, 0.75])  # 0.7 mm: within the 2 mm tolerance
    assert evaluate(facts, _table(), Settings()).status == "pass"


@pytest.mark.parametrize(
    ("changes", "check_name", "hint"),
    [
        ({"scale": [1.1, 1.1, 1.1]}, "transforms_applied", "Ctrl+A"),
        ({"rotation_euler": [0, 0, 1.57]}, "transforms_applied", "Ctrl+A"),
        ({"non_manifold_edges": 4}, "mesh_is_manifold", "Non Manifold"),
        ({"loose_vertices": 2}, "mesh_is_manifold", "Delete Loose"),
        ({"inconsistent_normal_edges": 4}, "normals_consistent_outward", "Shift+N"),
        ({"inward_shells": 1}, "normals_consistent_outward", "Recalculate Outside"),
        ({"uv_layers": [], "zero_area_uv_faces": None}, "uvs_present", "Cube Projection"),
        ({"triangle_count": 50_000}, "polycount_within_budget", "Decimate"),
        ({"material_slots": [None]}, "materials_assigned", "Material"),
        ({"mesh_object_count": 3}, "single_mesh_object", "Ctrl+J"),
        ({"deliverables": {"glb": 0, "obj": 9, "fbx": 9, "thumbnail": 9}}, "deliverables_present",
         "--force"),
        ({"bbox_min": [-0.8, -0.45, 0.1], "bbox_max": [0.8, 0.45, 0.85]}, "origin_at_floor_center",
         "floor"),
    ],
)  # fmt: skip
def test_each_defect_fails_its_check_with_a_fix(changes, check_name, hint):
    report = evaluate(_facts(**changes), _table(), Settings())
    failed = _failed(report)
    assert check_name in failed
    assert hint in failed[check_name].suggestion
    assert report.status == "fail"


ALL_UNCHECKED = ", ".join(f"{name} (not checked)" for name in DELIVERABLES)


@pytest.mark.parametrize(
    ("deliverables", "problem"),
    [
        (None, ALL_UNCHECKED),
        ({}, ALL_UNCHECKED),
        ({"glb": 9, "obj": 9, "fbx": 9}, "thumbnail (not checked)"),
        ({"glb": 9, "thumbnail": 9}, "obj (not checked), fbx (not checked)"),
        # Older assets, recorded before a format existed:
        ({"glb": None, "obj": 9, "fbx": 9, "thumbnail": 9}, "glb (never generated)"),
        ({"glb": 9, "obj": None, "fbx": None, "thumbnail": 9},
         "obj (never generated), fbx (never generated)"),
        ({"glb": 0, "obj": 9, "fbx": 9, "thumbnail": 9}, "glb (missing or empty)"),
        ({"glb": 9, "obj": 0, "fbx": 9, "thumbnail": 9}, "obj (missing or empty)"),
        ({"glb": 9, "obj": 9, "fbx": 0, "thumbnail": 9}, "fbx (missing or empty)"),
        ({"glb": 9, "obj": 9, "fbx": 9, "thumbnail": 0}, "thumbnail (missing or empty)"),
    ],
)  # fmt: skip
def test_deliverables_never_pass_unchecked(deliverables, problem):
    failed = _failed(evaluate(_facts(deliverables=deliverables), _table(), Settings()))
    assert set(failed) == {"deliverables_present"}
    assert failed["deliverables_present"].message.endswith(f": {problem}")
    assert "--force" in failed["deliverables_present"].suggestion


def test_missing_deliverables_fact_fails():
    facts = _facts()
    del facts["deliverables"]
    assert set(_failed(evaluate(facts, _table(), Settings()))) == {"deliverables_present"}


def test_skipped_thumbnail_passes_and_is_reported():
    """`generate --no-thumbnails` is a supported choice, not a defect."""
    facts = _facts(deliverables={"glb": 9, "obj": 9, "fbx": 9, "thumbnail": None})
    report = evaluate(facts, _table(), Settings())
    assert report.status == "pass"
    check = next(c for c in report.checks if c.name == "deliverables_present")
    assert "skipped: thumbnail" in check.message


def test_warnings_do_not_fail_the_asset():
    report = evaluate(_facts(degenerate_faces=3), _table(), Settings())
    check = _failed(report)["no_degenerate_faces"]
    assert check.severity is Severity.WARNING
    assert report.status == "pass"
    assert report.summary["warnings"] == 1


def test_empty_scene():
    report = evaluate({"mesh_object_count": 0}, _table(), Settings())
    assert report.status == "fail"
    assert [c.name for c in report.checks] == ["single_mesh_object"]


# --------------------------------------------------------------------------- pipeline
class MeasuringFakeRunner(FakeRunner):
    def __init__(self, facts_by_sku):
        super().__init__()
        self.facts_by_sku = facts_by_sku

    def run(self, action, items):
        if action != "measure":
            return super().run(action, items)
        from furniture_ingest.blender.runner import ItemResult

        return {i["sku"]: ItemResult(i["sku"], True, 1, {"facts": self.facts_by_sku[i["sku"]]})
                for i in items}  # fmt: skip


def test_validate_pipeline_writes_report_and_statuses(tmp_path):
    db = Database(":memory:")
    db.upsert_product(_table())
    settings = Settings(output_dir=tmp_path)
    runner = MeasuringFakeRunner({"TBL-OAK-160": _facts(scale=[1.1, 1.1, 1.1])})
    generate_assets(db, settings, runner, Metrics(), db.list_products())
    asset = db.latest_asset("TBL-OAK-160")
    for key in (
        "glb_path",
        "obj_path",
        "fbx_path",
        "thumbnail_path",
    ):  # the fake runner writes no files
        Path(asset[key]).parent.mkdir(parents=True, exist_ok=True)
        Path(asset[key]).write_bytes(b"x")

    [outcome] = validate_assets(db, settings, runner, Metrics(), db.list_products())

    assert not outcome.ok
    saved = json.loads(outcome.report_path.read_text())
    assert saved["status"] == "fail"
    assert db.product_status("TBL-OAK-160") == "invalid"
    asset = db.latest_asset("TBL-OAK-160")
    assert asset["status"] == "invalid"
    rows = db.asset_checks(asset["id"])
    assert len(rows) == 11
    assert {r["check_name"] for r in rows if not r["passed"]} == {"transforms_applied"}

    # Re-validating replaces rows instead of duplicating them.
    validate_assets(db, settings, runner, Metrics(), db.list_products())
    assert len(db.asset_checks(asset["id"])) == 11
