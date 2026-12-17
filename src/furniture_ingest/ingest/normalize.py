"""Turn raw catalog records into normalized Products, or a list of field-level errors."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from urllib.parse import urlparse

from furniture_ingest.blender_side.layouts import LEG_STYLE_CATEGORIES, LEG_STYLES, VARIANTS
from furniture_ingest.ingest.readers import RawRecord
from furniture_ingest.models import (
    CATEGORY_ALIASES,
    Category,
    Dimensions,
    IngestError,
    Product,
    SourceEvidence,
)
from furniture_ingest.units import TO_METERS, Unit, parse_number, parse_unit, to_meters

# Plausible (min, max) in meters for (width, depth, height). Values outside these ranges are
# almost always a unit mistake in the source catalog, so we reject them instead of
# generating a 12-meter chair.
PLAUSIBLE_RANGES: dict[Category, dict[str, tuple[float, float]]] = {
    Category.TABLE: {"width": (0.4, 3.5), "depth": (0.3, 1.6), "height": (0.3, 1.2)},
    Category.CHAIR: {"width": (0.3, 1.0), "depth": (0.3, 1.0), "height": (0.6, 1.4)},
    Category.SHELF: {"width": (0.3, 3.0), "depth": (0.15, 0.8), "height": (0.3, 2.8)},
    Category.SOFA: {"width": (0.9, 4.5), "depth": (0.6, 2.2), "height": (0.5, 1.3)},
}

DIMENSION_FIELDS = ("width", "depth", "height")
HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


@dataclass
class IngestResult:
    products: list[Product] = field(default_factory=list)
    errors: list[IngestError] = field(default_factory=list)

    @property
    def rejected_rows(self) -> int:
        return len({(e.source_file, e.source_row) for e in self.errors})


def _text(record: RawRecord, key: str) -> str | None:
    value = record.get(key)
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _suggest_unit(value: float, declared: Unit, low: float, high: float) -> str | None:
    """If another unit would make the value plausible, say which one."""
    for unit in Unit:
        if unit is not declared and low <= value * TO_METERS[unit] <= high:
            return f"value is plausible if the unit is '{unit}' instead of '{declared}'"
    return None


def normalize_record(
    record: RawRecord, *, source_file: str, source_row: int
) -> Product | list[IngestError]:
    sku = _text(record, "sku")
    errors: list[IngestError] = []

    def err(fld: str, code: str, message: str, suggestion: str | None = None) -> None:
        errors.append(
            IngestError(
                source_file=source_file,
                source_row=source_row,
                sku=sku,
                field=fld,
                code=code,
                message=message,
                suggestion=suggestion,
            )
        )

    if "_invalid" in record:
        err("record", "not_an_object", f"record is not an object: {record['_invalid']!r}")
        return errors

    if not sku:
        err("sku", "missing", "sku is required", "add a unique product identifier")
    name = _text(record, "name")
    if not name:
        err("name", "missing", "name is required")

    raw_category = _text(record, "category")
    category = CATEGORY_ALIASES.get(raw_category.lower()) if raw_category else None
    if raw_category is None:
        err("category", "missing", "category is required")
    elif category is None:
        err(
            "category",
            "unsupported",
            f"unsupported category '{raw_category}'",
            f"use one of: {', '.join(c.value for c in Category)}",
        )

    raw_unit = _text(record, "unit")
    unit = parse_unit(raw_unit)
    if raw_unit is None:
        err("unit", "missing", "dimension unit is required", "set unit to one of m, cm, mm, in")
    elif unit is None:
        err("unit", "unsupported", f"unknown unit '{raw_unit}'", "use one of m, cm, mm, in")

    meters: dict[str, float] = {}
    for dim in DIMENSION_FIELDS:
        raw = record.get(dim)
        value = parse_number(raw)
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            err(dim, "missing", f"{dim} is required")
        elif value is None:
            err(dim, "not_a_number", f"{dim} '{raw}' is not a number")
        elif value <= 0:
            err(dim, "not_positive", f"{dim} must be > 0, got {value}")
        elif unit is not None:
            meters[dim] = to_meters(value, unit)
            if category is not None:
                low, high = PLAUSIBLE_RANGES[category][dim]
                if not low <= meters[dim] <= high:
                    err(
                        dim,
                        "implausible",
                        f"{dim} {value} {unit} = {meters[dim]:.3f} m is outside the plausible "
                        f"range for a {category} ({low}-{high} m)",
                        _suggest_unit(value, unit, low, high),
                    )

    source_url = _text(record, "source_url")
    if source_url:
        parsed = urlparse(source_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            err("source_url", "invalid", f"source_url '{source_url}' is not an http(s) URL")

    color = _text(record, "color")
    if color and not HEX_COLOR.match(color):
        err("color", "invalid", f"color '{color}' is not #RRGGBB", "use a hex color like #8B5A2B")

    shelf_count: int | None = None
    raw_shelves = _text(record, "shelf_count")
    if raw_shelves is not None:
        number = parse_number(raw_shelves)
        if number is None or number != int(number) or not 1 <= number <= 12:
            err("shelf_count", "invalid", f"shelf_count '{raw_shelves}' must be an integer 1-12")
        else:
            shelf_count = int(number)

    # Variant: which recipe of the category to build (the first one is the default).
    raw_variant = _text(record, "variant")
    variant: str | None = None
    if category is not None:
        allowed = VARIANTS[category.value]
        variant = raw_variant.lower() if raw_variant else allowed[0]
        if variant not in allowed:
            err(
                "variant",
                "unsupported",
                f"unknown {category.value} variant '{raw_variant}'",
                f"use one of: {', '.join(allowed)}",
            )

    raw_leg_style = _text(record, "leg_style")
    leg_style = raw_leg_style.lower() if raw_leg_style else None
    if leg_style is not None and category is not None:
        if category.value not in LEG_STYLE_CATEGORIES:
            err(
                "leg_style",
                "not_applicable",
                f"a {category.value} has no legs, leg_style '{raw_leg_style}' cannot apply",
                "remove leg_style for this product",
            )
        elif leg_style not in LEG_STYLES:
            err(
                "leg_style",
                "unsupported",
                f"unknown leg_style '{raw_leg_style}'",
                f"use one of: {', '.join(LEG_STYLES)}",
            )

    if errors:
        return errors

    assert sku and name and category  # narrowed by the checks above
    return Product(
        sku=sku,
        name=name,
        category=category,
        dimensions=Dimensions(**meters),
        material=(_text(record, "material") or "wood").lower(),
        color=color.upper() if color else None,
        shelf_count=shelf_count,
        variant=variant,
        leg_style=leg_style,
        evidence=SourceEvidence(
            source_file=source_file,
            source_row=source_row,
            source_url=source_url,
            raw_width=_text(record, "width"),
            raw_depth=_text(record, "depth"),
            raw_height=_text(record, "height"),
            raw_unit=raw_unit,
            raw_record={k: v for k, v in record.items() if v is not None},
        ),
    )


def normalize_batch(records: Iterable[tuple[int, RawRecord]], *, source_file: str) -> IngestResult:
    """Normalize every record; bad records become errors, never exceptions."""
    result = IngestResult()
    seen: dict[str, int] = {}
    for row, record in records:
        outcome = normalize_record(record, source_file=source_file, source_row=row)
        if isinstance(outcome, list):
            result.errors.extend(outcome)
            continue
        if outcome.sku in seen:
            result.errors.append(
                IngestError(
                    source_file=source_file,
                    source_row=row,
                    sku=outcome.sku,
                    field="sku",
                    code="duplicate",
                    message=f"sku '{outcome.sku}' already seen at row {seen[outcome.sku]}",
                    suggestion="deduplicate the catalog or make SKUs unique",
                )
            )
            continue
        seen[outcome.sku] = row
        result.products.append(outcome)
    return result
