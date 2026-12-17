"""Parametric furniture layouts: dimensions in, list of parts out.

Pure Python on purpose (no bpy): the geometry *decisions* (where each board/leg goes, which
radius a turned leg has at which height) are unit-tested on the host; Blender only turns the
parts into a mesh.

Part shapes:
  * "box"   - beveled box (Add Cube + Bevel).
  * "lathe" - a side profile spun 360 degrees around a vertical axis (the Spin tool in Edit
              Mode, like a wood lathe): round, tapered and turned legs.
  * "bent"  - a board bent backwards along a parabola (Bisect it into slices, then move the
              slices): curved chair backrests.

Conventions (meters, Blender Z-up):
  * X = width, Y = depth, Z = height.
  * Origin at the floor center: the overall bounding box is
    [-W/2, W/2] x [-D/2, D/2] x [0, H].
  * Front of the furniture faces -Y (Blender's "front" view looks along +Y).
Every layout MUST span that bounding box exactly - that is what the validator checks.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

GENERATOR_VERSION = "1.2.0"

# Vertices per lathe ring. Must be a multiple of 4 so that there is a vertex exactly at
# 0, 90, 180 and 270 degrees: those vertices touch the part's bounding box, which keeps the
# measured size of a round leg equal to its declared square section.
LATHE_SEGMENTS = 16
BEND_SLICES = 12  # a bent board is cut into this many slices along X

# Lathe profiles: (t, r) pairs from bottom to top. t = fraction of the part height (0..1),
# r = fraction of the maximum radius (0..1]. Every profile reaches r = 1 somewhere, so the
# part fills its bounding box. Heights must strictly increase (no flat steps).
TAPERED_PROFILE: tuple[tuple[float, float], ...] = ((0.0, 0.6), (1.0, 1.0))
TURNED_PROFILE: tuple[tuple[float, float], ...] = (
    (0.00, 0.60),  # foot
    (0.03, 0.78),  # foot bead
    (0.06, 0.78),
    (0.09, 0.55),
    (0.55, 0.68),  # long slender shaft, widening slowly
    (0.72, 0.88),  # ring
    (0.80, 0.88),
    (0.84, 0.62),  # neck
    (0.93, 0.78),
    (0.97, 1.00),  # collar under the square block
    (1.00, 1.00),
)
LEG_PROFILES = {"tapered": TAPERED_PROFILE, "turned": TURNED_PROFILE}
LEG_STYLES = ("square", *LEG_PROFILES)
LEG_STYLE_CATEGORIES = ("table", "chair", "sofa")  # shelves stand on a plinth, no legs


@dataclass(frozen=True)
class Part:
    name: str
    min: tuple[float, float, float]
    max: tuple[float, float, float]
    role: str = "primary"  # "primary" (main material) or "accent" (legs, frame...)
    bevel: float = 0.002  # edge rounding radius in meters; 0 = sharp
    shape: str = "box"  # "box" | "lathe" | "bent"
    profile: tuple[tuple[float, float], ...] = ()  # lathe only, see TURNED_PROFILE
    bend: float = 0.0  # bent only: how far the board's ends come forward (-Y), meters

    @property
    def size(self) -> tuple[float, float, float]:
        return (self.max[0] - self.min[0], self.max[1] - self.min[1], self.max[2] - self.min[2])

    @property
    def center(self) -> tuple[float, float, float]:
        return tuple((lo + hi) / 2 for lo, hi in zip(self.min, self.max, strict=True))  # type: ignore[return-value]


def box(
    name: str,
    x: tuple[float, float],
    y: tuple[float, float],
    z: tuple[float, float],
    role: str = "primary",
    bevel: float = 0.002,
) -> Part:
    """Box from (min, max) intervals per axis. Bevel is clamped to fit the thinnest side."""
    lo = (min(x), min(y), min(z))
    hi = (max(x), max(y), max(z))
    thinnest = min(h - lo_ for lo_, h in zip(lo, hi, strict=True))
    return Part(name, lo, hi, role, min(bevel, thinnest * 0.25))


def lathe(
    name: str,
    center_xy: tuple[float, float],
    radius: float,
    z: tuple[float, float],
    profile: tuple[tuple[float, float], ...],
    role: str = "accent",
) -> Part:
    """Round part spun around a vertical axis; its bounding box is a square of side 2*radius."""
    cx, cy = center_xy
    return Part(
        name,
        (cx - radius, cy - radius, min(z)),
        (cx + radius, cy + radius, max(z)),
        role,
        bevel=0.0,  # the profile itself shapes the edges; bevel does not apply to a lathe
        shape="lathe",
        profile=profile,
    )


def bent_board(
    name: str,
    x: tuple[float, float],
    z: tuple[float, float],
    back_y: float,
    thickness: float,
    bend: float,
    role: str = "primary",
    bevel: float = 0.004,
) -> Part:
    """Board whose back face is at ``back_y`` in the middle and ``back_y - bend`` at both
    ends (a parabola), so the board wraps around whoever leans on it."""
    x0, x1 = min(x), max(x)
    z0, z1 = min(z), max(z)
    thinnest = min(x1 - x0, thickness, z1 - z0)
    return Part(
        name,
        (x0, back_y - thickness - bend, z0),
        (x1, back_y, z1),
        role,
        bevel=min(bevel, thinnest * 0.25),
        shape="bent",
        bend=bend,
    )


# ------------------------------------------------------------ shape math (used by Blender)
def lathe_profile(part: Part) -> list[tuple[float, float]]:
    """The profile in meters: (radius, z) pairs from bottom to top."""
    r_max = min(part.size[0], part.size[1]) / 2
    return [(r * r_max, part.min[2] + t * part.size[2]) for t, r in part.profile]


def lathe_vertices(part: Part) -> list[tuple[float, float, float]]:
    """Every vertex of the spun surface, at the same angles Blender's spin produces."""
    cx, cy, _ = part.center
    out = []
    for i in range(LATHE_SEGMENTS):
        a = 2 * math.pi * i / LATHE_SEGMENTS
        ca, sa = round(math.cos(a), 12), round(math.sin(a), 12)
        out += [(cx + r * ca, cy + r * sa, z) for r, z in lathe_profile(part)]
    return out


