"""Catalog readers. Each yields (row_number, raw_record) without interpreting values.

Reading and interpreting are separate on purpose: a reader only fails if the *file* is
unreadable; a bad *record* is the normalizer's business and never aborts the batch.
"""

from __future__ import annotations

import csv
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

RawRecord = dict[str, Any]


class CatalogReadError(Exception):
    """The catalog file itself cannot be read (missing, wrong format, malformed JSON)."""


def _flatten(record: RawRecord) -> RawRecord:
    """Accept both flat records and a nested ``dimensions: {width, depth, height, unit}``."""
    dims = record.get("dimensions")
    if isinstance(dims, dict):
        flat = {k: v for k, v in record.items() if k != "dimensions"}
        for key in ("width", "depth", "height", "unit"):
            flat.setdefault(key, dims.get(key))
        return flat
    return record


def read_json(path: Path) -> Iterator[tuple[int, RawRecord]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CatalogReadError(f"cannot read JSON catalog {path}: {exc}") from exc
    items = data.get("products") if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise CatalogReadError(f"{path}: expected a list or an object with a 'products' list")
    for index, item in enumerate(items, start=1):
        yield index, _flatten(item) if isinstance(item, dict) else {"_invalid": item}


def read_csv(path: Path) -> Iterator[tuple[int, RawRecord]]:
    try:
        handle = path.open(newline="", encoding="utf-8-sig")  # -sig strips Excel's BOM
    except OSError as exc:
        raise CatalogReadError(f"cannot read CSV catalog {path}: {exc}") from exc
    with handle:
        reader = csv.DictReader(handle)
        # Row 1 is the header, so data rows start at 2 (matches what a spreadsheet shows).
        for row_number, row in enumerate(reader, start=2):
            yield row_number, {k.strip(): v for k, v in row.items() if k is not None}


def read_catalog(path: Path) -> Iterator[tuple[int, RawRecord]]:
    suffix = path.suffix.lower()
    if suffix == ".json":
        return read_json(path)
    if suffix == ".csv":
        return read_csv(path)
    raise CatalogReadError(f"unsupported catalog format '{suffix}' (expected .json or .csv)")
