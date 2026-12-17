"""Runtime configuration, read from environment variables prefixed with ``FI_``."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_BLENDER_PATH = "/mnt/d/Applications Installed/Blender/blender.exe"

# Triangle budgets per category. Procedural furniture is simple; anything above these
# numbers means a generator bug (e.g. runaway subdivision), not a "detailed" model.
DEFAULT_POLY_BUDGETS: dict[str, int] = {
    "table": 5_000,
    "chair": 8_000,
    "shelf": 6_000,
    "sofa": 15_000,
}


@dataclass(frozen=True)
class Settings:
    blender_path: str = DEFAULT_BLENDER_PATH
    db_path: Path = Path("var/furniture.db")
    output_dir: Path = Path("var/assets")
    # Bounding-box tolerance: a dimension passes if
    # |measured - declared| <= max(abs_tolerance, rel_tolerance * declared).
    bbox_abs_tolerance_m: float = 0.002
    bbox_rel_tolerance: float = 0.005
    blender_timeout_s: float = 300.0
    blender_retries: int = 2
    # Built React panel (`npm run build` in web/). Served at / when the folder exists.
    web_dir: Path = Path("web/dist")
    poly_budgets: dict[str, int] = field(default_factory=lambda: dict(DEFAULT_POLY_BUDGETS))

    @classmethod
    def from_env(cls) -> Settings:
        env = os.environ
        return cls(
            blender_path=env.get("FI_BLENDER_PATH", DEFAULT_BLENDER_PATH),
            db_path=Path(env.get("FI_DB_PATH", "var/furniture.db")),
            output_dir=Path(env.get("FI_OUTPUT_DIR", "var/assets")),
            bbox_abs_tolerance_m=float(env.get("FI_BBOX_ABS_TOLERANCE_M", 0.002)),
            bbox_rel_tolerance=float(env.get("FI_BBOX_REL_TOLERANCE", 0.005)),
            blender_timeout_s=float(env.get("FI_BLENDER_TIMEOUT_S", 300)),
            blender_retries=int(env.get("FI_BLENDER_RETRIES", 2)),
            web_dir=Path(env.get("FI_WEB_DIR", "web/dist")),
        )