def bend_offset(part: Part, x: float) -> float:
    """Y offset of a bent board at ``x``: 0 in the middle, -bend at both ends."""
    half = part.size[0] / 2
    u = (x - part.center[0]) / half  # -1 .. 1 across the board
    return -part.bend * u * u


def bent_board_thickness(part: Part) -> float:
    return part.size[1] - part.bend


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _leg_style(params: dict[str, Any], default: str) -> str:
    style = params.get("leg_style") or default
    if style not in LEG_STYLES:
        raise ValueError(f"unknown leg_style '{style}', expected one of {LEG_STYLES}")
    return style


# --------------------------------------------------------------------------- table
def table(w: float, d: float, h: float, params: dict[str, Any]) -> list[Part]:
    top_t = _clamp(h * 0.05, 0.018, 0.045)  # top thickness
    leg = _clamp(min(w, d) * 0.07, 0.035, 0.08)  # square leg section
    inset = leg * 0.5  # legs slightly inside the top edge
    apron_h = _clamp(h * 0.12, 0.05, 0.10)
    apron_t = 0.02
    hx, hy = w / 2, d / 2
    leg_top = h - top_t

    style = _leg_style(params, default="turned")

    parts = [box("top", (-hx, hx), (-hy, hy), (leg_top, h), bevel=0.003)]
    lx0, lx1 = -hx + inset, hx - inset - leg
    ly0, ly1 = -hy + inset, hy - inset - leg
    az = (leg_top - apron_h, leg_top)
    block_bottom = az[0] - 0.015  # square block where the aprons are joined to the leg
    for i, (x0, y0) in enumerate([(lx0, ly0), (lx1, ly0), (lx0, ly1), (lx1, ly1)]):
        if style == "square":
            parts.append(box(f"leg_{i}", (x0, x0 + leg), (y0, y0 + leg), (0, leg_top), "accent"))
            continue
        # Turned legs keep a square block at the top (as on a real lathe-turned leg) so the
        # flat aprons have a flat face to meet; the round part runs from the floor up.
        parts.append(
            box(f"leg_{i}_block", (x0, x0 + leg), (y0, y0 + leg), (block_bottom, leg_top), "accent")
        )
        parts.append(
            lathe(
                f"leg_{i}",
                (x0 + leg / 2, y0 + leg / 2),
                leg / 2,
                (0, block_bottom),
                LEG_PROFILES[style],
            )
        )
    # Aprons: boards under the top connecting the legs (stiffness + realism).
    ax0, ax1 = lx0 + leg, lx1
    ay0, ay1 = ly0 + leg, ly1
    parts += [
        box("apron_front", (ax0, ax1), (ly0 + leg * 0.3, ly0 + leg * 0.3 + apron_t), az),
        box("apron_back", (ax0, ax1), (ly1 + leg * 0.7 - apron_t, ly1 + leg * 0.7), az),
        box("apron_left", (lx0 + leg * 0.3, lx0 + leg * 0.3 + apron_t), (ay0, ay1), az),
        box("apron_right", (lx1 + leg * 0.7 - apron_t, lx1 + leg * 0.7), (ay0, ay1), az),
    ]
    return parts


