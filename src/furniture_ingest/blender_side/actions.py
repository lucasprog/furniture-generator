"""Per-item actions executed inside Blender. Each returns a JSON-serializable dict."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import bmesh
import bpy

from furniture_ingest.blender_side import export, layouts, materials, mesh_builder
from furniture_ingest.blender_side import measure as measure_mod


def reset_scene() -> None:
    """Empty the current file so items in the same batch cannot leak data into each other.

    We delete data blocks directly instead of calling bpy.ops.wm.read_factory_settings():
    that operator reloads every add-on and cost ~3 s per item; this takes milliseconds.
    """
    for collection in (
        bpy.data.objects,
        bpy.data.meshes,
        bpy.data.materials,
        bpy.data.cameras,
        bpy.data.lights,
        bpy.data.images,
        bpy.data.worlds,
    ):
        for block in list(collection):
            collection.remove(block)


def generate(item: dict[str, Any]) -> dict[str, Any]:
    timings: dict[str, float] = {}
    t = time.perf_counter()

    reset_scene()
    w, d, h = item["dimensions"]
    parts = layouts.build_layout(item["category"], w, d, h, item.get("params") or {})
    mats = materials.materials_for(item["sku"], item["material"], item.get("color"))
    obj = mesh_builder.build_object(item["sku"], parts, mats)
    obj["sku"] = item["sku"]  # custom properties travel with the object (and into glTF extras)
    obj["generator_version"] = layouts.GENERATOR_VERSION
    timings["blender.build"] = time.perf_counter() - t

    t = time.perf_counter()
    blend_path = Path(item["blend_path"])
    blend_path.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_path), compress=True)
    timings["blender.save_blend"] = time.perf_counter() - t

    if item.get("glb_path"):
        t = time.perf_counter()
        export.export_glb([obj], item["glb_path"])
        timings["blender.export_glb"] = time.perf_counter() - t

    if item.get("obj_path"):
        t = time.perf_counter()
        export.export_obj(obj, item["obj_path"])
        timings["blender.export_obj"] = time.perf_counter() - t

    if item.get("fbx_path"):
        t = time.perf_counter()
        export.export_fbx(obj, item["fbx_path"])
        timings["blender.export_fbx"] = time.perf_counter() - t

    engine = None
    if item.get("thumbnail_path"):
        t = time.perf_counter()
        engine = export.render_thumbnail(obj, item["thumbnail_path"])
        timings["blender.render_thumbnail"] = time.perf_counter() - t

    return {
        "part_count": len(parts),
        "triangle_count": mesh_builder.triangle_count(obj),
        "render_engine": engine,
        "timings": timings,
    }


def _open(path: str) -> None:
    """Load an asset: .blend files are opened, .glb/.fbx files imported into an empty scene."""
    if path.lower().endswith(".glb"):
        reset_scene()
        bpy.ops.import_scene.gltf(filepath=path)
    elif path.lower().endswith(".fbx"):
        reset_scene()
        export._ensure_addon("io_scene_fbx")
        # Mirror the export settings: convert Y-up back to Z-up IN THE MESH DATA. By default
        # the importer would put that conversion on the object as a 90 degree X rotation.
        bpy.ops.import_scene.fbx(
            filepath=path, axis_forward="-Z", axis_up="Y", bake_space_transform=True
        )
    else:
        bpy.ops.wm.open_mainfile(filepath=path)


def measure(item: dict[str, Any]) -> dict[str, Any]:
    """Report measured facts about an asset (no judgment here).

    item["path"] is the delivered file (usually the .glb). If item["topology_path"] (the
    .blend) is given, modeling facts (holes, flipped faces...) are taken from it instead:
    see measure.TOPOLOGY_KEYS for why a GLB cannot answer those.
    """
    t = time.perf_counter()
    _open(item["path"])
    facts = measure_mod.measure_scene()
    facts["source_format"] = Path(item["path"]).suffix.lower().lstrip(".")
    if item.get("topology_path"):
        _open(item["topology_path"])
        topology = measure_mod.measure_scene()
        for key in measure_mod.TOPOLOGY_KEYS:
            facts[key] = topology.get(key)
        facts["topology_source_format"] = "blend"
    return {"facts": facts, "timings": {"blender.measure": time.perf_counter() - t}}


# --------------------------------------------------------------------------- defects
# Each function breaks one thing, the way a careless edit in Blender would. Mesh defects edit
# the vertices/faces (Edit Mode); object defects change what wraps the mesh (Object Mode).
def _backrest(bm: bmesh.types.BMesh) -> list[bmesh.types.BMFace]:
    """Faces of a chair's backrest: the main-material part that starts highest off the floor.
    Parts are separate shells, so this is like hovering the backrest and pressing L."""
    bm.faces.index_update()
    primary = mesh_builder.ROLE_SLOT["primary"]
    shells = [s for s in measure_mod._shells(bm) if s[0].material_index == primary]
    return max(shells, key=lambda shell: min(v.co.z for f in shell for v in f.verts))


def _flip_face(bm: bmesh.types.BMesh) -> None:
    """Select one face, Mesh > Normals > Flip."""
    bm.faces.ensure_lookup_table()
    bm.faces[0].normal_flip()


def _delete_face(bm: bmesh.types.BMesh) -> None:
    """Select one face, X > Only Faces."""
    bm.faces.ensure_lookup_table()
    bmesh.ops.delete(bm, geom=[bm.faces[-1]], context="FACES_ONLY")


def _push_backrest(bm: bmesh.types.BMesh) -> None:
    """Select the backrest (L), then G Y 0.05: it now sticks out behind the chair."""
    for vert in {v for f in _backrest(bm) for v in f.verts}:
        vert.co.y += 0.05


def _lift_off_floor(bm: bmesh.types.BMesh) -> None:
    """Select all in Edit Mode, G Z 0.05: the mesh floats while the origin stays at z=0."""
    for vert in bm.verts:
        vert.co.z += 0.05


def _collapse_face(bm: bmesh.types.BMesh) -> None:
    """Slide one side of a quad onto the opposite side (vertex snapping without a merge).

    The face still exists and every edge still has two faces, so the mesh stays watertight,
    but the face has zero area: it has no direction, so its normal is undefined.
    """
    quads = [f for f in _backrest(bm) if len(f.verts) == 4]
    a, b, c, d = min(quads, key=lambda f: f.calc_area()).verts
    c.co, d.co = b.co, a.co


def _subdivide_heavily(bm: bmesh.types.BMesh) -> None:
    """Subdivide everything, twice."""
    for _ in range(2):
        bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=2, use_grid_fill=True)


def _scale_object(obj: bpy.types.Object) -> None:
    """S 1.1 in Object Mode, without Ctrl+A afterwards."""
    obj.scale = (1.1, 1.1, 1.1)


def _remove_uvs(obj: bpy.types.Object) -> None:
    """Object Data Properties > UV Maps > "-"."""
    while obj.data.uv_layers:
        obj.data.uv_layers.remove(obj.data.uv_layers[0])


def _empty_material_slots(obj: bpy.types.Object) -> None:
    """Material Properties > "X" on every slot: the slots stay, with nothing in them."""
    for slot in obj.material_slots:
        slot.material = None


def _split_backrest(obj: bpy.types.Object) -> None:
    """Select the backrest (L), then P > Selection: it becomes a second object."""
    part = obj.copy()
    part.data = obj.data.copy()
    part.name = f"{obj.name}_backrest"
    bpy.context.scene.collection.objects.link(part)
    for target, keep_backrest in ((obj, False), (part, True)):
        bm = bmesh.new()
        bm.from_mesh(target.data)
        backrest = set(_backrest(bm))
        doomed = [f for f in bm.faces if (f in backrest) != keep_backrest]
        bmesh.ops.delete(bm, geom=doomed, context="FACES")  # also removes their vertices
        bm.to_mesh(target.data)
        bm.free()


# Applied in this order when several are requested. "bloat" is last of the mesh defects so
# the others pick their face on the original mesh.
MESH_DEFECTS: dict[str, Callable[[bmesh.types.BMesh], None]] = {
    "flipped_face": _flip_face,
    "hole": _delete_face,
    "pushed_backrest": _push_backrest,
    "off_floor": _lift_off_floor,
    "collapsed_face": _collapse_face,
    "bloat": _subdivide_heavily,
}
OBJECT_DEFECTS: dict[str, Callable[[bpy.types.Object], None]] = {
    "unapplied_scale": _scale_object,
    "no_uvs": _remove_uvs,
    "no_materials": _empty_material_slots,
    "split_part": _split_backrest,
}


def inject_defects(item: dict[str, Any]) -> dict[str, Any]:
    """Save a deliberately BROKEN copy of an asset. Used by tests and demos to prove the
    validator catches real problems.

    item["defects"] names entries of MESH_DEFECTS / OBJECT_DEFECTS; the backrest ones need a
    chair. With item["glb_path"] the broken model is also exported, so it can be measured
    exactly like a real asset (GLB + .blend).
    """
    defects = set(item["defects"])
    unknown = defects - MESH_DEFECTS.keys() - OBJECT_DEFECTS.keys()
    if unknown:  # a typo must not produce a healthy "broken" asset
        raise ValueError(f"unknown defects: {sorted(unknown)}")
    _open(item["path"])
    obj = next(o for o in bpy.data.objects if o.type == "MESH")
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    for name, break_mesh in MESH_DEFECTS.items():
        if name in defects:
            break_mesh(bm)
    bm.to_mesh(obj.data)
    bm.free()
    for name, break_object in OBJECT_DEFECTS.items():
        if name in defects:
            break_object(obj)
    bpy.ops.wm.save_as_mainfile(filepath=item["out_path"])
    if item.get("glb_path"):
        export.export_glb([o for o in bpy.data.objects if o.type == "MESH"], item["glb_path"])
    return {"defects": sorted(defects)}


ACTIONS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "generate": generate,
    "measure": measure,
    "inject_defects": inject_defects,
}
