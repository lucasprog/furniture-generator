"""Render the pipeline report (``reporting.build_report``) as ONE self-contained HTML file.

Self-contained means no server, no CDN and no external files: thumbnails are embedded as
base64 ``data:`` URIs and the CSS/JS is inline, so the file can be opened from disk, attached
to an email or archived as a build artifact. Links to the GLB / .blend / JSON report are
relative to the HTML file, so they keep working while the HTML stays next to ``var/``.

Standard library only (``html.escape`` + f-strings): one page does not justify a template
engine dependency, and every interpolated value goes through ``_e`` (HTML escaping).
"""

from __future__ import annotations

import base64
import html
import os
from pathlib import Path
from typing import Any

# status -> (status color role, icon, label, filter group)
STATUS_STYLE: dict[str, tuple[str, str, str, str]] = {
    "validated": ("good", "✓", "Validated", "pass"),
    "invalid": ("critical", "✕", "Invalid", "fail"),
    "generation_failed": ("critical", "✕", "Generation failed", "fail"),
    "generated": ("neutral", "◷", "Not validated yet", "pending"),
    "ingested": ("neutral", "◷", "Not generated yet", "pending"),
}


def _e(value: Any) -> str:
    return html.escape("" if value is None else str(value))


def _status(status: str) -> tuple[str, str, str, str]:
    return STATUS_STYLE.get(status, ("neutral", "•", status.replace("_", " ").title(), "pending"))


def _data_uri(path: str | None) -> str | None:
    if not path or not Path(path).is_file():
        return None
    data = base64.b64encode(Path(path).read_bytes()).decode("ascii")
    return f"data:image/png;base64,{data}"


def _link(path: str | None, out_dir: Path) -> str | None:
    """Relative URL from the HTML file to an asset file, or None if it does not exist."""
    if not path or not Path(path).exists():
        return None
    rel = os.path.relpath(Path(path).resolve(), out_dir.resolve())
    return Path(rel).as_posix()


# ----------------------------------------------------------------------------- sections
def _tiles(report: dict[str, Any]) -> str:
    counts = report["products_by_status"]
    total = sum(counts.values())
    tiles = [("neutral", "▦", "Products", total)]
    for status, count in counts.items():
        role, icon, label, _ = _status(status)
        tiles.append((role, icon, label, count))
    rejected_rows = len({(r["source_file"], r["source_row"]) for r in report["rejected_records"]})
    tiles.append(("serious", "!", "Rejected catalog rows", rejected_rows))
    return "\n".join(
        f'<div class="tile"><div class="tile-value">{count}</div>'
        f'<div class="tile-label"><span class="icon {role}" aria-hidden="true">{icon}</span>'
        f"{_e(label)}</div></div>"
        for role, icon, label, count in tiles
    )


def _check_list(product: dict[str, Any]) -> str:
    if product.get("error"):
        return f'<p class="issue"><span class="icon critical">✕</span>{_e(product["error"])}</p>'
    items = []
    for c in product["failed_checks"]:
        warning = c["severity"] == "warning"
        role, icon = ("warning", "!") if warning else ("critical", "✕")
        fix = f'<div class="fix">Fix: {_e(c["suggestion"])}</div>' if c["suggestion"] else ""
        items.append(
            f'<li><span class="icon {role}" aria-hidden="true">{icon}</span>'
            f"<div><code>{_e(c['check'])}</code> {_e(c['message'])}{fix}</div></li>"
        )
    return f'<ul class="issues">{"".join(items)}</ul>' if items else ""