# --------------------------------------------------------------------------- chair
def _chair_frame(w: float, h: float, params: dict[str, Any]) -> tuple[float, float]:
    """(seat height, leg section): shared by every chair variant so they line up."""
    seat_h = _clamp(params.get("seat_height") or h * 0.55, 0.38, min(0.52, h - 0.15))
    leg = _clamp(w * 0.08, 0.03, 0.05)
    return seat_h, leg


def chair(w: float, d: float, h: float, params: dict[str, Any]) -> list[Part]:
    seat_h, leg = _chair_frame(w, h, params)
    seat_t = 0.03
    # The backrest is centered on the back posts, so it may not be thicker than a post
    # (otherwise it would stick out of the declared depth).
    back_t = min(_clamp(d * 0.05, 0.02, 0.035), leg)
    hx, hy = w / 2, d / 2
    seat_bottom = seat_h - seat_t

    style = _leg_style(params, default="tapered")

    parts = [box("seat", (-hx, hx), (-hy, hy), (seat_bottom, seat_h), bevel=0.004)]
    # Front legs stop under the seat; back legs continue up as the backrest posts.
    for name, x0 in (("leg_fl", -hx), ("leg_fr", hx - leg)):
        if style == "square":
            parts.append(box(name, (x0, x0 + leg), (-hy, -hy + leg), (0, seat_bottom), "accent"))
        else:
            parts.append(
                lathe(
                    name,
                    (x0 + leg / 2, -hy + leg / 2),
                    leg / 2,
                    (0, seat_bottom),
                    LEG_PROFILES[style],
                )  # fmt: skip
            )
    # The posts stay square: the backrest is joined to their flat inner faces.
    parts.append(box("post_bl", (-hx, -hx + leg), (hy - leg, hy), (0, h), "accent"))
    parts.append(box("post_br", (hx - leg, hx), (hy - leg, hy), (0, h), "accent"))
    # Curved backrest between the posts: its middle bows back toward the rear edge and its
    # ends come forward by `bend`, wrapping around the sitter's back. The ends stay inside
    # the posts' depth (bend + 0.15*leg < leg) so the backrest visibly meets the posts.
    back_z0 = seat_h + (h - seat_h) * 0.35
    parts.append(
        bent_board(
            "backrest",
            (-hx + leg, hx - leg),
            (back_z0, h - 0.01),
            back_y=hy - leg * 0.15,
            thickness=back_t,
            bend=leg * 0.6,
        )
    )
    # Stretchers between legs at low height. They run to the leg centers so they still
    # reach a round leg, whose surface is up to half a leg inside the square footprint.
    sz = (0.12, 0.14)
    sy = (-hy + leg / 2, hy - leg / 2)
    parts.append(box("stretcher_l", (-hx + leg * 0.25, -hx + leg * 0.75), sy, sz, "accent"))
    parts.append(box("stretcher_r", (hx - leg * 0.75, hx - leg * 0.25), sy, sz, "accent"))
    return parts


def armchair(w: float, d: float, h: float, params: dict[str, Any]) -> list[Part]:
    """A classic chair plus two armrests.

    Each armrest is two boxes, built in the leg's "column" (the same X/Y footprint as the
    front leg), so the arms stay inside the declared width and never touch the backrest,
    which starts where the posts end:
      * arm_support_*: a short vertical post standing on the seat, above the front leg;
      * arm_*: a horizontal rail from the front edge back to the backrest post.
    """
    seat_h, leg = _chair_frame(w, h, params)
    hx, hy = w / 2, d / 2
    rail_t = 0.025  # rail thickness (height of the board)
    # Elbow height: ~22 cm above the seat, but always below the top of the backrest.
    arm_top = _clamp(seat_h + 0.22, seat_h + 0.10, h - 0.05)
    rail_bottom = arm_top - rail_t

    parts = chair(w, d, h, params)
    for side, x0 in (("l", -hx), ("r", hx - leg)):
        x = (x0, x0 + leg)
        parts.append(
            box(f"arm_support_{side}", x, (-hy, -hy + leg), (seat_h, rail_bottom), "accent")
        )
        parts.append(
            box(f"arm_{side}", x, (-hy, hy - leg), (rail_bottom, arm_top), "accent", bevel=0.005)
        )
    return parts


