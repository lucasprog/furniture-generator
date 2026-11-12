"""Turn layout Parts into a single Blender mesh object (runs inside Blender).

Why bmesh and not bpy.ops.mesh.primitive_cube_add + modifiers?
  * bpy.ops operators depend on UI context (active object, mode, selection). In headless
    batch runs that is fragile and slow (each op triggers depsgraph updates).
  * bmesh is a direct, in-memory mesh editing API: deterministic, fast, and the exact
    vertex positions are under our control - which is what "precise assets" needs.
"""

from __future__ import annotations

import math

import bmesh
import bpy
from mathutils import Matrix, Vector

from furniture_ingest.blender_side.layouts import Part

ROLE_SLOT = {"primary": 0, "accent": 1}  # material slot index per part role
BEVEL_SEGMENTS = 2
SMOOTH_ANGLE_DEG = 30.0
UV_METERS_PER_TILE = 1.0  # 1 UV unit = 1 m of surface -> same texel density on every part


def _add_box(bm: bmesh.types.BMesh, part: Part) -> None:
    """Add one beveled box to ``bm``."""
    size = Vector(part.size)
    center = Vector(part.min) + size / 2
    # create_cube makes a closed 8-vert / 6-quad cube of edge `size`; the matrix places and
    # scales it, so the vertices land exactly on the part's min/max corners. Baking the
    # transform into vertex positions (instead of object scale) is what keeps the final
    # object's scale at (1, 1, 1).
    matrix = Matrix.Translation(center) @ Matrix.Diagonal((*size, 1.0))
    verts = bmesh.ops.create_cube(bm, size=1.0, matrix=matrix)["verts"]
    faces = {f for v in verts for f in v.link_faces}
    edges = {e for v in verts for e in v.link_edges}
    for face in faces:
        face.material_index = ROLE_SLOT.get(part.role, 0)

    if part.bevel > 0:
        # Real furniture never has razor-sharp 90 degree edges; a few millimeters of bevel
        # catches highlights and reads as "manufactured" instead of "CG box".
        # Beveling cuts INTO the box, so the bounding box is unchanged.
        # material=-1 -> new bevel faces inherit the material of the adjacent face.
        bmesh.ops.bevel(
            bm,
            geom=list(verts) + list(edges),
            offset=part.bevel,
            offset_type="OFFSET",
            segments=BEVEL_SEGMENTS,
            profile=0.5,
            affect="EDGES",
            clamp_overlap=True,
            material=-1,
        )


def _box_project_uvs(bm: bmesh.types.BMesh) -> None:
    """World-space box projection.

    Each face is projected onto the axis plane its normal points to most (X, Y or Z) and
    UVs are the face's coordinates in meters / UV_METERS_PER_TILE. Result: a wood texture
    has the same grain scale on a thin leg and on a wide table top (uniform texel density),
    with no manual unwrapping. Good enough for boxy furniture; organic shapes would need a
    real unwrap (bpy.ops.uv.smart_project) instead.
    """
    uv_layer = bm.loops.layers.uv.verify()  # creates the UV map if missing
    for face in bm.faces:
        n = face.normal
        axis = max(range(3), key=lambda i: abs(n[i]))
        u_axis, v_axis = {0: (1, 2), 1: (0, 2), 2: (0, 1)}[axis]
        for loop in face.loops:
            co = loop.vert.co
            loop[uv_layer].uv = (co[u_axis] / UV_METERS_PER_TILE, co[v_axis] / UV_METERS_PER_TILE)


def build_object(
    name: str, parts: list[Part], materials: list[bpy.types.Material]
) -> bpy.types.Object:
    bm = bmesh.new()
    try:
        for part in parts:
            _add_box(bm, part)
        # Make every face normal point outward, consistently per connected shell.
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        bm.normal_update()
        _box_project_uvs(bm)

        mesh = bpy.data.meshes.new(name)
        bm.to_mesh(mesh)
    finally:
        bm.free()  # bmesh memory is NOT garbage collected by Python

    mesh.uv_layers[0].name = "UVMap"
    # Smooth shading + mark edges sharper than 30 degrees as sharp: the bevel rounds look
    # soft while flat faces stay flat (replaces the pre-4.1 "Auto Smooth" option).
    mesh.shade_smooth()
    mesh.set_sharp_from_angle(angle=math.radians(SMOOTH_ANGLE_DEG))
    for mat in materials:
        mesh.materials.append(mat)
    mesh.validate()

    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def triangle_count(obj: bpy.types.Object) -> int:
    return sum(len(p.vertices) - 2 for p in obj.data.polygons)