def _card(product: dict[str, Any], out_dir: Path) -> str:
    role, icon, label, group = _status(product["status"])
    thumb = _data_uri(product.get("thumbnail"))
    image = (
        f'<img src="{thumb}" alt="Render of {_e(product["sku"])}" loading="lazy">'
        if thumb
        else '<div class="no-thumb">no thumbnail</div>'
    )
    w, d, h = product.get("dimensions_m") or (0, 0, 0)
    facts = [f"{w * 100:.0f} × {d * 100:.0f} × {h * 100:.0f} cm"]
    if product.get("triangles") is not None:
        facts.append(f"{product['triangles']:,} triangles")
    if product.get("checks_total"):
        facts.append(f"{product['checks_passed']}/{product['checks_total']} checks passed")
    links = [
        f'<a href="{_e(url)}">{name}</a>'
        for name, url in (
            ("GLB", _link(product.get("glb"), out_dir)),
            ("Report JSON", _link(product.get("report"), out_dir)),
        )
        if url
    ]
    version = product.get("generator_version")
    return f"""
<article class="card" data-group="{group}">
  <div class="thumb">{image}</div>
  <div class="card-body">
    <div class="card-head">
      <h3>{_e(product["sku"])}</h3>
      <span class="badge">
        <span class="icon {role}" aria-hidden="true">{icon}</span>{_e(label)}
      </span>
    </div>
    <p class="name">{_e(product.get("name"))} · {_e(product["category"])}</p>
    <p class="facts">{" · ".join(_e(f) for f in facts)}</p>
    {_check_list(product)}
    <p class="links">{" · ".join(links)}{" · generator " + _e(version) if version else ""}</p>
  </div>
</article>"""


def _rejected_table(report: dict[str, Any]) -> str:
    rows = report["rejected_records"]
    if not rows:
        return '<p class="muted">No catalog rows were rejected.</p>'
    body = "".join(
        f"<tr><td>{_e(r['source_file'])}:{_e(r['source_row'])}</td><td>{_e(r['sku'] or '?')}</td>"
        f"<td><code>{_e(r['check_name'])}</code></td><td>{_e(r['message'])}</td>"
        f"<td>{_e(r['suggestion'] or '')}</td></tr>"
        for r in rows
    )
    return (
        "<table><thead><tr><th>Row</th><th>SKU</th><th>Field</th><th>Problem</th>"
        f"<th>Suggested fix</th></tr></thead><tbody>{body}</tbody></table>"
    )


def _timing_chart(report: dict[str, Any]) -> str:
    """Horizontal bars, one series (average seconds per asset), longest stage first."""
    timings = report["stage_timings_s"]
    if not timings:
        return '<p class="muted">No timings recorded yet.</p>'
    stages = sorted(timings.items(), key=lambda kv: kv[1]["avg"], reverse=True)
    top = stages[0][1]["avg"] or 1.0
    total = sum(t["avg"] for _, t in stages) or 1.0
    bars = []
    for stage, t in stages:
        pct = 100 * t["avg"] / top
        tip = f"{stage}: avg {t['avg']:.3f} s, max {t['max']:.3f} s, {t['count']} asset(s)"
        bars.append(
            f'<div class="bar-row" tabindex="0" aria-label="{_e(tip)}">'
            f'<div class="bar-label">{_e(stage)}</div>'
            f'<div class="bar-track"><div class="bar" style="width:{pct:.2f}%"></div>'
            f'<span class="bar-value">{t["avg"]:.3f} s</span></div>'
            f'<div class="tooltip" role="tooltip"><strong>{_e(stage)}</strong><br>'
            f"avg {t['avg']:.3f} s · max {t['max']:.3f} s · n = {t['count']}<br>"
            f"{100 * t['avg'] / total:.0f}% of the time per asset</div></div>"
        )
    table = "".join(
        f"<tr><td>{_e(s)}</td><td>{t['avg']:.4f}</td><td>{t['max']:.4f}</td>"
        f"<td>{t['count']}</td></tr>"
        for s, t in stages
    )
    slowest, slowest_t = stages[0]
    return f"""
<p class="headline"><strong>{_e(slowest)}</strong> takes
{100 * slowest_t["avg"] / total:.0f}% of the time spent per asset.</p>
<div class="bars">{"".join(bars)}</div>
<details><summary>Show as table</summary>
<table><thead><tr><th>Stage</th><th>Avg (s)</th><th>Max (s)</th><th>Assets</th></tr></thead>
<tbody>{table}</tbody></table></details>"""


