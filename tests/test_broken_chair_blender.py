"""Break a real chair in Blender, one defect at a time, and check that the validator notices.

test_validation.py proves the RULES with hand-written facts. This proves the whole chain:
real broken geometry -> Blender's measurement (GLB + .blend) -> the expected check fails.
"""

import shutil

import pytest

from furniture_ingest.blender import BlenderRunner
from furniture_ingest.db import Database
from furniture_ingest.ingest import normalize_record
from furniture_ingest.metrics import Metrics
from furniture_ingest.pipeline import AssetPaths, generate_assets, validate_assets
from furniture_ingest.validation.rules import CHECKS

pytestmark = pytest.mark.blender

CHAIR = {"sku": "CHAIR", "name": "Test Chair", "category": "chair", "unit": "cm",
         "width": 45, "depth": 50, "height": 90, "material": "oak"}  # fmt: skip

# defect -> every check it must fail: the target first, then unavoidable side effects.
GEOMETRY_DEFECTS = {
    "split_part": ["single_mesh_object"],
    # The footprint grows on one side only, so its center moves too.
    "pushed_backrest": ["bbox_matches_declared", "origin_at_floor_center"],
    "off_floor": ["origin_at_floor_center"],
    # A 1.1 scale also makes the chair 10% too big.
    "unapplied_scale": ["transforms_applied", "bbox_matches_declared"],
    "hole": ["mesh_is_manifold"],
    "flipped_face": ["normals_consistent_outward"],
    "no_uvs": ["uvs_present"],
    "bloat": ["polycount_within_budget"],
    "collapsed_face": ["no_degenerate_faces"],
    "no_materials": ["materials_assigned"],
}
FILE_DEFECTS = {
    "empty_thumbnail": ["deliverables_present"],
    "deleted_thumbnail": ["deliverables_present"],
    "deleted_obj": ["deliverables_present"],
    "empty_fbx": ["deliverables_present"],
    "no_glb_recorded": ["deliverables_present"],  # older asset: measured on the .blend alone
}
EXPECTED = {**GEOMETRY_DEFECTS, **FILE_DEFECTS}
WARNING_ONLY = {"collapsed_face"}


@pytest.fixture(scope="module")
def outcomes(blender_settings):
    """Validate the good chair and one broken copy per defect, as separate products, through
    the real pipeline. Batched: three Blender starts in total instead of two per defect."""
    settings = blender_settings
    db = Database(settings.db_path)
    runner = BlenderRunner(settings, work_dir=settings.db_path.parent / "jobs")
    chair = normalize_record(CHAIR, source_file="f", source_row=1)
    db.upsert_product(chair)
    [generated] = generate_assets(db, settings, runner, Metrics(), [chair])
    assert generated.ok, generated.error
    good = AssetPaths.for_sku(settings.output_dir, chair.sku)

    # "control" is re-saved and re-exported with no defect: it proves that the injection
    # itself does not break anything.
    paths = {name: AssetPaths.for_sku(settings.output_dir, name) for name in ("control", *EXPECTED)}
    items = [
        {
            "sku": name,
            "path": runner.to_blender_path(good.blend),
            "out_path": runner.to_blender_path(paths[name].blend),
            "glb_path": runner.to_blender_path(paths[name].glb),
            "defects": [name] if name in GEOMETRY_DEFECTS else [],
        }
        for name in paths
    ]
    for name, result in runner.run("inject_defects", items).items():
        assert result.ok, f"{name}: {result.error}"

    for name, files in paths.items():
        # The checks never open these three, only look at their size: the good ones will do.
        for kind in ("obj", "fbx", "thumbnail"):
            shutil.copy(getattr(good, kind), getattr(files, kind))
        db.upsert_product(chair.model_copy(update={"sku": name}))
        asset_id = db.create_asset(name, generator_version="test", params={})
        db.update_asset(
            asset_id,
            status="generated",
            blend_path=str(files.blend),
            glb_path=None if name == "no_glb_recorded" else str(files.glb),
            obj_path=str(files.obj),
            fbx_path=str(files.fbx),
            thumbnail_path=str(files.thumbnail),
        )
    paths["empty_thumbnail"].thumbnail.write_bytes(b"")
    paths["deleted_thumbnail"].thumbnail.unlink()
    paths["deleted_obj"].obj.unlink()
    paths["empty_fbx"].fbx.write_bytes(b"")

    validated = validate_assets(db, settings, runner, Metrics(), db.list_products())
    yield {o.sku: o for o in validated}
    db.close()


def _failed(outcome) -> set[str]:
    assert outcome.report is not None, outcome.error
    return {c.name for c in outcome.report.checks if not c.passed}


@pytest.mark.parametrize("sku", ["CHAIR", "control"])
def test_unbroken_chair_passes_every_check(outcomes, sku):
    assert _failed(outcomes[sku]) == set()
    assert len(outcomes[sku].report.checks) == len(CHECKS) == 11


@pytest.mark.parametrize("defect", EXPECTED)
def test_defect_fails_exactly_the_expected_checks(outcomes, defect):
    outcome = outcomes[defect]
    assert _failed(outcome) == set(EXPECTED[defect])
    assert outcome.ok == (defect in WARNING_ONLY)


def test_every_check_is_the_target_of_a_defect(outcomes):
    all_checks = {c.name for c in outcomes["control"].report.checks}
    assert {targets[0] for targets in EXPECTED.values()} == all_checks
