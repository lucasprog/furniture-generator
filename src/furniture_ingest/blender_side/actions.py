"""Per-item actions executed inside Blender. Each returns a JSON-serializable dict."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import bpy

from furniture_ingest.blender_side import layouts, materials, mesh_builder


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


ACTIONS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "generate": generate,
}
