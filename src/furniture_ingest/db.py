"""SQLite persistence.

Plain ``sqlite3`` (no ORM): four tables, explicit SQL, easy to read in a review.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from furniture_ingest.models import (
    Category,
    Dimensions,
    IngestError,
    Product,
    SourceEvidence,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS products (
    id           INTEGER PRIMARY KEY,
    sku          TEXT NOT NULL UNIQUE,
    name         TEXT NOT NULL,
    category     TEXT NOT NULL,
    width_m      REAL NOT NULL CHECK (width_m > 0),
    depth_m      REAL NOT NULL CHECK (depth_m > 0),
    height_m     REAL NOT NULL CHECK (height_m > 0),
    material     TEXT NOT NULL,
    color        TEXT,
    shelf_count  INTEGER,
    variant      TEXT,
    leg_style    TEXT,
    status       TEXT NOT NULL DEFAULT 'ingested',
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS source_evidence (
    id           INTEGER PRIMARY KEY,
    product_id   INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    source_file  TEXT NOT NULL,
    source_row   INTEGER NOT NULL,
    source_url   TEXT,
    raw_width    TEXT,
    raw_depth    TEXT,
    raw_height   TEXT,
    raw_unit     TEXT,
    raw_record   TEXT NOT NULL,          -- JSON, exactly as read
    observed_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS generated_assets (
    id                INTEGER PRIMARY KEY,
    product_id        INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    status            TEXT NOT NULL,     -- generated | failed | validated | invalid
    generator_version TEXT NOT NULL,
    params            TEXT NOT NULL,     -- JSON job spec sent to Blender
    glb_path          TEXT,
    obj_path          TEXT,
    fbx_path          TEXT,
    blend_path        TEXT,
    thumbnail_path    TEXT,
    report_path       TEXT,
    triangle_count    INTEGER,
    timings           TEXT,              -- JSON {stage: seconds}
    attempts          INTEGER NOT NULL DEFAULT 1,
    error             TEXT,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS validation_results (
    id           INTEGER PRIMARY KEY,
    stage        TEXT NOT NULL CHECK (stage IN ('ingest', 'asset')),
    product_id   INTEGER REFERENCES products(id) ON DELETE CASCADE,
    asset_id     INTEGER REFERENCES generated_assets(id) ON DELETE CASCADE,
    sku          TEXT,
    source_file  TEXT,
    source_row   INTEGER,
    check_name   TEXT NOT NULL,
    passed       INTEGER NOT NULL,
    code         TEXT,
    message      TEXT NOT NULL,
    suggestion   TEXT,
    details      TEXT,                   -- JSON (measured/expected values)
    created_at   TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_evidence_product ON source_evidence(product_id);
CREATE INDEX IF NOT EXISTS ix_assets_product ON generated_assets(product_id);
CREATE INDEX IF NOT EXISTS ix_validation_asset ON validation_results(asset_id);
CREATE INDEX IF NOT EXISTS ix_validation_sku ON validation_results(sku);
"""


