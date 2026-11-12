"""Measure objective facts about a mesh asset (runs inside Blender).

This module only MEASURES. It never decides pass/fail: the rules live on the host
(furniture_ingest.validation) so they can be unit-tested and changed without Blender.

GUI equivalents of what is measured here:
  * bounding box       -> the Dimensions field in the N panel
  * non-manifold edges -> Select > Select All by Trait > Non Manifold
  * inverted normals   -> Viewport Overlays > Face Orientation (red faces)
  * triangle count     -> Viewport Overlays > Statistics
"""

from __future__ import annotations

from typing import Any

import bmesh
import bpy


def _shells(bm: bmesh.types.BMesh) -> list[list[bmesh.types.BMFace]]:
    """Group faces into connected pieces ("shells", like Select Linked / L in edit mode)."""
    seen: set[int] = set()
    shells = []
    for start in bm.faces:
        if start.index in seen:
            continue
        shell, stack = [], [start]
        seen.add(start.index)
        while stack:
            face = stack.pop()
            shell.append(face)
            for edge in face.edges:
                for other in edge.link_faces:
                    if other.index not in seen:
                        seen.add(other.index)
                        stack.append(other)
        shells.append(shell)
    return shells


def _signed_volume(faces: list[bmesh.types.BMFace]) -> float:
    """Volume of a closed shell, positive if its normals point OUTWARD.

    Each face (fan-triangulated) forms a tetrahedron with the world origin; the signed
    volumes add up to the shell's volume. If the faces are wound inside-out, every sign
    flips, so a negative total means "normals point inward" (red in Face Orientation).
    """
    total = 0.0
    for face in faces:
        verts = [v.co for v in face.verts]
        for i in range(1, len(verts) - 1):
            total += verts[0].dot(verts[i].cross(verts[i + 1])) / 6.0
    return total


def _uv_area(face: bmesh.types.BMFace, uv_layer: Any) -> float:
    uvs = [loop[uv_layer].uv for loop in face.loops]
    area = 0.0
    for i in range(len(uvs)):  # shoelace formula
        a, b = uvs[i], uvs[(i + 1) % len(uvs)]
        area += a.x * b.y - b.x * a.y
    return abs(area) / 2


# Facts about how the mesh was MODELED. A GLB cannot answer these: glTF stores a GPU-ready
# triangle list whose vertices are split at every hard edge and UV seam, so it has no
# notion of a connected, closed surface. These keys are measured on the .blend.
TOPOLOGY_KEYS = (
    "non_manifold_edges",
    "loose_vertices",
    "inconsistent_normal_edges",
    "shell_count",
    "inward_shells",
    "degenerate_faces",
)


def measure_object(obj: bpy.types.Object) -> dict[str, Any]:
    mesh = obj.data
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        # Measure in WORLD space: an unapplied object scale/rotation changes the real size,
        # and a negative scale turns the mesh inside out - both must show up in the facts.
        bm.transform(obj.matrix_world)
        bm.normal_update()
        bm.faces.ensure_lookup_table()
        bm.faces.index_update()

        xs, ys, zs = zip(*(v.co[:] for v in bm.verts), strict=True) if bm.verts else ((0,),) * 3
        shells = _shells(bm)
        volumes = [_signed_volume(s) for s in shells]
        uv_layer = bm.loops.layers.uv.active
        return {
            "object_name": obj.name,
            "bbox_min": [min(xs), min(ys), min(zs)],
            "bbox_max": [max(xs), max(ys), max(zs)],
            "location": list(obj.location),
            "rotation_euler": list(obj.rotation_euler),
            "scale": list(obj.scale),
            "vertex_count": len(bm.verts),
            "face_count": len(bm.faces),
            "triangle_count": sum(len(f.verts) - 2 for f in bm.faces),
            # An edge is manifold when exactly two faces share it. Holes (1 face),
            # loose edges (0) and fins (3+) are not - they break boolean ops, 3D printing,
            # physics and many game engines.
            "non_manifold_edges": sum(not e.is_manifold for e in bm.edges),
            "loose_vertices": sum(not v.link_edges for v in bm.verts),
            # is_contiguous: manifold AND both faces wound the same way. False means one
            # face is flipped relative to its neighbor.
            "inconsistent_normal_edges": sum(
                e.is_manifold and not e.is_contiguous for e in bm.edges
            ),
            "shell_count": len(shells),
            "inward_shells": sum(v < 0 for v in volumes),
            "degenerate_faces": sum(f.calc_area() < 1e-10 for f in bm.faces),
            "uv_layers": [layer.name for layer in mesh.uv_layers],
            "zero_area_uv_faces": (
                sum(_uv_area(f, uv_layer) < 1e-12 for f in bm.faces) if uv_layer else None
            ),
            "material_slots": [
                slot.material.name if slot.material else None for slot in obj.material_slots
            ],
            "custom_properties": {
                k: obj[k]
                for k in obj.keys()  # noqa: SIM118 - bpy ID objects need .keys()
                if isinstance(obj[k], (str, int, float))
            },
        }
    finally:
        bm.free()


def measure_scene() -> dict[str, Any]:
    meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
    facts: dict[str, Any] = {"mesh_object_count": len(meshes)}
    if meshes:
        facts.update(measure_object(meshes[0]))
    return facts