# ------------------------------------------------------------------------------ page
CSS = """
.viz-root {
  color-scheme: light;
  --surface-0: #f4f3f0; --surface-1: #fcfcfb; --border: #e2e1dc;
  --text-primary: #0b0b0b; --text-secondary: #52514e; --text-muted: #6f6e69;
  --series-1: #2a78d6;
  --good: #0ca30c; --warning: #fab219; --serious: #ec835a; --critical: #d03b3b;
  --neutral: #8a8984;
}
@media (prefers-color-scheme: dark) {
  .viz-root {
    color-scheme: dark;
    --surface-0: #121211; --surface-1: #1a1a19; --border: #33332f;
    --text-primary: #f0efec; --text-secondary: #c3c2b7; --text-muted: #9a998f;
    --series-1: #3987e5; --neutral: #9a998f;
  }
}
* { box-sizing: border-box; }
body { margin: 0; }
.viz-root { background: var(--surface-0); color: var(--text-primary); min-height: 100vh;
  font: 14px/1.45 system-ui, -apple-system, "Segoe UI", sans-serif; padding: 24px; }
main { max-width: 1200px; margin: 0 auto; }
h1 { font-size: 22px; margin: 0 0 4px; }
h2 { font-size: 16px; margin: 32px 0 12px; }
h3 { font-size: 15px; margin: 0; }
.muted, .subtitle { color: var(--text-secondary); }
.subtitle { margin: 0 0 20px; }
section.panel { background: var(--surface-1); border: 1px solid var(--border);
  border-radius: 8px; padding: 16px; }
.tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 12px; }
.tile { background: var(--surface-1); border: 1px solid var(--border); border-radius: 8px;
  padding: 12px 14px; }
.tile-value { font-size: 28px; font-weight: 600; font-variant-numeric: tabular-nums; }
.tile-label { color: var(--text-secondary); display: flex; gap: 6px; align-items: center; }
.icon { display: inline-grid; place-items: center; width: 18px; height: 18px; flex: none;
  border-radius: 50%; color: #fff; font-size: 11px; font-weight: 700; margin-right: 6px; }
.icon.good { background: var(--good); } .icon.critical { background: var(--critical); }
.icon.warning { background: var(--warning); color: #0b0b0b; }
.icon.serious { background: var(--serious); color: #0b0b0b; }
.icon.neutral { background: var(--neutral); }
.filters { display: flex; gap: 8px; margin: 0 0 12px; flex-wrap: wrap; }
.filters button { font: inherit; color: var(--text-primary); background: var(--surface-1);
  border: 1px solid var(--border); border-radius: 999px; padding: 4px 12px; cursor: pointer; }
.filters button[aria-pressed="true"] { border-color: var(--text-primary); font-weight: 600; }
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 16px; }
.card { background: var(--surface-1); border: 1px solid var(--border); border-radius: 8px;
  overflow: hidden; display: flex; flex-direction: column; }
.card[hidden] { display: none; }
.thumb { aspect-ratio: 1; background: #eceae5; display: grid; place-items: center; }
.thumb img { width: 100%; height: 100%; object-fit: cover; display: block; }
.no-thumb { color: #6f6e69; }
.card-body { padding: 12px 14px 14px; }
.card-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
.badge { display: inline-flex; align-items: center; font-size: 13px; white-space: nowrap; }
.name { margin: 2px 0 0; color: var(--text-secondary); }
.facts { margin: 6px 0 0; color: var(--text-secondary); font-variant-numeric: tabular-nums; }
.issues { list-style: none; padding: 0; margin: 10px 0 0; display: grid; gap: 8px; }
.issues li { display: flex; align-items: flex-start; }
.fix { color: var(--text-secondary); margin-top: 2px; }
.links { margin: 10px 0 0; color: var(--text-muted); font-size: 13px; }
a { color: var(--series-1); }
code { font-size: 12.5px; background: var(--surface-0); padding: 1px 4px; border-radius: 4px; }
table { width: 100%; border-collapse: collapse; font-size: 13px; }
th, td { text-align: left; padding: 6px 8px; border-bottom: 1px solid var(--border);
  vertical-align: top; }
th { color: var(--text-secondary); font-weight: 600; }
.headline { margin: 0 0 12px; }
.bars { display: grid; gap: 6px; }
.bar-row { position: relative; display: grid; grid-template-columns: 220px 1fr; gap: 12px;
  align-items: center; padding: 4px 0; outline: none; }
.bar-label { color: var(--text-secondary); text-align: right; font-size: 13px;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.bar-track { display: flex; align-items: center; gap: 8px; border-left: 1px solid var(--neutral);
  min-height: 24px; }
.bar { height: 16px; min-width: 2px; background: var(--series-1); border-radius: 0 4px 4px 0; }
.bar-value { font-size: 12.5px; font-variant-numeric: tabular-nums; white-space: nowrap; }
.bar-row:hover .bar, .bar-row:focus .bar { filter: brightness(1.12); }
.tooltip { display: none; position: absolute; left: 232px; top: 100%; z-index: 2;
  background: var(--surface-1); border: 1px solid var(--border); border-radius: 6px;
  padding: 8px 10px; font-size: 12.5px; box-shadow: 0 4px 16px rgb(0 0 0 / 0.15); }
.bar-row:hover .tooltip, .bar-row:focus .tooltip { display: block; }
details { margin-top: 12px; } summary { cursor: pointer; color: var(--text-secondary); }
"""

