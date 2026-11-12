import pytest

from furniture_ingest.units import Unit, parse_number, parse_unit, to_meters


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (75, 75.0),
        (0.5, 0.5),
        ("82", 82.0),
        ("45,5", 45.5),
        ("1.234,5", 1234.5),
        ("1,234.5", 1234.5),
        (" 12 ", 12.0),
        ("", None),
        ("abc", None),
        (None, None),
        (True, None),
    ],
)
def test_parse_number(raw, expected):
    assert parse_number(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("cm", Unit.CM), ("MM", Unit.MM), ("inches", Unit.IN), ('"', Unit.IN), ("parsec", None)],
)
def test_parse_unit(raw, expected):
    assert parse_unit(raw) is expected


@pytest.mark.parametrize(
    ("value", "unit", "meters"),
    [(160, Unit.CM, 1.6), (420, Unit.MM, 0.42), (31.5, Unit.IN, 0.8001), (2.1, Unit.M, 2.1)],
)
def test_to_meters(value, unit, meters):
    assert to_meters(value, unit) == pytest.approx(meters)
