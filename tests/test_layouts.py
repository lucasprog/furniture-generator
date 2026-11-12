"""Layout geometry tests - pure Python, no Blender needed."""

import itertools

import pytest

from furniture_ingest.blender_side.layouts import LAYOUTS, bounds, build_layout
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
