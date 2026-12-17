from pathlib import Path

import pytest

from furniture_ingest.ingest import CatalogReadError, normalize_batch, read_catalog
from furniture_ingest.ingest.normalize import normalize_record
from furniture_ingest.models import Category, Product

SAMPLES = Path(__file__).parent.parent / "data" / "samples"


def _valid(**overrides):
    record = {
        "sku": "X-1",
        "name": "Thing",
        "category": "table",
        "width": 120,
        "depth": 60,
        "height": 75,
        "unit": "cm",
    }
    record.update(overrides)
    return record


def _codes(outcome) -> set[tuple[str, str]]:
    assert isinstance(outcome, list), f"expected errors, got {outcome!r}"
    return {(e.field, e.code) for e in outcome}


def test_valid_record_is_normalized_to_meters():
    product = normalize_record(_valid(), source_file="f.json", source_row=1)
    assert isinstance(product, Product)
    assert product.dimensions.as_tuple() == pytest.approx((1.2, 0.6, 0.75))
    assert product.evidence.raw_width == "120"
    assert product.evidence.raw_unit == "cm"


def test_category_alias():
    product = normalize_record(_valid(category="Desk"), source_file="f", source_row=1)
    assert isinstance(product, Product)
    assert product.category is Category.TABLE


def test_collects_all_errors_of_a_row():
    outcome = normalize_record(
        _valid(sku="", height=None, unit="furlongs", color="brown"),
        source_file="f",
        source_row=3,
    )
    assert _codes(outcome) >= {
        ("sku", "missing"),
        ("height", "missing"),
        ("unit", "unsupported"),
        ("color", "invalid"),
    }


def test_implausible_dimension_suggests_unit():
    # A chair declared as 450 x 520 x 900 *cm* is really millimeters.
    outcome = normalize_record(
        _valid(category="chair", width=450, depth=520, height=900, unit="cm"),
        source_file="f",
        source_row=1,
    )
    assert ("height", "implausible") in _codes(outcome)
    height_error = next(e for e in outcome if e.field == "height")
    assert height_error.suggestion and "'mm'" in height_error.suggestion


@pytest.mark.parametrize(
    ("field", "value", "code"),
    [
        ("width", -10, "not_positive"),
        ("width", "wide", "not_a_number"),
        ("category", "lamp", "unsupported"),
        ("source_url", "ftp://x", "invalid"),
        ("shelf_count", "2.5", "invalid"),
    ],
)
def test_field_errors(field, value, code):
    outcome = normalize_record(_valid(**{field: value}), source_file="f", source_row=1)
    assert (field, code) in _codes(outcome)


def test_batch_never_raises_and_flags_duplicates():
    rows = [(1, _valid()), (2, {"_invalid": 42}), (3, _valid(name="Again"))]
    result = normalize_batch(rows, source_file="f")
    assert [p.sku for p in result.products] == ["X-1"]
    assert {(e.source_row, e.code) for e in result.errors} == {
        (2, "not_an_object"),
        (3, "duplicate"),
    }


def test_sample_json_catalog():
    path = SAMPLES / "catalog.json"
    result = normalize_batch(read_catalog(path), source_file=path.name)
    assert {p.sku for p in result.products} == {
        "TBL-OAK-160",
        "TBL-WAL-COFFEE",
        "CHR-ASH-01",
        "CHR-MTL-02",
        "SHF-PINE-5",
        "SOF-GRY-3S",
    }
    assert result.rejected_rows == 4


def test_sample_csv_catalog():
    path = SAMPLES / "catalog.csv"
    result = normalize_batch(read_catalog(path), source_file=path.name)
    assert {p.sku for p in result.products} == {"DSK-WHT-120", "SHF-OAK-3", "SOF-BLU-2S"}
    # CSV rows are numbered like a spreadsheet: header is row 1.
    assert {e.source_row for e in result.errors} == {5, 6}


def test_unreadable_catalog(tmp_path):
    bad = tmp_path / "broken.json"
    bad.write_text("{not json")
    with pytest.raises(CatalogReadError):
        list(read_catalog(bad))
    with pytest.raises(CatalogReadError):
        read_catalog(tmp_path / "catalog.xlsx")


# --------------------------------------------------------------------------- variant/legs
def _normalize(**overrides):
    return normalize_record(_valid(**overrides), source_file="f", source_row=1)


def test_variant_defaults_to_the_first_recipe_of_the_category():
    assert _normalize().variant == "standard"
    assert _normalize(category="chair", width=50, depth=50, height=90).variant == "classic"


def test_armchair_variant_and_leg_style_are_normalized():
    product = _normalize(category="chair", width=60, depth=55, height=90,
                         variant=" Armchair ", leg_style="TURNED")  # fmt: skip
    assert (product.variant, product.leg_style) == ("armchair", "turned")


def test_leg_style_is_optional():
    assert _normalize().leg_style is None  # the recipe picks its own default


def test_unknown_variant_lists_the_category_choices():
    errors = _normalize(category="chair", width=50, depth=50, height=90, variant="rocking")
    assert _codes(errors) == {("variant", "unsupported")}
    assert errors[0].suggestion == "use one of: classic, armchair"


def test_unknown_leg_style():
    assert _codes(_normalize(leg_style="cabriole")) == {("leg_style", "unsupported")}


def test_leg_style_on_a_shelf_is_rejected():
    errors = _normalize(category="shelf", width=80, depth=30, height=180, leg_style="square")
    assert _codes(errors) == {("leg_style", "not_applicable")}
