"""Pipeline status report: what is where, what failed and why, and how long steps take."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from typing import Any

from furniture_ingest.db import Database, utcnow


def build_report(db: Database) -> dict[str, Any]:
    conn = db.conn
    statuses = Counter(
        row["status"] for row in conn.execute("SELECT status FROM products").fetchall()
    )

    # Latest asset per product (generated_assets keeps every attempt).
    latest = conn.execute(
        """
        SELECT p.sku, p.name, p.category, p.status AS product_status,
               p.width_m, p.depth_m, p.height_m, a.*
        FROM products p
        LEFT JOIN generated_assets a ON a.id = (
            SELECT MAX(id) FROM generated_assets WHERE product_id = p.id
        )
        ORDER BY p.sku
        """
    ).fetchall()

    products, stage_times = [], defaultdict(list)
    for row in latest:
        failed_checks, checks = [], []
        if row["id"] is not None:
            checks = db.asset_checks(row["id"])
            failed_checks = [
                {"check": r["check_name"], "severity": r["code"], "message": r["message"],
                 "suggestion": r["suggestion"]}
                for r in checks
                if not r["passed"]
            ]  # fmt: skip
            for stage, seconds in json.loads(row["timings"] or "{}").items():
                stage_times[stage].append(seconds)
        products.append(
            {
                "sku": row["sku"],
                "name": row["name"],
                "category": row["category"],
                "dimensions_m": [row["width_m"], row["depth_m"], row["height_m"]],
                "generator_version": row["generator_version"],
                "checks_total": len(checks),
                "checks_passed": sum(bool(r["passed"]) for r in checks),
                "status": row["product_status"],
                "triangles": row["triangle_count"],
                "attempts": row["attempts"],
                "glb": row["glb_path"],
                "thumbnail": row["thumbnail_path"],
                "report": row["report_path"],
                "error": row["error"],
                "failed_checks": failed_checks,
            }
        )

    rejected = conn.execute(
        """
        SELECT source_file, source_row, sku, check_name, code, message, suggestion
        FROM validation_results WHERE stage = 'ingest'
        ORDER BY source_file, source_row, id
        """
    ).fetchall()

    return {
        "generated_at": utcnow(),
        "products_by_status": dict(sorted(statuses.items())),
        "products": products,
        "rejected_records": [dict(r) for r in rejected],
        "stage_timings_s": {
            stage: {
                "count": len(values),
                "avg": round(sum(values) / len(values), 4),
                "max": round(max(values), 4),
            }
            for stage, values in sorted(stage_times.items())
        },
    }


def format_report(report: dict[str, Any]) -> str:
    lines = ["Products by status:"]
    for status, count in report["products_by_status"].items():
        lines.append(f"  {status:<18} {count}")

    lines += ["", f"{'SKU':<16} {'CATEGORY':<8} {'STATUS':<18} {'TRIS':>6}  ISSUES"]
    for p in report["products"]:
        issues = ", ".join(c["check"] for c in p["failed_checks"]) or (p["error"] or "-")
        tris = p["triangles"] if p["triangles"] is not None else "-"
        lines.append(f"{p['sku']:<16} {p['category']:<8} {p['status']:<18} {tris:>6}  {issues}")

    if report["rejected_records"]:
        lines += ["", "Rejected catalog records:"]
        for r in report["rejected_records"]:
            hint = f"  -> {r['suggestion']}" if r["suggestion"] else ""
            lines.append(
                f"  {r['source_file']}:{r['source_row']} [{r['sku'] or '?'}] "
                f"{r['check_name']}: {r['message']}{hint}"
            )

    if report["stage_timings_s"]:
        lines += ["", "Stage timings (per asset, seconds):"]
        for stage, t in report["stage_timings_s"].items():
            lines.append(
                f"  {stage:<28} avg {t['avg']:>7.3f}   max {t['max']:>7.3f}   n={t['count']}"
            )
    return "\n".join(lines)