def utcnow() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)
        self._migrate()
        self._tx_depth = 0

    # Columns added after the first release (all TEXT, nullable), per table.
    _ADDED_COLUMNS: dict[str, tuple[str, ...]] = {
        "products": ("variant", "leg_style"),
        "generated_assets": ("obj_path", "fbx_path"),
    }

    def _migrate(self) -> None:
        """Add columns introduced after a database was created. CREATE TABLE IF NOT EXISTS
        never changes an existing table, so new columns need an explicit ALTER TABLE."""
        added = False
        for table, new_columns in self._ADDED_COLUMNS.items():
            columns = {r["name"] for r in self.conn.execute(f"PRAGMA table_info({table})")}
            for column in new_columns:
                if column not in columns:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT")
                    added = True
        if added:
            self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Commit on success, roll back on error. Re-entrant: nested blocks join the
        outermost one, so a caller can group many small writes into ONE commit
        (each commit is an fsync, which costs ~0.4 s on a Windows drive mounted in WSL)."""
        if self._tx_depth:
            self._tx_depth += 1
            try:
                yield self.conn
            finally:
                self._tx_depth -= 1
            return
        self._tx_depth = 1
        try:
            with self.conn:
                yield self.conn
        finally:
            self._tx_depth = 0

    # ---------------------------------------------------------------- products
    def upsert_product(self, product: Product) -> int:
        """Insert or update a product by SKU and record a new evidence row. Returns product id."""
        return self.upsert_products([product])[0]

    def upsert_products(self, products: Iterable[Product]) -> list[int]:
        """Upsert a whole batch in ONE transaction (one fsync instead of one per product)."""
        with self.transaction() as tx:
            return [self._upsert(tx, p) for p in products]

    def _upsert(self, tx: sqlite3.Connection, product: Product) -> int:
        now = utcnow()
        d = product.dimensions
        row = tx.execute(
            """
            INSERT INTO products (sku, name, category, width_m, depth_m, height_m,
                                  material, color, shelf_count, variant, leg_style,
                                  status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ingested', ?, ?)
            ON CONFLICT(sku) DO UPDATE SET
                name = excluded.name, category = excluded.category,
                width_m = excluded.width_m, depth_m = excluded.depth_m,
                height_m = excluded.height_m, material = excluded.material,
                color = excluded.color, shelf_count = excluded.shelf_count,
                variant = excluded.variant, leg_style = excluded.leg_style,
                status = 'ingested', updated_at = excluded.updated_at
            RETURNING id
            """,
            (
                product.sku,
                product.name,
                product.category.value,
                d.width,
                d.depth,
                d.height,
                product.material,
                product.color,
                product.shelf_count,
                product.variant,
                product.leg_style,
                now,
                now,
            ),
        ).fetchone()
        product_id = int(row["id"])
        ev = product.evidence
        tx.execute(
            """
            INSERT INTO source_evidence (product_id, source_file, source_row, source_url,
                raw_width, raw_depth, raw_height, raw_unit, raw_record, observed_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                product_id,
                ev.source_file,
                ev.source_row,
                ev.source_url,
                ev.raw_width,
                ev.raw_depth,
                ev.raw_height,
                ev.raw_unit,
                json.dumps(ev.raw_record, default=str),
                now,
            ),
        )
        return product_id

    def _product_from_row(self, row: sqlite3.Row) -> Product:
        ev = self.conn.execute(
            "SELECT * FROM source_evidence WHERE product_id = ? ORDER BY id DESC LIMIT 1",
            (row["id"],),
        ).fetchone()
        return Product(
            sku=row["sku"],
            name=row["name"],
            category=Category(row["category"]),
            dimensions=Dimensions(
                width=row["width_m"], depth=row["depth_m"], height=row["height_m"]
            ),
            material=row["material"],
            color=row["color"],
            shelf_count=row["shelf_count"],
            variant=row["variant"],
            leg_style=row["leg_style"],
            evidence=SourceEvidence(
                source_file=ev["source_file"],
                source_row=ev["source_row"],
                source_url=ev["source_url"],
                raw_width=ev["raw_width"],
                raw_depth=ev["raw_depth"],
                raw_height=ev["raw_height"],
                raw_unit=ev["raw_unit"],
                raw_record=json.loads(ev["raw_record"]),
            ),
        )

    def get_product(self, sku: str) -> Product | None:
        row = self.conn.execute("SELECT * FROM products WHERE sku = ?", (sku,)).fetchone()
        return self._product_from_row(row) if row else None

    def product_id(self, sku: str) -> int | None:
        row = self.conn.execute("SELECT id FROM products WHERE sku = ?", (sku,)).fetchone()
        return int(row["id"]) if row else None

    def list_products(
        self, *, status: str | None = None, skus: Iterable[str] | None = None
    ) -> list[Product]:
        sql, args = "SELECT * FROM products WHERE 1=1", []
        if status:
            sql += " AND status = ?"
            args.append(status)
        sku_list = list(skus or [])
        if sku_list:
            sql += f" AND sku IN ({','.join('?' * len(sku_list))})"
            args.extend(sku_list)
        rows = self.conn.execute(sql + " ORDER BY sku", args).fetchall()
        return [self._product_from_row(r) for r in rows]

    def product_status(self, sku: str) -> str | None:
        row = self.conn.execute("SELECT status FROM products WHERE sku = ?", (sku,)).fetchone()
        return row["status"] if row else None

    def set_product_status(self, sku: str, status: str) -> None:
        with self.transaction() as tx:
            tx.execute(
                "UPDATE products SET status = ?, updated_at = ? WHERE sku = ?",
                (status, utcnow(), sku),
            )

    # ---------------------------------------------------------------- ingest errors
    def clear_ingest_errors(self, source_file: str) -> None:
        """Forget earlier ingest errors of a file before re-ingesting it (no duplicates)."""
        with self.transaction() as tx:
            tx.execute(
                "DELETE FROM validation_results WHERE stage = 'ingest' AND source_file = ?",
                (source_file,),
            )

    def add_ingest_errors(self, errors: Iterable[IngestError]) -> int:
        now = utcnow()
        rows = [
            (e.sku, e.source_file, e.source_row, e.field, e.code, e.message, e.suggestion, now)
            for e in errors
        ]
        with self.transaction() as tx:
            tx.executemany(
                """
                INSERT INTO validation_results (stage, sku, source_file, source_row,
                    check_name, passed, code, message, suggestion, created_at)
                VALUES ('ingest', ?, ?, ?, ?, 0, ?, ?, ?, ?)
                """,
                rows,
            )
        return len(rows)

    # ---------------------------------------------------------------- assets
    def create_asset(self, sku: str, *, generator_version: str, params: dict[str, Any]) -> int:
        product_id = self.product_id(sku)
        if product_id is None:
            raise KeyError(sku)
        now = utcnow()
        with self.transaction() as tx:
            cur = tx.execute(
                """
                INSERT INTO generated_assets (product_id, status, generator_version, params,
                                              created_at, updated_at)
                VALUES (?, 'pending', ?, ?, ?, ?)
                """,
                (product_id, generator_version, json.dumps(params), now, now),
            )
        return int(cur.lastrowid or 0)

    _ASSET_COLUMNS = frozenset(
        {
            "status",
            "glb_path",
            "obj_path",
            "fbx_path",
            "blend_path",
            "thumbnail_path",
            "report_path",
            "triangle_count",
            "timings",
            "attempts",
            "error",
        }
    )

    def update_asset(self, asset_id: int, **fields: Any) -> None:
        unknown = set(fields) - self._ASSET_COLUMNS
        if unknown:
            raise ValueError(f"unknown asset columns: {sorted(unknown)}")
        if "timings" in fields and not isinstance(fields["timings"], str):
            fields["timings"] = json.dumps(fields["timings"])
        assignments = ", ".join(f"{k} = ?" for k in fields)
        with self.transaction() as tx:
            tx.execute(
                f"UPDATE generated_assets SET {assignments}, updated_at = ? WHERE id = ?",
                (*fields.values(), utcnow(), asset_id),
            )

    def latest_asset(self, sku: str) -> sqlite3.Row | None:
        return self.conn.execute(
            """
            SELECT a.* FROM generated_assets a JOIN products p ON p.id = a.product_id
            WHERE p.sku = ? ORDER BY a.id DESC LIMIT 1
            """,
            (sku,),
        ).fetchone()

    def ingest_errors_for(self, sku: str) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM validation_results WHERE stage = 'ingest' AND sku = ? ORDER BY id",
            (sku,),
        ).fetchall()

    # ---------------------------------------------------------------- asset checks
    def add_asset_checks(self, sku: str, asset_id: int, checks: Iterable[Any]) -> None:
        """Store one validation_results row per check (stage='asset'). Replaces earlier
        results for the same asset so re-validating does not duplicate rows."""
        product_id = self.product_id(sku)
        now = utcnow()
        with self.transaction() as tx:
            tx.execute(
                "DELETE FROM validation_results WHERE stage = 'asset' AND asset_id = ?",
                (asset_id,),
            )
            tx.executemany(
                """
                INSERT INTO validation_results (stage, product_id, asset_id, sku, check_name,
                    passed, code, message, suggestion, details, created_at)
                VALUES ('asset', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        product_id,
                        asset_id,
                        sku,
                        c.name,
                        int(c.passed),
                        c.severity.value,
                        c.message,
                        c.suggestion,
                        json.dumps(c.details, default=str),
                        now,
                    )
                    for c in checks
                ],
            )

    def asset_checks(self, asset_id: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM validation_results WHERE stage = 'asset' AND asset_id = ? ORDER BY id",
            (asset_id,),
        ).fetchall()
