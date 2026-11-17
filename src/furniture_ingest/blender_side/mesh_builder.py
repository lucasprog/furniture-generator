"""Turn layout Parts into a single Blender mesh object (runs inside Blender).

Why bmesh and not bpy.ops.mesh.primitive_cube_add + modifiers?
  * bpy.ops operators depend on UI context (active object, mode, selection). In headless
    batch runs that is fragile and slow (each op triggers depsgraph updates).
  * bmesh is a direct, in-memory mesh editing API: deterministic, fast, and the exact
    vertex positions are under our control - which is what "precise assets" needs.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from typing import Any

import bmesh
import bpy
from mathutils import Matrix, Vector

from furniture_ingest.blender_side import layouts
from furniture_ingest.blender_side.layouts import Part

ROLE_SLOT = {"primary": 0, "accent": 1}  # material slot index per part role
BEVEL_SEGMENTS = 2
SMOOTH_ANGLE_DEG = 30.0
UV_METERS_PER_TILE = 1.0  # 1 UV unit = 1 m of surface -> same texel density on every part


def _add_box(bm: bmesh.types.BMesh, part: Part) -> None:
    """Add one beveled box to ``bm``."""
    _add_beveled_box(bm, part, part.min, part.max)


def _add_beveled_box(
    bm: bmesh.types.BMesh,
    part: Part,
    lo: tuple[float, float, float],
    hi: tuple[float, float, float],
) -> None:
    size = Vector(hi) - Vector(lo)
    center = Vector(lo) + size / 2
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


def _add_lathe(bm: bmesh.types.BMesh, part: Part) -> None:
    """Spin a profile around the part's vertical axis (GUI: Edit Mode > Spin, 360 degrees).

    1. Lay the profile out as a chain of vertices on the +X side of the axis, like drawing
       half of the leg's silhouette.
    2. bmesh.ops.spin sweeps that chain around Z in LATHE_SEGMENTS steps, creating a ring of
       quads per profile segment. use_merge welds the last copy onto the first, so the
       surface closes into a tube with no seam of duplicate vertices.
    3. The tube is open at the bottom and top: fill each end loop with one face (GUI: select
       the boundary loop, F). Now the leg is a closed, watertight solid.
    """
    cx, cy, _ = part.center
    before = set(bm.faces)
    verts = [bm.verts.new((cx + r, cy, z)) for r, z in layouts.lathe_profile(part)]
    edges = [bm.edges.new(pair) for pair in zip(verts, verts[1:], strict=False)]
    bmesh.ops.spin(
        bm,
        geom=verts + edges,
        cent=(cx, cy, 0.0),
        axis=(0.0, 0.0, 1.0),
        angle=2 * math.pi,
        steps=layouts.LATHE_SEGMENTS,
        use_merge=True,
    )
    # use_merge deletes the original profile vertices (welded onto the last copy), so the
    # tube is found by comparing faces before/after rather than through `verts`.
    tube = [f for f in bm.faces if f not in before]
    boundary = {e for f in tube for e in f.edges if e.is_boundary}
    bmesh.ops.holes_fill(bm, edges=list(boundary), sides=layouts.LATHE_SEGMENTS)
    for face in bm.faces:
        if face not in before:
            face.material_index = ROLE_SLOT.get(part.role, 0)


def _add_bent(bm: bmesh.types.BMesh, part: Part) -> None:
    """A straight beveled board, sliced across its width and bent along a parabola.

    GUI equivalent: add a cube, bevel it, use Bisect (or Loop Cut) to add vertical cuts,
    then move each cut back by a different amount. The cuts are what make bending possible:
    a mesh can only bend where it has vertices.
    """
    thickness = layouts.bent_board_thickness(part)
    lo = (part.min[0], part.max[1] - thickness, part.min[2])
    before = set(bm.verts)
    _add_beveled_box(bm, part, lo, part.max)
    board = [v for v in bm.verts if v not in before]

    x0, x1 = part.min[0], part.max[0]
    for i in range(1, layouts.BEND_SLICES):
        x = x0 + (x1 - x0) * i / layouts.BEND_SLICES
        geom = list(board) + list({e for v in board for e in v.link_edges})
        geom += list({f for v in board for f in v.link_faces})
        cut = bmesh.ops.bisect_plane(bm, geom=geom, plane_co=(x, 0, 0), plane_no=(1, 0, 0))
        board += [g for g in cut["geom_cut"] if isinstance(g, bmesh.types.BMVert)]
    for v in board:
        v.co.y += layouts.bend_offset(part, v.co.x)


SHAPE_BUILDERS = {"box": _add_box, "lathe": _add_lathe, "bent": _add_bent}


def _box_project_uvs(faces: Iterable[bmesh.types.BMFace], uv_layer: Any) -> None:
    """World-space box projection (GUI: UV > Cube Projection, in meters).

    Each face is projected onto the axis plane its normal points to most (X, Y or Z) and
    UVs are the face's coordinates in meters / UV_METERS_PER_TILE. Result: a wood texture
    has the same grain scale on a thin leg and on a wide table top (uniform texel density),
    with no manual unwrapping. Right for flat boards; round parts use _cylinder_uvs.
    """
    for face in faces:
        n = face.normal
        axis = max(range(3), key=lambda i: abs(n[i]))
        u_axis, v_axis = {0: (1, 2), 1: (0, 2), 2: (0, 1)}[axis]
        for loop in face.loops:
            co = loop.vert.co
            loop[uv_layer].uv = (co[u_axis] / UV_METERS_PER_TILE, co[v_axis] / UV_METERS_PER_TILE)


def _cylinder_uvs(faces: Iterable[bmesh.types.BMFace], uv_layer: Any, part: Part) -> None:
    """Cylindrical unwrap for a lathe part (GUI: UV > Cylinder Projection).

    Side faces: U = angle around the axis x the part's radius (meters of arc, so the grain
    scale matches the boxes), V = height. The ring closes where the angle wraps from 360
    back to 0 degrees; the faces on that seam would otherwise get U values from both ends
    of the range and stretch across the whole texture, so their low-angle vertices are
    moved to angle + 360. Near-flat faces (the end caps) are projected from above instead.
    """
    cx, cy, _ = part.center
    radius = min(part.size[0], part.size[1]) / 2
    for face in faces:
        if abs(face.normal.z) > 0.7:
            for loop in face.loops:
                co = loop.vert.co
                loop[uv_layer].uv = (co.x / UV_METERS_PER_TILE, co.y / UV_METERS_PER_TILE)
            continue
        angles = [math.atan2(lp.vert.co.y - cy, lp.vert.co.x - cx) % (2 * math.pi)
                  for lp in face.loops]  # fmt: skip
        if max(angles) - min(angles) > math.pi:  # this face straddles the seam
            angles = [a + 2 * math.pi if a < math.pi else a for a in angles]
        for loop, angle in zip(face.loops, angles, strict=True):
            loop[uv_layer].uv = (
                angle * radius / UV_METERS_PER_TILE,
                loop.vert.co.z / UV_METERS_PER_TILE,
            )


def build_object(
    name: str, parts: list[Part], materials: list[bpy.types.Material]
) -> bpy.types.Object:
    bm = bmesh.new()
    try:
        uv_layer = bm.loops.layers.uv.verify()  # creates the UV map if missing
        for part in parts:
            before = set(bm.faces)
            SHAPE_BUILDERS[part.shape](bm, part)
            faces = [f for f in bm.faces if f not in before]
            # Make every face normal point outward, consistently per connected shell
            # (GUI: Mesh > Normals > Recalculate Outside). The UVs below use the normals.
            bmesh.ops.recalc_face_normals(bm, faces=faces)
            for face in faces:
                face.normal_update()
            if part.shape == "lathe":
                _cylinder_uvs(faces, uv_layer, part)
            else:
                _box_project_uvs(faces, uv_layer)
        bm.normal_update()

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
