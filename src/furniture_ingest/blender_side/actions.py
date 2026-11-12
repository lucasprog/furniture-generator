"""Per-item actions executed inside Blender. Each returns a JSON-serializable dict."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import bmesh
import bpy

from furniture_ingest.blender_side import layouts, materials, mesh_builder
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

    return {
        "part_count": len(parts),
        "triangle_count": mesh_builder.triangle_count(obj),
        "timings": timings,
    }


def _open(path: str) -> None:
    bpy.ops.wm.open_mainfile(filepath=path)


def measure(item: dict[str, Any]) -> dict[str, Any]:
    """Open a saved asset and report measured facts (no judgment here)."""
    t = time.perf_counter()
    _open(item["path"])
    facts = measure_mod.measure_scene()
    return {"facts": facts, "timings": {"blender.measure": time.perf_counter() - t}}


def inject_defects(item: dict[str, Any]) -> dict[str, Any]:
    """Save a deliberately BROKEN copy of an asset. Used by tests and demos to prove the
    validator catches real problems. Defects: hole, flipped_face, unapplied_scale, bloat."""
    _open(item["path"])
    obj = next(o for o in bpy.data.objects if o.type == "MESH")
    defects = set(item["defects"])
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.faces.ensure_lookup_table()
    if "flipped_face" in defects:  # like selecting one face and Mesh > Normals > Flip
        bm.faces[0].normal_flip()
    if "hole" in defects:  # like deleting one face (X > Only Faces)
        bmesh.ops.delete(bm, geom=[bm.faces[-1]], context="FACES_ONLY")
    if "bloat" in defects:  # like running Subdivide on everything, twice
        for _ in range(2):
            bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=2, use_grid_fill=True)
    bm.to_mesh(obj.data)
    bm.free()
    if "unapplied_scale" in defects:  # like pressing S 1.1 in object mode, no Ctrl+A
        obj.scale = (1.1, 1.1, 1.1)
    bpy.ops.wm.save_as_mainfile(filepath=item["out_path"])
    return {"defects": sorted(defects)}


ACTIONS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "generate": generate,
    "measure": measure,
    "inject_defects": inject_defects,
}
