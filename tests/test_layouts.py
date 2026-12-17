"""Layout geometry tests - pure Python, no Blender needed."""

import itertools

import pytest

from furniture_ingest.blender_side.layouts import (
    LAYOUTS,
    LEG_STYLES,
    VARIANTS,
    bounds,
    build_layout,
)
from furniture_ingest.ingest.normalize import PLAUSIBLE_RANGES
from furniture_ingest.models import Category


def _dimension_grid(category: Category):
    """Every combination of (min, mid, max) of the plausible range per axis: 27 cases."""
    ranges = PLAUSIBLE_RANGES[category]
    axes = []
    for dim in ("width", "depth", "height"):
        lo, hi = ranges[dim]
        axes.append((lo, (lo + hi) / 2, hi))
    return list(itertools.product(*axes))


CASES = [(c.value, dims) for c in Category for dims in _dimension_grid(c)]


def test_every_category_has_a_layout():
    assert set(LAYOUTS) == {c.value for c in Category}


@pytest.mark.parametrize(("category", "dims"), CASES)
def test_layout_spans_declared_bounding_box_exactly(category, dims):
    w, d, h = dims
    parts = build_layout(category, w, d, h, {})
    lo, hi = bounds(parts)
    assert lo == pytest.approx((-w / 2, -d / 2, 0.0), abs=1e-9)
    assert hi == pytest.approx((w / 2, d / 2, h), abs=1e-9)


@pytest.mark.parametrize(("category", "dims"), CASES)
def test_parts_are_solid_and_bevel_fits(category, dims):
    for part in build_layout(category, *dims, {}):
        assert all(s > 0.001 for s in part.size), f"{part.name} is degenerate: {part.size}"
        # A bevel wider than half the thinnest side would self-intersect.
        assert part.bevel < min(part.size) / 2, part.name


@pytest.mark.parametrize("count", [1, 3, 5, 12])
def test_shelf_count_param(count):
    parts = build_layout("shelf", 0.8, 0.3, 1.8, {"shelf_count": count})
    assert sum(p.name.startswith("shelf_") for p in parts) == count


def test_sofa_cushions_scale_with_width():
    def cushions(w):
        return sum(p.name.startswith("cushion_") for p in build_layout("sofa", w, 0.9, 0.85, {}))

    assert cushions(1.0) < cushions(2.1) <= cushions(3.5)


def test_unknown_category():
    with pytest.raises(ValueError):
        build_layout("lamp", 1, 1, 1, {})


# ------------------------------------------------------------------ non-box shapes
from furniture_ingest.blender_side.layouts import (  # noqa: E402
    LATHE_SEGMENTS,
    LEG_PROFILES,
    bend_offset,
    bent_board_thickness,
    lathe_vertices,
)

LEGGED = [c for c in CASES if c[0] in ("table", "chair", "sofa")]


def test_lathe_segments_hit_the_bounding_box():
    # A vertex at 0/90/180/270 degrees is what makes a round leg touch its bbox.
    assert LATHE_SEGMENTS % 4 == 0


@pytest.mark.parametrize("style", sorted(LEG_PROFILES))
def test_leg_profiles_are_well_formed(style):
    profile = LEG_PROFILES[style]
    ts = [t for t, _ in profile]
    rs = [r for _, r in profile]
    assert ts[0] == 0 and ts[-1] == 1
    assert all(a < b for a, b in zip(ts, ts[1:], strict=False)), "heights must strictly increase"
    assert all(0 < r <= 1 for r in rs), "radius 0 would collapse a ring into a point"
    assert max(rs) == 1, "the profile must reach the full radius to fill its bbox"


@pytest.mark.parametrize("style", LEG_STYLES)
@pytest.mark.parametrize(("category", "dims"), LEGGED)
def test_lathe_vertices_span_their_part_exactly(category, dims, style):
    """The real vertices Blender will create must land exactly on the declared part box."""
    for part in build_layout(category, *dims, {"leg_style": style}):
        if part.shape != "lathe":
            continue
        xs, ys, zs = zip(*lathe_vertices(part), strict=True)
        assert (min(xs), min(ys), min(zs)) == pytest.approx(part.min, abs=1e-9)
        assert (max(xs), max(ys), max(zs)) == pytest.approx(part.max, abs=1e-9)