# --------------------------------------------------------------------------- shelf
def shelf(w: float, d: float, h: float, params: dict[str, Any]) -> list[Part]:
    board = _clamp(w * 0.025, 0.016, 0.025)
    back_t = 0.006
    plinth = _clamp(h * 0.04, 0.04, 0.08)  # raised bottom shelf
    hx, hy = w / 2, d / 2
    count = params.get("shelf_count") or max(2, round(h / 0.35))

    parts = [
        box("side_l", (-hx, -hx + board), (-hy, hy), (0, h)),
        box("side_r", (hx - board, hx), (-hy, hy), (0, h)),
        box("top", (-hx + board, hx - board), (-hy, hy), (h - board, h)),
        box("back", (-hx + board, hx - board), (hy - back_t, hy), (plinth, h - board), bevel=0),
        box("plinth", (-hx + board, hx - board), (-hy + 0.02, -hy + 0.02 + board), (0, plinth)),
    ]
    # `count` horizontal boards from the plinth up, evenly spaced below the top.
    inner_bottom, inner_top = plinth, h - board
    pitch = (inner_top - inner_bottom) / count
    for i in range(count):
        z0 = inner_bottom + i * pitch
        parts.append(
            box(f"shelf_{i}", (-hx + board, hx - board), (-hy, hy - back_t), (z0, z0 + board))
        )
    return parts


# --------------------------------------------------------------------------- sofa
def sofa(w: float, d: float, h: float, params: dict[str, Any]) -> list[Part]:
    leg_h = _clamp(h * 0.12, 0.06, 0.15)
    leg = 0.05
    arm_w = _clamp(w * 0.08, 0.12, 0.25)
    back_d = _clamp(d * 0.22, 0.15, 0.28)
    base_top = leg_h + _clamp(h * 0.25, 0.15, 0.25)  # frame under the cushions
    seat_top = _clamp(h * 0.52, base_top + 0.08, h - 0.15)
    arm_top = _clamp(h * 0.72, seat_top + 0.05, h)
    hx, hy = w / 2, d / 2
    soft = 0.03  # generous bevel = upholstered look

    parts = [
        box("base", (-hx, hx), (-hy, hy), (leg_h, base_top), bevel=0.015),
        box("arm_l", (-hx, -hx + arm_w), (-hy, hy), (base_top, arm_top), bevel=soft),
        box("arm_r", (hx - arm_w, hx), (-hy, hy), (base_top, arm_top), bevel=soft),
        box("back", (-hx + arm_w, hx - arm_w), (hy - back_d, hy), (base_top, h), bevel=soft),
    ]
    inner_w = w - 2 * arm_w
    seats = max(1, min(4, round(inner_w / 0.6)))
    gap = 0.005
    cw = inner_w / seats
    for i in range(seats):
        x0 = -hx + arm_w + i * cw
        parts.append(
            box(
                f"cushion_{i}",
                (x0 + gap, x0 + cw - gap),
                (-hy, hy - back_d),
                (base_top, seat_top),
                bevel=soft,
            )
        )
    inset = 0.04
    style = _leg_style(params, default="tapered")
    for i, (x, y) in enumerate(
        [
            (-hx + inset, -hy + inset),
            (hx - inset - leg, -hy + inset),
            (-hx + inset, hy - inset - leg),
            (hx - inset - leg, hy - inset - leg),
        ]
    ):
        if style == "square":
            parts.append(
                box(f"leg_{i}", (x, x + leg), (y, y + leg), (0, leg_h), "accent", bevel=0.003)
            )
        else:
            parts.append(
                lathe(
                    f"leg_{i}", (x + leg / 2, y + leg / 2), leg / 2, (0, leg_h), LEG_PROFILES[style]
                )  # fmt: skip
            )
    return parts


Layout = Callable[[float, float, float, dict[str, Any]], list[Part]]

# category -> variant -> recipe. The FIRST variant of each category is its default.
# To add a variant: write a recipe function and add one line here; ingestion, the API's
# /options and the web panel all read their choices from this table.
LAYOUTS: dict[str, dict[str, Layout]] = {
    "table": {"standard": table},
    "chair": {"classic": chair, "armchair": armchair},
    "shelf": {"standard": shelf},
    "sofa": {"standard": sofa},
}
VARIANTS: dict[str, tuple[str, ...]] = {c: tuple(v) for c, v in LAYOUTS.items()}


def build_layout(category: str, w: float, d: float, h: float, params: dict[str, Any]) -> list[Part]:
    params = params or {}
    try:
        variants = LAYOUTS[category]
    except KeyError:
        raise ValueError(f"no layout for category '{category}'") from None
    variant = params.get("variant") or VARIANTS[category][0]
    try:
        layout = variants[variant]
    except KeyError:
        raise ValueError(
            f"unknown variant '{variant}' for {category}, expected one of {VARIANTS[category]}"
        ) from None
    return layout(w, d, h, params)


def bounds(parts: list[Part]) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    lo = tuple(min(p.min[i] for p in parts) for i in range(3))
    hi = tuple(max(p.max[i] for p in parts) for i in range(3))
    return lo, hi  # type: ignore[return-value]
