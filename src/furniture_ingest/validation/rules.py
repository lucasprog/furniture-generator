"""Validation rules: measured facts (from Blender) + declared product data -> checks.

Pure Python. Every check explains WHY it failed and HOW to fix it, in terms a 3D artist
would act on in Blender's UI.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from furniture_ingest.config import Settings
from furniture_ingest.models import Product
from furniture_ingest.validation.report import CheckResult, Severity, ValidationReport

Facts = dict[str, Any]
AXES = ("width", "depth", "height")
DELIVERABLES = ("glb", "obj", "fbx", "thumbnail")  # files the host must report on
REQUIRED_DELIVERABLES = ("glb", "obj", "fbx")  # `generate` always writes these
Check = Callable[[Facts, Product, Settings], CheckResult]


def _measured_size(facts: Facts) -> dict[str, float]:
    lo, hi = facts["bbox_min"], facts["bbox_max"]
    return {axis: round(hi[i] - lo[i], 6) for i, axis in enumerate(AXES)}


def check_single_object(facts: Facts, product: Product, settings: Settings) -> CheckResult:
    count = facts.get("mesh_object_count", 0)
    return CheckResult(
        name="single_mesh_object",
        passed=count == 1,
        message=f"asset contains {count} mesh object(s), expected exactly 1",
        suggestion=None if count == 1 else "join all parts into one object (Ctrl+J)",
        details={"mesh_object_count": count},
    )


def check_dimensions(facts: Facts, product: Product, settings: Settings) -> CheckResult:
    declared = dict(zip(AXES, product.dimensions.as_tuple(), strict=True))
    measured = _measured_size(facts)
    off = {}
    for axis in AXES:
        tol = max(settings.bbox_abs_tolerance_m, settings.bbox_rel_tolerance * declared[axis])
        delta = measured[axis] - declared[axis]
        if abs(delta) > tol:
            off[axis] = {"declared": declared[axis], "measured": measured[axis],
                         "delta_m": round(delta, 6), "tolerance_m": round(tol, 6)}  # fmt: skip
    if not off:
        return CheckResult(
            name="bbox_matches_declared",
            passed=True,
            message="bounding box matches declared dimensions within tolerance",
            details={"declared": declared, "measured": measured},
        )
    ratios = {a: v["measured"] / v["declared"] for a, v in off.items()}
    uniform = len(off) == 3 and max(ratios.values()) - min(ratios.values()) < 1e-3
    if uniform:
        factor = next(iter(ratios.values()))
        suggestion = (
            f"the whole model is {factor:.3f}x the declared size: check the source unit, "
            f"or scale by {1 / factor:.4f} and apply scale (Ctrl+A > Scale)"
        )
    else:
        axes = ", ".join(off)
        suggestion = (
            f"fix the layout for {axes}: a part extends past (or short of) the declared size"
        )
    return CheckResult(
        name="bbox_matches_declared",
        passed=False,
        message="bounding box differs from declared dimensions on: "
        + ", ".join(
            f"{a} ({v['measured']:.4f} m vs {v['declared']:.4f} m)" for a, v in off.items()
        ),
        suggestion=suggestion,
        details={"declared": declared, "measured": measured, "out_of_tolerance": off},
    )


def check_origin(facts: Facts, product: Product, settings: Settings) -> CheckResult:
    lo, hi = facts["bbox_min"], facts["bbox_max"]
    center = [(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2]
    tol = settings.bbox_abs_tolerance_m
    ok = abs(lo[2]) <= tol and all(abs(c) <= tol for c in center)
    return CheckResult(
        name="origin_at_floor_center",
        passed=ok,
        message=(
            "origin is at the floor center of the footprint"
            if ok
            else f"model is not resting on the origin: bottom at z={lo[2]:.4f} m, "
            f"footprint center at x={center[0]:.4f}, y={center[1]:.4f}"
        ),
        suggestion=None
        if ok
        else "move the model so it sits on the floor (z=0) centered on the origin, "
        "then apply location (Ctrl+A > Location)",
        details={"bbox_min_z": lo[2], "footprint_center_xy": center},
    )


def check_transforms(facts: Facts, product: Product, settings: Settings) -> CheckResult:
    scale_ok = all(abs(s - 1) < 1e-6 for s in facts["scale"])
    rot_ok = all(abs(r) < 1e-6 for r in facts["rotation_euler"])
    problems = []
    if not scale_ok:
        problems.append(f"scale {tuple(round(s, 4) for s in facts['scale'])}")
    if not rot_ok:
        problems.append(f"rotation {tuple(round(r, 4) for r in facts['rotation_euler'])}")
    return CheckResult(
        name="transforms_applied",
        passed=not problems,
        message="scale is 1 and rotation is 0"
        if not problems
        else "unapplied object transform: " + ", ".join(problems),
        suggestion=None
        if not problems
        else "apply transforms (Ctrl+A > All Transforms) so the mesh data has real size; "
        "engines and exporters may ignore or double-apply object scale",
        details={"scale": facts["scale"], "rotation_euler": facts["rotation_euler"]},
    )


def check_manifold(facts: Facts, product: Product, settings: Settings) -> CheckResult:
    bad, loose = facts["non_manifold_edges"], facts["loose_vertices"]
    ok = bad == 0 and loose == 0
    return CheckResult(
        name="mesh_is_manifold",
        passed=ok,
        message="every edge is shared by exactly two faces (closed, watertight surfaces)"
        if ok
        else f"{bad} non-manifold edge(s) and {loose} loose vertex/vertices: the surface has "
        "holes, loose geometry or internal faces",
        suggestion=None
        if ok
        else "in Edit Mode use Select > Select All by Trait > Non Manifold to find them; "
        "fill holes (F), delete loose geometry (Mesh > Clean Up > Delete Loose), "
        "and Merge by Distance (M)",
        details={"non_manifold_edges": bad, "loose_vertices": loose},
    )


def check_normals(facts: Facts, product: Product, settings: Settings) -> CheckResult:
    flipped, inward = facts["inconsistent_normal_edges"], facts["inward_shells"]
    ok = flipped == 0 and inward == 0
    return CheckResult(
        name="normals_consistent_outward",
        passed=ok,
        message="all face normals are consistent and point outward"
        if ok
        else f"{flipped} edge(s) between faces with opposite winding, {inward} part(s) inside-out",
        suggestion=None
        if ok
        else "in Edit Mode select all and Mesh > Normals > Recalculate Outside (Shift+N); "
        "check with Overlays > Face Orientation (everything should be blue)",
        details={"inconsistent_normal_edges": flipped, "inward_shells": inward},
    )


def check_uvs(facts: Facts, product: Product, settings: Settings) -> CheckResult:
    layers, zero = facts["uv_layers"], facts["zero_area_uv_faces"]
    if not layers:
        return CheckResult(
            name="uvs_present",
            passed=False,
            message="mesh has no UV map: textures cannot be applied",
            suggestion="unwrap the mesh (U > Cube Projection or Smart UV Project)",
            details={"uv_layers": layers},
        )
    face_count = max(facts["face_count"], 1)
    ratio = zero / face_count
    ok = ratio <= 0.01
    return CheckResult(
        name="uvs_present",
        passed=ok,
        severity=Severity.ERROR if ratio > 0.1 else Severity.WARNING,
        message=f"UV map '{layers[0]}' present, {zero} face(s) with zero UV area",
        suggestion=None if ok else "re-unwrap: collapsed UV faces show textures as smeared lines",
        details={"uv_layers": layers, "zero_area_uv_faces": zero},
    )


def check_polycount(facts: Facts, product: Product, settings: Settings) -> CheckResult:
    tris = facts["triangle_count"]
    budget = settings.poly_budgets.get(product.category.value, 10_000)
    ok = tris <= budget
    return CheckResult(
        name="polycount_within_budget",
        passed=ok,
        message=f"{tris} triangles (budget {budget} for a {product.category.value})",
        suggestion=None
        if ok
        else f"{tris - budget} triangles over budget: reduce bevel segments, remove hidden "
        "faces, or use Decimate; heavy assets slow down web viewers and AR on phones",
        details={"triangle_count": tris, "budget": budget},
    )


def check_degenerate(facts: Facts, product: Product, settings: Settings) -> CheckResult:
    bad = facts["degenerate_faces"]
    return CheckResult(
        name="no_degenerate_faces",
        passed=bad == 0,
        severity=Severity.WARNING,
        message=f"{bad} zero-area face(s)",
        suggestion=None if bad == 0 else "Mesh > Clean Up > Degenerate Dissolve",
        details={"degenerate_faces": bad},
    )


def check_materials(facts: Facts, product: Product, settings: Settings) -> CheckResult:
    slots = facts["material_slots"]
    ok = bool(slots) and all(slots)
    return CheckResult(
        name="materials_assigned",
        passed=ok,
        message=f"{len(slots)} material slot(s)" + ("" if ok else ", some empty or none"),
        suggestion=None if ok else "assign a material to every slot (Material Properties tab)",
        details={"material_slots": slots},
    )


def check_deliverables(facts: Facts, product: Product, settings: Settings) -> CheckResult:
    """Sizes in bytes per file: 0 = missing or empty on disk, None = no path was recorded.

    Every model format is offered for download, so all are required: an older asset recorded
    without one of them fails and must be regenerated. A None thumbnail is a choice
    (`generate --no-thumbnails`) and passes, but the host must still report it: a name absent
    from the facts means nobody looked for the file, which must never count as "present".
    """
    files = facts.get("deliverables") or {}
    problems = []
    for name in DELIVERABLES:
        if name not in files:
            problems.append(f"{name} (not checked)")
        elif files[name] is None and name in REQUIRED_DELIVERABLES:
            problems.append(f"{name} (never generated)")
        elif files[name] == 0:
            problems.append(f"{name} (missing or empty)")
    skipped = [name for name in DELIVERABLES if name in files and files[name] is None]
    if problems:
        message = f"output file problem(s): {', '.join(problems)}"
    elif skipped:
        message = f"required output files exist and are non-empty (skipped: {', '.join(skipped)})"
    else:
        message = "all output files exist and are non-empty"
    return CheckResult(
        name="deliverables_present",
        passed=not problems,
        message=message,
        suggestion=None if not problems else "re-run `furniture-ingest generate --force <sku>`",
        details={"bytes": files, "measured_format": facts.get("source_format")},
    )


CHECKS: list[Check] = [
    check_single_object,
    check_dimensions,
    check_origin,
    check_transforms,
    check_manifold,
    check_normals,
    check_uvs,
    check_polycount,
    check_degenerate,
    check_materials,
    check_deliverables,
]


def evaluate(
    facts: Facts,
    product: Product,
    settings: Settings,
    *,
    asset_id: int | None = None,
    generator_version: str | None = None,
) -> ValidationReport:
    if facts.get("mesh_object_count", 0) == 0:
        checks = [check_single_object(facts, product, settings)]
    else:
        checks = [check(facts, product, settings) for check in CHECKS]
    errors = sum(not c.passed and c.severity is Severity.ERROR for c in checks)
    warnings = sum(not c.passed and c.severity is Severity.WARNING for c in checks)
    return ValidationReport(
        sku=product.sku,
        asset_id=asset_id,
        category=product.category.value,
        generator_version=generator_version,
        status="fail" if errors else "pass",
        declared_dimensions_m=dict(zip(AXES, product.dimensions.as_tuple(), strict=True)),
        measured_dimensions_m=_measured_size(facts) if "bbox_min" in facts else {},
        checks=checks,
        summary={"checks": len(checks), "errors": errors, "warnings": warnings},
        validated_at=datetime.now(UTC).isoformat(timespec="seconds"),
    )