@pytest.mark.parametrize(("category", "dims"), LEGGED)
def test_square_style_is_boxes_only(category, dims):
    parts = build_layout(category, *dims, {"leg_style": "square"})
    assert all(p.shape in ("box", "bent") for p in parts)


@pytest.mark.parametrize(("category", "default"), [("table", 4), ("chair", 2), ("sofa", 4)])
def test_default_legs_are_round(category, default):
    lo, hi = PLAUSIBLE_RANGES[Category(category)]["width"]
    parts = build_layout(category, (lo + hi) / 2, 0.6, 0.8, {})
    assert sum(p.shape == "lathe" for p in parts) == default


@pytest.mark.parametrize(("category", "dims"), [c for c in CASES if c[0] == "chair"])
def test_chair_backrest_bends_but_still_meets_the_posts(category, dims):
    parts = {p.name: p for p in build_layout(category, *dims, {})}
    back, post = parts["backrest"], parts["post_br"]
    assert back.shape == "bent" and back.bend > 0
    assert bent_board_thickness(back) > 0.01
    assert bend_offset(back, back.center[0]) == 0
    assert bend_offset(back, back.max[0]) == pytest.approx(-back.bend)
    # Back face at the ends must still be inside the posts' depth, or there is a gap.
    end_back_y = back.max[1] + bend_offset(back, back.max[0])
    assert post.min[1] < end_back_y <= post.max[1]


def test_unknown_leg_style():
    with pytest.raises(ValueError, match="leg_style"):
        build_layout("table", 1.2, 0.8, 0.75, {"leg_style": "cabriole"})


# --------------------------------------------------------------------------- variants
CHAIR_DIMS = _dimension_grid(Category.CHAIR)


def test_every_category_has_a_default_variant():
    assert set(VARIANTS) == {c.value for c in Category}
    assert all(len(v) >= 1 for v in VARIANTS.values())
    assert VARIANTS["chair"] == ("classic", "armchair")


@pytest.mark.parametrize("style", LEG_STYLES)
@pytest.mark.parametrize("dims", CHAIR_DIMS)
def test_armchair_spans_bounding_box_with_every_leg_style(dims, style):
    w, d, h = dims
    parts = build_layout("chair", w, d, h, {"variant": "armchair", "leg_style": style})
    lo, hi = bounds(parts)
    assert lo == pytest.approx((-w / 2, -d / 2, 0.0), abs=1e-9)
    assert hi == pytest.approx((w / 2, d / 2, h), abs=1e-9)
    for part in parts:  # solid parts whose rounded edges fit (as in the grid test above)
        assert all(s > 0.001 for s in part.size), part.name
        assert part.bevel < min(part.size) / 2, part.name


@pytest.mark.parametrize("dims", CHAIR_DIMS)
def test_armrests_sit_on_the_seat_and_reach_the_posts(dims):
    parts = {p.name: p for p in build_layout("chair", *dims, {"variant": "armchair"})}
    seat, back = parts["seat"], parts["backrest"]
    for side in ("l", "r"):
        support, rail, post = (
            parts[f"arm_support_{side}"],
            parts[f"arm_{side}"],
            parts[f"post_b{side}"],
        )
        assert support.min[2] == pytest.approx(seat.max[2])  # stands on the seat
        assert support.max[2] == pytest.approx(rail.min[2])  # carries the rail
        assert rail.max[1] == pytest.approx(post.min[1])  # rail meets the back post
        assert rail.max[2] < post.max[2]  # elbows below the top of the backrest
        # Same X column as the post, so the rail never cuts into the backrest.
        assert (rail.min[0], rail.max[0]) == pytest.approx((post.min[0], post.max[0]))
        assert rail.max[0] <= back.min[0] + 1e-9 or rail.min[0] >= back.max[0] - 1e-9


def test_classic_chair_is_the_default_and_has_no_arms():
    default = build_layout("chair", 0.5, 0.5, 0.9, {})
    classic = build_layout("chair", 0.5, 0.5, 0.9, {"variant": "classic"})
    assert default == classic
    assert not any(p.name.startswith("arm") for p in default)


def test_unknown_variant():
    with pytest.raises(ValueError, match="variant 'rocking'"):
        build_layout("chair", 0.5, 0.5, 0.9, {"variant": "rocking"})