JS = """
document.querySelectorAll('.filters button').forEach(btn => {
  btn.addEventListener('click', () => {
    const group = btn.dataset.filter;
    document.querySelectorAll('.filters button')
      .forEach(b => b.setAttribute('aria-pressed', String(b === btn)));
    document.querySelectorAll('.card')
      .forEach(card => { card.hidden = group !== 'all' && card.dataset.group !== group; });
  });
});
"""


def _filters(products: list[dict[str, Any]]) -> str:
    groups = [_status(p["status"])[3] for p in products]
    options = [("all", "All", len(groups))] + [
        (g, label, groups.count(g))
        for g, label in (("fail", "Failing"), ("pass", "Passing"), ("pending", "Pending"))
        if g in groups
    ]
    return "".join(
        f'<button type="button" data-filter="{g}" aria-pressed="{str(g == "all").lower()}">'
        f"{label} ({n})</button>"
        for g, label, n in options
    )


def render_html(report: dict[str, Any], out_dir: Path) -> str:
    products = report["products"]
    # Failing products first: they are what the reader has to act on.
    order = {"fail": 0, "pending": 1, "pass": 2}
    ordered = sorted(products, key=lambda p: (order[_status(p["status"])[3]], p["sku"]))
    cards = "".join(_card(p, out_dir) for p in ordered)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Furniture ingest report</title>
<style>{CSS}</style>
</head>
<body>
<div class="viz-root"><main>
  <h1>Furniture ingest report</h1>
  <p class="subtitle">Generated {_e(report["generated_at"])} · {len(products)} product(s)</p>
  <div class="tiles">{_tiles(report)}</div>

  <h2>Products</h2>
  <div class="filters" role="group" aria-label="Filter products">{_filters(products)}</div>
  <div class="grid">{cards or '<p class="muted">No products yet.</p>'}</div>

  <h2>Average time per asset, by stage</h2>
  <section class="panel">{_timing_chart(report)}</section>

  <h2>Rejected catalog rows</h2>
  <section class="panel">{_rejected_table(report)}</section>
</main></div>
<script>{JS}</script>
</body>
</html>
"""


def write_html(report: dict[str, Any], out_path: Path) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(render_html(report, out_path.parent), encoding="utf-8")
    return out_path
