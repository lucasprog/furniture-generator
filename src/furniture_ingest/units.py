"""Length units and conversion to meters (the pipeline's internal unit)."""

from __future__ import annotations

from enum import StrEnum


class Unit(StrEnum):
    M = "m"
    CM = "cm"
    MM = "mm"
    IN = "in"


TO_METERS: dict[Unit, float] = {
    Unit.M: 1.0,
    Unit.CM: 0.01,
    Unit.MM: 0.001,
    Unit.IN: 0.0254,
}

_ALIASES: dict[str, Unit] = {
    "m": Unit.M,
    "meter": Unit.M,
    "meters": Unit.M,
    "metre": Unit.M,
    "metres": Unit.M,
    "cm": Unit.CM,
    "centimeter": Unit.CM,
    "centimeters": Unit.CM,
    "mm": Unit.MM,
    "millimeter": Unit.MM,
    "millimeters": Unit.MM,
    "in": Unit.IN,
    "inch": Unit.IN,
    "inches": Unit.IN,
    '"': Unit.IN,
}


def parse_unit(raw: str | None) -> Unit | None:
    """Return the Unit for a free-text unit label, or None if unrecognized."""
    if raw is None:
        return None
    return _ALIASES.get(raw.strip().lower())


def parse_number(raw: object) -> float | None:
    """Parse a catalog number. Accepts ints/floats and strings with '.' or ',' decimals."""
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int | float):
        return float(raw)
    if isinstance(raw, str):
        text = raw.strip().replace(" ", "")
        if not text:
            return None
        # "1.234,5" (pt-BR/EU thousands + decimal comma) vs "1,234.5" (US)
        if "," in text and "." in text:
            if text.rfind(",") > text.rfind("."):
                text = text.replace(".", "").replace(",", ".")
            else:
                text = text.replace(",", "")
        else:
            text = text.replace(",", ".")
        try:
            return float(text)
        except ValueError:
            return None
    return None


def to_meters(value: float, unit: Unit) -> float:
    # Round to micrometers: removes float noise (0.35000000000000003) and is far below any
    # manufacturing tolerance.
    return round(value * TO_METERS[unit], 6)
