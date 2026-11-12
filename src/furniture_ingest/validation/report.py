"""Validation report models (written as one JSON file per asset)."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class Severity(StrEnum):
    ERROR = "error"  # asset must not ship
    WARNING = "warning"  # asset ships, but someone should look at it


class CheckResult(BaseModel):
    name: str
    passed: bool
    severity: Severity = Severity.ERROR
    message: str
    suggestion: str | None = None  # how to fix it, when it failed
    details: dict[str, Any] = Field(default_factory=dict)


class ValidationReport(BaseModel):
    sku: str
    asset_id: int | None = None
    category: str
    generator_version: str | None = None
    status: str  # "pass" | "fail"
    declared_dimensions_m: dict[str, float]
    measured_dimensions_m: dict[str, float]
    checks: list[CheckResult]
    summary: dict[str, int]
    validated_at: str

    @property
    def passed(self) -> bool:
        return self.status == "pass"
