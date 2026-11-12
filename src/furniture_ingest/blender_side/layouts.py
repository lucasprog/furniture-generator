"""Parametric furniture layouts: dimensions in, list of axis-aligned boxes out.

Pure Python on purpose (no bpy): the geometry *decisions* (where each board/leg goes) are
unit-tested on the host; Blender only turns the boxes into a mesh.

Conventions (meters, Blender Z-up):
  * X = width, Y = depth, Z = height.
  * Origin at the floor center: the overall bounding box is
    [-W/2, W/2] x [-D/2, D/2] x [0, H].
  * Front of the furniture faces -Y (Blender's "front" view looks along +Y).
Every layout MUST span that bounding box exactly - that is what the validator checks.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

GENERATOR_VERSION = "1.0.0"


@dataclass(frozen=True)
class Part:
    name: str
    min: tuple[float, float, float]
    max: tuple[float, float, float]
    role: str = "primary"  # "primary" (main material) or "accent" (legs, frame...)
    bevel: float = 0.002  # edge rounding radius in meters; 0 = sharp

    @property
    def size(self) -> tuple[float, float, float]:
        return (self.max[0] - self.min[0], self.max[1] - self.min[1], self.max[2] - self.min[2])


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


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


# --------------------------------------------------------------------------- table
def table(w: float, d: float, h: float, params: dict[str, Any]) -> list[Part]:
    top_t = _clamp(h * 0.05, 0.018, 0.045)  # top thickness
    leg = _clamp(min(w, d) * 0.07, 0.035, 0.08)  # square leg section
    inset = leg * 0.5  # legs slightly inside the top edge
    apron_h = _clamp(h * 0.12, 0.05, 0.10)
    apron_t = 0.02
    hx, hy = w / 2, d / 2
    leg_top = h - top_t

    parts = [box("top", (-hx, hx), (-hy, hy), (leg_top, h), bevel=0.003)]
    lx0, lx1 = -hx + inset, hx - inset - leg
    ly0, ly1 = -hy + inset, hy - inset - leg
    for i, (x0, y0) in enumerate([(lx0, ly0), (lx1, ly0), (lx0, ly1), (lx1, ly1)]):
        parts.append(box(f"leg_{i}", (x0, x0 + leg), (y0, y0 + leg), (0, leg_top), "accent"))
    # Aprons: boards under the top connecting the legs (stiffness + realism).
    az = (leg_top - apron_h, leg_top)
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
def chair(w: float, d: float, h: float, params: dict[str, Any]) -> list[Part]:
    seat_h = _clamp(params.get("seat_height") or h * 0.55, 0.38, min(0.52, h - 0.15))
    seat_t = 0.03
    leg = _clamp(w * 0.08, 0.03, 0.05)
    # The backrest is centered on the back posts, so it may not be thicker than a post
    # (otherwise it would stick out of the declared depth).
    back_t = min(_clamp(d * 0.05, 0.02, 0.035), leg)
    hx, hy = w / 2, d / 2
    seat_bottom = seat_h - seat_t

    parts = [box("seat", (-hx, hx), (-hy, hy), (seat_bottom, seat_h), bevel=0.004)]
    # Front legs stop under the seat; back legs continue up as the backrest posts.
    parts.append(box("leg_fl", (-hx, -hx + leg), (-hy, -hy + leg), (0, seat_bottom), "accent"))
    parts.append(box("leg_fr", (hx - leg, hx), (-hy, -hy + leg), (0, seat_bottom), "accent"))
    parts.append(box("post_bl", (-hx, -hx + leg), (hy - leg, hy), (0, h), "accent"))
    parts.append(box("post_br", (hx - leg, hx), (hy - leg, hy), (0, h), "accent"))
    # Backrest panel between the posts, upper part of the back.
    back_z0 = seat_h + (h - seat_h) * 0.35
    parts.append(
        box(
            "backrest",
            (-hx + leg, hx - leg),
            (hy - leg / 2 - back_t / 2, hy - leg / 2 + back_t / 2),
            (back_z0, h - 0.01),
            bevel=0.004,
        )
    )
    # Stretchers between legs at low height.
    sz = (0.12, 0.14)
    parts.append(
        box(
            "stretcher_l", (-hx + leg * 0.25, -hx + leg * 0.75), (-hy + leg, hy - leg), sz, "accent"
        )
    )
    parts.append(
        box("stretcher_r", (hx - leg * 0.75, hx - leg * 0.25), (-hy + leg, hy - leg), sz, "accent")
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
    for i, (x, y) in enumerate(
        [
            (-hx + inset, -hy + inset),
            (hx - inset - leg, -hy + inset),
            (-hx + inset, hy - inset - leg),
            (hx - inset - leg, hy - inset - leg),
        ]
    ):
        parts.append(box(f"leg_{i}", (x, x + leg), (y, y + leg), (0, leg_h), "accent", bevel=0.003))
    return parts


LAYOUTS = {"table": table, "chair": chair, "shelf": shelf, "sofa": sofa}


def build_layout(category: str, w: float, d: float, h: float, params: dict[str, Any]) -> list[Part]:
    try:
        layout = LAYOUTS[category]
    except KeyError:
        raise ValueError(f"no layout for category '{category}'") from None
    return layout(w, d, h, params or {})


def bounds(parts: list[Part]) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    lo = tuple(min(p.min[i] for p in parts) for i in range(3))
    hi = tuple(max(p.max[i] for p in parts) for i in range(3))
    return lo, hi  # type: ignore[return-value]
