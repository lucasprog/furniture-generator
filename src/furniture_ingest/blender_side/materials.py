"""Simple PBR materials (runs inside Blender).

Only Principled BSDF *factors* (base color, metallic, roughness) are used, no procedural
texture nodes: the glTF exporter can only carry what maps to glTF's metallic-roughness
model, so a procedural wood shader would silently be lost in the GLB. Real textures would
be baked to images first.
"""

from __future__ import annotations

import bpy

# name -> (default sRGB hex color, roughness, metallic)
PRESETS: dict[str, tuple[str, float, float]] = {
    "wood": ("#A0784F", 0.55, 0.0),
    "oak": ("#B08850", 0.55, 0.0),
    "walnut": ("#5C3A21", 0.5, 0.0),
    "ash": ("#D8C3A0", 0.55, 0.0),
    "pine": ("#E3C08D", 0.6, 0.0),
    "metal": ("#3A3A3A", 0.35, 1.0),
    "steel": ("#8C8C8C", 0.3, 1.0),
    "fabric": ("#7A7D80", 0.9, 0.0),
    "leather": ("#5A3A28", 0.45, 0.0),
    "lacquer": ("#F2F2F0", 0.25, 0.0),
    "plastic": ("#DDDDDD", 0.4, 0.0),
}
SOFT_MATERIALS = {"fabric", "leather"}
DARK_WOOD_LEGS = ("#3B2A1E", 0.5, 0.0)


def resolve_preset(material: str) -> tuple[str, str, float, float]:
    """Map free text like 'white lacquer' to a preset by keyword. Returns (key, hex, r, m)."""
    text = material.lower()
    for key, (hex_color, rough, metal) in PRESETS.items():
        if key in text:
            return key, hex_color, rough, metal
    return "wood", *PRESETS["wood"]


def srgb_hex_to_linear(hex_color: str) -> tuple[float, float, float, float]:
    """Catalog colors are sRGB (what you see on a website). Blender's Base Color input is
    scene-linear, so feeding sRGB values directly would render everything too light."""

    def channel(c: int) -> float:
        s = c / 255.0
        return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4

    h = hex_color.lstrip("#")
    r, g, b = (int(h[i : i + 2], 16) for i in (0, 2, 4))
    return (channel(r), channel(g), channel(b), 1.0)


def make_material(
    name: str, hex_color: str, roughness: float, metallic: float
) -> bpy.types.Material:
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes["Principled BSDF"]
    linear = srgb_hex_to_linear(hex_color)
    bsdf.inputs["Base Color"].default_value = linear
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    mat.diffuse_color = linear  # viewport / Workbench color
    mat.roughness = roughness
    mat.metallic = metallic
    return mat


def materials_for(sku: str, material: str, color: str | None) -> list[bpy.types.Material]:
    """[primary, accent]. Upholstered pieces get dark wood legs; others reuse the primary."""
    key, default_hex, rough, metal = resolve_preset(material)
    primary = make_material(f"{sku}_{key}", color or default_hex, rough, metal)
    accent = make_material(f"{sku}_legs", *DARK_WOOD_LEGS) if key in SOFT_MATERIALS else primary
    return [primary, accent]
