"""GLB export and thumbnail rendering (runs inside Blender)."""

from __future__ import annotations

import math
from typing import Any

import bpy
from mathutils import Vector

THUMB_SIZE = 512


def export_glb(obj: bpy.types.Object, path: str) -> None:
    """Export one object as a binary glTF (.glb) - the format web viewers, AR and engines use.

    GUI equivalent: select the object, File > Export > glTF 2.0, format "glTF Binary".
    * export_yup: glTF is Y-up, Blender is Z-up; the exporter rotates the DATA, so the
      file is correct for every glTF consumer (three.js, Unity, Unreal, model-viewer...).
    * export_apply: bake modifiers into the mesh (we have none today; future-proof).
    * export_extras: custom properties (sku, generator_version) go into the glTF "extras",
      so a GLB found on a server can always be traced back to its product.
    """
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.export_scene.gltf(
        filepath=path,
        export_format="GLB",
        use_selection=True,
        export_yup=True,
        export_apply=True,
        export_extras=True,
        export_materials="EXPORT",
        export_normals=True,
    )


def export_obj(obj: bpy.types.Object, path: str) -> None:
    """Export one object as Wavefront OBJ (+ a .mtl file with its materials).

    GUI equivalent: select the object, File > Export > Wavefront (.obj).
    OBJ is the oldest, most widely supported mesh format: almost every 3D tool opens it.
    It stores only geometry (vertices, faces, UVs, normals); colors go in a separate
    .mtl ("material library") file written next to it, which the .obj references by name.
    * forward_axis/up_axis: OBJ has no fixed convention, but -Z forward / Y up is what
      most tools expect. Like glTF, the exporter rotates the DATA on the way out.
    * export_triangulated_mesh=False: keep quads, so the file stays easy to edit.
    * path_mode="STRIP": write file names only, no absolute paths from this machine.
    """
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.wm.obj_export(
        filepath=path,
        export_selected_objects=True,
        forward_axis="NEGATIVE_Z",
        up_axis="Y",
        apply_modifiers=True,
        export_normals=True,
        export_uv=True,
        export_materials=True,
        export_triangulated_mesh=False,
        path_mode="STRIP",
    )


def _look_at(cam: bpy.types.Object, target: Vector) -> None:
    direction = target - cam.location
    cam.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()


def render_thumbnail(obj: bpy.types.Object, path: str, engine: str = "BLENDER_EEVEE_NEXT") -> str:
    """Render a product shot: 3/4 view, soft studio light, floor with a contact shadow.

    Everything added here (camera, lights, floor) is created AFTER the .blend was saved,
    so the delivered asset file stays clean. Returns the engine actually used.
    """
    scene = bpy.context.scene
    lo = Vector(obj.bound_box[0])
    hi = Vector(obj.bound_box[6])
    size = hi - lo
    center = (lo + hi) / 2

    # Floor: a big white plane at z=0 so the furniture casts a shadow and looks grounded.
    bpy.ops.mesh.primitive_plane_add(size=max(size) * 20, location=(0, 0, 0))
    floor = bpy.context.active_object
    floor_mat = bpy.data.materials.new("thumb_floor")
    floor_mat.use_nodes = True
    floor_mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (
        0.8,
        0.8,
        0.8,
        1,
    )
    floor_mat.node_tree.nodes["Principled BSDF"].inputs["Roughness"].default_value = 1.0
    floor.data.materials.append(floor_mat)

    # Camera: 3/4 view from the front-right, a bit above. Distance chosen so the whole
    # bounding sphere fits in the field of view, whatever the furniture size.
    cam_data = bpy.data.cameras.new("thumb_cam")
    cam_data.lens = 50
    cam = bpy.data.objects.new("thumb_cam", cam_data)
    scene.collection.objects.link(cam)
    scene.camera = cam
    radius = size.length / 2
    fov = 2 * math.atan(cam_data.sensor_width / (2 * cam_data.lens))
    distance = radius / math.sin(fov / 2) * 1.05
    # ~30 degrees above the horizon: a classic product-shot angle, and high enough that
    # the floor's horizon stays out of frame.
    view_dir = Vector((0.6, -1.0, 0.75)).normalized()  # right, front (-Y), up
    cam.location = center + view_dir * distance
    _look_at(cam, center)
    cam_data.clip_end = distance * 100

    # Lights: a strong key light from the front-left and a soft sky (world) for fill.
    key = bpy.data.objects.new("key", bpy.data.lights.new("key", type="SUN"))
    key.data.energy = 3.0
    key.data.angle = math.radians(15)  # soft shadow edges
    key.rotation_euler = (math.radians(50), 0, math.radians(-35))
    scene.collection.objects.link(key)
    world = bpy.data.worlds.new("thumb_world")
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.9, 0.92, 0.95, 1)
    world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.8
    scene.world = world

    render = scene.render
    render.resolution_x = render.resolution_y = THUMB_SIZE
    render.resolution_percentage = 100
    render.image_settings.file_format = "PNG"
    render.filepath = path
    # "Standard" keeps catalog colors faithful; the default AgX tone mapping is
    # filmic and would desaturate the product's real color.
    scene.view_settings.view_transform = "Standard"
    # Slightly under-expose (like a camera's exposure dial) so white furniture keeps its
    # shading instead of blowing out against the bright background.
    scene.view_settings.exposure = -0.5

    try:
        render.engine = engine
        if engine == "BLENDER_EEVEE_NEXT":
            scene.eevee.taa_render_samples = 32
        bpy.ops.render.render(write_still=True)
        return engine
    except RuntimeError:
        # No GPU context (e.g. a CI container): fall back to the CPU-only Workbench engine.
        render.engine = "BLENDER_WORKBENCH"
        scene.display.shading.light = "STUDIO"
        scene.display.shading.color_type = "MATERIAL"
        scene.display.shading.show_shadows = True
        bpy.ops.render.render(write_still=True)
        return "BLENDER_WORKBENCH"


def file_info(path: str) -> dict[str, Any]:
    import os

    return {"path": path, "bytes": os.path.getsize(path) if os.path.exists(path) else 0}
