"""Domain models shared across the pipeline."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class Category(StrEnum):
    TABLE = "table"
    CHAIR = "chair"
    SHELF = "shelf"
    SOFA = "sofa"


CATEGORY_ALIASES: dict[str, Category] = {
    "table": Category.TABLE,
    "dining table": Category.TABLE,
    "coffee table": Category.TABLE,
    "desk": Category.TABLE,
    "chair": Category.CHAIR,
    "dining chair": Category.CHAIR,
    "shelf": Category.SHELF,
    "shelving": Category.SHELF,
    "bookshelf": Category.SHELF,
    "bookcase": Category.SHELF,
    "sofa": Category.SOFA,
    "couch": Category.SOFA,
    "settee": Category.SOFA,
}


class Dimensions(BaseModel):
    """Overall bounding dimensions in meters. width=X, depth=Y, height=Z."""

    width: float = Field(gt=0)
    depth: float = Field(gt=0)
    height: float = Field(gt=0)

    def as_tuple(self) -> tuple[float, float, float]:
        return (self.width, self.depth, self.height)


class SourceEvidence(BaseModel):
    """Where a product's facts came from, with the values exactly as declared."""

    source_file: str
    source_row: int
    source_url: str | None = None
    raw_width: str | None = None
    raw_depth: str | None = None
    raw_height: str | None = None
    raw_unit: str | None = None
    raw_record: dict[str, Any] = Field(default_factory=dict)


class Product(BaseModel):
    """A normalized, validated catalog product ready for generation."""

    sku: str
    name: str
    category: Category
    dimensions: Dimensions
    material: str = "wood"
    color: str | None = None  # "#RRGGBB"
    shelf_count: int | None = None
    variant: str | None = None  # e.g. chair: "classic" | "armchair"; None = category default
    leg_style: str | None = None  # "square" | "tapered" | "turned"; None = category default
    evidence: SourceEvidence


class IngestError(BaseModel):
    """One problem found in one field of one catalog record."""

    source_file: str
    source_row: int
    sku: str | None
    field: str
    code: str
    message: str
    suggestion: str | None = None
