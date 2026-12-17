# furniture-ingest

**Catalog data in, validated 3D assets out.** A Python + headless Blender pipeline that reads
furniture catalogs (JSON/CSV), normalizes and validates the product data, procedurally models
each product from its dimensions, checks every generated model against the catalog, and
delivers a GLB, a rendered thumbnail and a machine-readable validation report.

![Generated assets](docs/images/generated-assets.png)

*Nine products from the sample catalogs: tables, chairs, shelves and sofas, each generated from
its catalog dimensions and validated to match them.*

---

## Contents
- [What it does](#what-it-does)
- [Architecture](#architecture)
- [How to run](#how-to-run)
- [Procedural modeling with bpy](#procedural-modeling-with-bpy)
- [Validation](#validation)
- [Operations: logging, retries, metrics, tests](#operations-logging-retries-metrics-tests)
- [HTTP API](#http-api)
- [Web panel](#web-panel)
- [Limitations and next steps](#limitations-and-next-steps)
- [How I used AI](#how-i-used-ai)

## What it does

| Step | Command | Output |
|---|---|---|
| 1. **Ingest** | `furniture-ingest ingest catalog.json catalog.csv` | Products normalized to meters in SQLite; every bad row explained, the batch never aborts |
| 2. **Generate** | `furniture-ingest generate` | Per product: `.blend`, `.glb`, `.obj` + `.mtl`, `.fbx`, `thumbnail.png` (headless Blender, one process per batch) |
| 3. **Validate** | `furniture-ingest validate` | Per product: `validation_report.json` with 11 checks, each failure with a reason and a fix |
| 4. **Report** | `furniture-ingest report [--json out.json] [--html out.html]` | Status per product, failures, rejected rows, timings per stage; `--html` writes one self-contained page with thumbnails |
| (API) | `furniture-ingest serve` | `POST /products`, `GET /products/{sku}`, download GLB/OBJ/FBX/thumbnail/report |
| (Panel) | `furniture-ingest serve` → http://127.0.0.1:8000/ | React form: type dimensions, **Generate model**, preview in 3D, download OBJ/FBX/GLB |

Supported categories: **table** (incl. desk, coffee table), **chair**, **shelf** (bookcase), **sofa** (couch).
Units: **m, cm, mm, in** (decimal commas like `"45,5"` accepted).

## Architecture

```mermaid
flowchart LR
    A[catalog.json / .csv] --> B[readers<br/>raw records]
    B --> C[normalizer<br/>units → meters<br/>field validation]
    C -->|valid| D[(SQLite<br/>products<br/>source_evidence)]
    C -->|invalid rows| V[(validation_results<br/>stage=ingest)]
    D --> E[BlenderRunner<br/>job.json]
    E --> F["headless Blender<br/>layouts → bmesh<br/>.blend · .glb · .png"]
    F --> G[(generated_assets)]
    G --> H["headless Blender<br/>measure facts"]
    H --> I[rules<br/>pure Python]
    I --> J[validation_report.json]
    I --> V2[(validation_results<br/>stage=asset)]
```

### Key design decisions

1. **Blender measures, Python judges.** Blender code only *builds* models or *measures facts*
   (bounding box, scale, non-manifold edges, flipped faces...). Every pass/fail decision lives in
   plain Python (`validation/rules.py`), so rules are unit-tested in milliseconds and can change
   without touching Blender code.
2. **Geometry decisions are pure Python too.** Each furniture "recipe" (`blender_side/layouts.py`)
   turns dimensions into a list of parts (boxes, lathe-turned legs, bent boards), with no `bpy`.
   Even the exact vertex positions of a round leg are computed there. A grid test generates every
   category at the min/mid/max of its plausible range (27 combinations each, every leg style) and
   asserts the result spans the declared bounding box *exactly*. This caught a real bug: a chair backrest that stuck
   2.5 mm out of the declared depth on narrow chairs.
3. **Host and Blender talk through JSON files.** The host writes `job.json`, Blender writes
   `result.json` atomically. One Blender process handles a whole batch (startup costs seconds),
   and each item runs in its own `try/except`, so one broken product never stops the others.
4. **Validate what ships.** Size, transforms, UVs, materials and polycount are measured on the
   exported **GLB**, because exporting is where those can break. Topology (holes, winding) is
   measured on the **.blend**: glTF splits vertices at every hard edge and UV seam, and welding
   them back by position fuses separate boards that touch (see [Validation](#validation)).
5. **Provenance is kept.** `source_evidence` stores the raw values, unit, file and row behind
   every product, and each asset stores the exact parameters and generator version that built it.

### Data model (SQLite)

| Table | One row per | Purpose |
|---|---|---|
| `products` | SKU | Normalized product (meters) + pipeline `status` |
| `source_evidence` | observation | Raw values exactly as declared, with file/row/URL (append-only history) |
| `generated_assets` | generation attempt | Params, generator version, file paths, triangle count, timings, attempts, error |
| `validation_results` | check | Ingest errors (`stage=ingest`) and asset checks (`stage=asset`) with suggestions |

### Project layout

```
src/furniture_ingest/
├── cli.py              # Typer CLI: ingest, generate, validate, report, serve
├── api.py              # FastAPI app
├── pipeline.py         # use-cases shared by CLI and API
├── ingest/             # readers + normalizer (units, plausibility, duplicates)
├── db.py               # SQLite schema and repository
├── validation/         # pure-Python rules + report models
├── reporting.py        # status/metrics report
├── blender/runner.py   # subprocess runner: WSL paths, timeout, retries
└── blender_side/       # runs INSIDE Blender (Python 3.11, bpy only)
    ├── layouts.py      #   parametric recipes (pure Python, unit-tested)
    ├── mesh_builder.py #   bmesh: boxes, lathe, bend, normals, UVs
    ├── materials.py    #   Principled BSDF presets, sRGB → linear
    ├── export.py       #   GLB + OBJ + FBX export, thumbnail studio
    ├── measure.py      #   facts for validation
    ├── actions.py      #   generate / measure / inject_defects
    └── entry.py        #   `blender -b -P entry.py -- job.json`
web/                    # React + TypeScript panel (Vite); built to web/dist, served by FastAPI
```

## How to run

**Requirements:** Python 3.12, [uv](https://docs.astral.sh/uv/), Blender **4.5 LTS**.
Developed on WSL2 Ubuntu calling a Windows `blender.exe`; a native Linux Blender works too
(the runner converts paths with `wslpath -w` only when the executable ends in `.exe`).

```bash
uv sync --all-extras
export FI_BLENDER_PATH="/path/to/blender"     # or blender.exe from WSL

uv run furniture-ingest ingest data/samples/catalog.json data/samples/catalog.csv
uv run furniture-ingest generate               # --no-thumbnails to skip rendering
uv run furniture-ingest validate
uv run furniture-ingest report --json var/report.json --html var/report.html
```

`var/report.html` opens straight from disk (no server): thumbnails are embedded, failing
products come first with their fixes, and a bar chart shows where the time per asset goes.

Outputs go to `var/` (gitignored):
```
var/furniture.db
var/assets/SOF-GRY-3S/
├── SOF-GRY-3S.blend          # source scene
├── SOF-GRY-3S.glb            # deliverable (43 KB)
├── thumbnail.png             # 512×512 product shot
└── validation_report.json
var/jobs/                     # every Blender job, result and log, for debugging
```

| Variable | Default | Meaning |
|---|---|---|
| `FI_BLENDER_PATH` | `/mnt/d/Applications Installed/Blender/blender.exe` | Blender executable |
| `FI_DB_PATH` | `var/furniture.db` | SQLite file |
| `FI_OUTPUT_DIR` | `var/assets` | Asset folder |
| `FI_BBOX_ABS_TOLERANCE_M` / `FI_BBOX_REL_TOLERANCE` | `0.002` / `0.005` | Size tolerance: max(2 mm, 0.5 %) |
| `FI_BLENDER_TIMEOUT_S` / `FI_BLENDER_RETRIES` | `300` / `2` | Per-batch timeout, retry count |

### Example: ingesting the sample catalogs

The samples contain intentional mistakes. The batch continues and every problem is explained:

```
catalog.json: 6 accepted, 4 rejected rows
  row 7 [CHR-BAD-UNIT] height: height 900.0 cm = 9.000 m is outside the plausible range for a chair (0.6-1.4 m)  -> value is plausible if the unit is 'mm' instead of 'cm'
  row 8 [LMP-001] category: unsupported category 'lamp'  -> use one of: table, chair, shelf, sofa
  row 9 [TBL-NOHEIGHT] height: height is required
  row 10 [TBL-OAK-160] sku: sku 'TBL-OAK-160' already seen at row 1  -> deduplicate the catalog or make SKUs unique
catalog.csv: 3 accepted, 2 rejected rows
  row 6 [SHF-TOO-MANY] unit: unknown unit 'furlongs'  -> use one of m, cm, mm, in
Total: 9 accepted, 6 rejected rows, 0 unreadable
```

The most common real-world catalog error is a wrong unit, so each category has a plausible
size range, and the error names the unit that would make the value plausible.

## Procedural modeling with bpy

Each script step corresponds to something a Blender artist does by hand:

| By hand in Blender | In code |
|---|---|
| Add a cube, type exact sizes in the N panel | `layouts.py` computes every board/leg from W×D×H; `bmesh.ops.create_cube(matrix=...)` places it |
| Draw half a leg's silhouette, Edit Mode → **Spin** 360°, fill the ends (`F`) | `bmesh.ops.spin(steps=16, use_merge=True)` on a profile from `layouts.py`, then `bmesh.ops.holes_fill`: turned table legs, tapered chair/sofa legs |
| **Bisect** a board into slices, then move each slice back | `bmesh.ops.bisect_plane` ×11, then each vertex moved along a parabola: the curved chair backrest |
| `Ctrl+A` → Apply Scale | Not needed: vertices are created at real size, so object scale stays (1, 1, 1) |
| Edit Mode → `Ctrl+B` bevel 2 mm | `bmesh.ops.bevel(offset=…, segments=2)`, which cuts inward so the bounding box is unchanged |
| `Shift+N` Recalculate Outside | `bmesh.ops.recalc_face_normals` |
| Shade Auto Smooth 30° | `mesh.shade_smooth()` + `mesh.set_sharp_from_angle(30°)` (Blender 4.1+ API) |
| `U` → Cube Projection | World-space box projection: 1 UV unit = 1 m, the same texel density on every part |
| `U` → Cylinder Projection | Round legs: U = angle × radius, V = height (still meters), with the wrap-around seam fixed |
| Principled BSDF color/roughness/metallic | Material presets; catalog hex colors converted **sRGB → linear** |
| File → Export glTF Binary | `export_scene.gltf(export_format="GLB", export_yup=True, export_extras=True)` |

Proportions are **ratios of the declared size, clamped to real-world limits**. For example, a
table leg is 7 % of the smaller side but between 3.5 and 8 cm, so the same function models a
40 cm side table and a 3.5 m dining table. Custom properties (`sku`, `generator_version`) are
exported as glTF `extras`, so any GLB can be traced back to its product.

Why `bmesh` instead of `bpy.ops` operators: operators depend on UI context (active object, mode,
selection), which is fragile and slow in batch runs. `bmesh` edits mesh data directly and
deterministically.

![Sofa thumbnail](docs/images/sofa-thumbnail.png)

### Variants and leg styles

Each category has one or more **variants** (recipes), chosen per product with optional catalog
fields:

| Field | Values | Default |
|---|---|---|
| `variant` | chair: `classic`, `armchair`; table/shelf/sofa: `standard` | the first one |
| `leg_style` | `square`, `tapered`, `turned` (table, chair, sofa; a shelf has no legs) | table `turned`, chair/sofa `tapered` |

```json
{"sku": "AC-62", "name": "Walnut Armchair", "category": "chair", "variant": "armchair",
 "leg_style": "turned", "width": 62, "depth": 58, "height": 88, "unit": "cm", "material": "walnut"}
```

![Armchair with turned legs](docs/images/armchair-turned.png)

**Adding a variant** is one function and one line: write a recipe in `layouts.py` (dimensions
in, list of parts out; it may reuse another recipe, as `armchair()` adds two armrests to
`chair()`), then register it in `LAYOUTS`. Ingestion, `GET /options` and the web panel all
read their choices from that table. The recipe must span the declared bounding box exactly;
the pure-Python tests check every variant × leg style over the whole plausible size range.
A **new category** additionally needs a `Category` value with aliases (`models.py`), plausible
size ranges (`normalize.py`) and a triangle budget (`config.py`).

## Validation

Eleven checks per asset. Failures marked *error* block the asset; *warnings* are reported only.

| Check | Measured on | Fails when | Suggested fix (from the report) |
|---|---|---|---|
| `bbox_matches_declared` | GLB | a dimension is off by more than max(2 mm, 0.5 %) | uniform → "check the source unit, or scale by X and apply"; one axis → "fix the layout" |
| `origin_at_floor_center` | GLB | bottom ≠ z 0 or footprint not centered | move to floor center, apply location |
| `transforms_applied` | GLB | scale ≠ 1 or rotation ≠ 0 | `Ctrl+A` → All Transforms |
| `mesh_is_manifold` | .blend | an edge doesn't have exactly 2 faces, or loose vertices exist | Select All by Trait → Non Manifold, fill / clean up |
| `normals_consistent_outward` | .blend | neighboring faces wound oppositely, or a part is inside-out (negative signed volume) | `Shift+N` Recalculate Outside |
| `uvs_present` | GLB | no UV map / collapsed UVs | Cube Projection / Smart UV Project |
| `polycount_within_budget` | GLB | triangles over the category budget (table 5k, chair 8k, shelf 6k, sofa 15k) | fewer bevel segments, Decimate |
| `materials_assigned` | GLB | empty material slots | assign materials |
| `single_mesh_object` | GLB | ≠ 1 mesh object | `Ctrl+J` join |
| `no_degenerate_faces` *(warning)* | .blend | zero-area faces | Degenerate Dissolve |
| `deliverables_present` | files | GLB or thumbnail missing/empty | regenerate |

**Proof that it catches real defects.** The `inject_defects` action takes a good table and
breaks it the way a careless edit would: deletes a face, flips a face, leaves a 1.1 object
scale, subdivides to 78k triangles. The validator reports all five problems:

```jsonc
// docs/examples/validation_report_fail.json (excerpt)
{
  "sku": "TBL-OAK-160",
  "status": "fail",
  "summary": { "checks": 11, "errors": 5, "warnings": 0 },
  "checks": [
    { "name": "bbox_matches_declared", "passed": false,
      "message": "bounding box differs from declared dimensions on: width (1.7600 m vs 1.6000 m), depth (0.9900 m vs 0.9000 m), height (0.8250 m vs 0.7500 m)",
      "suggestion": "the whole model is 1.100x the declared size: check the source unit, or scale by 0.9091 and apply scale (Ctrl+A > Scale)" },
    { "name": "mesh_is_manifold", "passed": false,
      "message": "36 non-manifold edge(s) and 0 loose vertex/vertices: the surface has holes, loose geometry or internal faces",
      "suggestion": "in Edit Mode use Select > Select All by Trait > Non Manifold to find them; fill holes (F), delete loose geometry (Mesh > Clean Up > Delete Loose), and Merge by Distance (M)" },
    { "name": "normals_consistent_outward", "passed": false,
      "message": "36 edge(s) between faces with opposite winding, 0 part(s) inside-out",
      "suggestion": "in Edit Mode select all and Mesh > Normals > Recalculate Outside (Shift+N); check with Overlays > Face Orientation (everything should be blue)" },
    { "name": "polycount_within_budget", "passed": false,
      "message": "78570 triangles (budget 5000 for a table)", "suggestion": "73570 triangles over budget: reduce bevel segments, remove hidden faces, or use Decimate; ..." }
  ]
}
```

Full examples: [`validation_report_pass.json`](docs/examples/validation_report_pass.json) ·
[`validation_report_fail.json`](docs/examples/validation_report_fail.json)

**Why topology is measured on the .blend.** The first version validated everything on the GLB,
and both shelves failed with "non-manifold edges" even though the source meshes were clean.
GPUs need a separate vertex wherever normals or UVs are split, so glTF stores every hard edge
twice. Blender's importer can't re-merge vertices with different normals, and a manual
merge-by-distance fused the top board's beveled edge with the side panel's identical edge,
producing an edge shared by 4 faces. Printing the exact coordinates of the bad edges confirmed
the cause. Topology now comes from the source mesh, delivery properties from the GLB.

## Operations: logging, retries, metrics, tests

- **Structured logs** (structlog), human-readable or `--log-format json` for aggregators:
  `{"event": "asset_validated", "sku": "SHF-OAK-3", "status": "pass", "failed": [], ...}`
- **Retries with backoff.** A crashed or timed-out Blender process retries the batch. A failed
  item retries only if the error is transient (`OSError`, `PermissionError`, ...); a `ValueError`
  would fail the same way again. `--python-exit-code` is passed to Blender, because without it a
  Python exception still exits with code 0.
- **Stage timings** are logged and stored per asset; `report` aggregates them:
  ```
  Stage timings (per asset, seconds):
    blender.build                avg   0.018   max   0.027   n=10
    blender.export_glb           avg   0.116   max   0.548   n=10
    blender.render_thumbnail     avg   0.658   max   2.005   n=10
    blender.save_blend           avg   0.010   max   0.015   n=10
  ```
- **Performance fixes the metrics exposed:**
  - Resetting the scene with `read_factory_settings` reloaded every add-on (~3 s per item);
    deleting data blocks takes ~15 ms.
  - On a Windows drive mounted in WSL each SQLite commit is ~0.4 s, so batch writes share one
    re-entrant transaction (generate went from 21 s to under 10 s).
  - The first EEVEE render compiles shaders (~2 s); later ones take ~0.35 s.
- **Tests.**
  - **295 unit tests** run in ~8 s without Blender: layouts, normalization, rules, retry logic
    (fake runner), DB, report and API.
  - **4 integration tests** (`uv run pytest -m blender`, auto-skipped without Blender) run the
    real pipeline. They parse the GLB with the standard library to independently check Y-up axes,
    real size, baked transforms and the SKU in `extras`, and they assert that injected defects
    are caught.

```bash
uv run pytest              # fast suite
uv run pytest -m blender   # real Blender, ~20 s
uv run ruff check . && uv run ruff format --check .
```

## HTTP API

```bash
uv run furniture-ingest serve        # interactive docs: http://127.0.0.1:8000/docs
```

```bash
curl -X POST localhost:8000/products -H 'content-type: application/json' -d '{
  "sku": "API-SHELF-4", "name": "Walnut Shelf", "category": "bookcase",
  "width": 90, "depth": 32, "height": 160, "unit": "cm", "material": "walnut", "shelf_count": 4}'
# 202 {"sku":"API-SHELF-4","status":"queued","status_url":"/products/API-SHELF-4"}

curl localhost:8000/products/API-SHELF-4
# {"status": "validated", "asset": {"triangle_count": 876, "failed_checks": [], "links": {...}}, ...}

curl -o shelf.glb localhost:8000/products/API-SHELF-4/glb
curl -o shelf_obj.zip localhost:8000/products/API-SHELF-4/obj   # .obj + .mtl (materials)
curl -o shelf.fbx localhost:8000/products/API-SHELF-4/fbx       # materials embedded
```

`GET /options` lists categories, units and each category's plausible size range (used by the
web panel). While a job runs, the status moves `queued → generating → validating →
validated | invalid` (or `generation_failed`).

Invalid records get a `422` listing every field error with its suggestion. Valid records are
processed in a background task. A lock serializes Blender runs (heavy, and SQLite has one
writer); a production deployment would use a job queue and workers instead.

### Export formats

| Format | For | Notes |
|---|---|---|
| GLB | web, AR, three.js, model-viewer | what validation measures; Y-up, meters |
| OBJ + MTL | almost any 3D tool | geometry in `.obj`, colors in `.mtl`; served as a zip |
| FBX | Unity, Unreal, Maya, 3ds Max | materials embedded; `FBX_SCALE_ALL` so 1 m stays 1 m in engines, axis conversion baked into the mesh (no stray 90° rotation). A Blender test re-imports it and checks size + clean transforms |

## Web panel

A small React app (Vite + TypeScript, in `web/`) on top of the HTTP API: pick a category,
type width/depth/height in m, cm, mm or in, choose a material and color, press
**Generate model**. The page polls the job, then shows the thumbnail, a rotatable 3D
preview of the GLB (`<model-viewer>`), the validation result, and **Download OBJ** (a zip
with `.obj` + `.mtl`) / **Download FBX** / **Download GLB**. Invalid input is shown next to its field, with
the API's suggestion (e.g. *"value is plausible if the unit is 'cm' instead of 'm'"*).

```bash
cd web && npm install && npm run build && cd ..   # once, and after changing web/
uv run furniture-ingest serve                     # panel at http://127.0.0.1:8000/
```

For frontend work, run `npm run dev` in `web/` (http://localhost:5173, hot reload) next to
`furniture-ingest serve`; Vite forwards API calls to port 8000, so no CORS setup is needed.
React instead of Next.js: the backend already exists, so Next's server side would only add a
second server to run. The built panel is static files served by FastAPI.

## Limitations and next steps

- **Limited shape vocabulary.** Boxes, lathe-turned legs and bent boards. Cabriole legs,
  tufted cushions or carved details would need curves, `bmesh.ops.screw`, or Geometry Nodes
  driven by the same parameters.
- **Solid PBR materials only.** Wood grain would need image textures baked for glTF (procedural
  shader nodes don't survive glTF export).
- **Few variants.** Only chairs have two recipes so far; pedestal tables or L-shaped sofas
  would be more entries in `LAYOUTS`, and could be chosen from product images.
- **Single node.** SQLite + an in-process lock. Next: Postgres, a queue (SQS/RQ/Celery), and
  Blender workers in containers (the runner already supports a Linux Blender and a Workbench
  fallback for GPU-less rendering).
- **Validation compares against declared data only.** Comparing against product photos (e.g.
  silhouette matching on the thumbnail) would catch catalogs whose dimensions are wrong but
  plausible.

## How I used AI

I built this project with **Claude Code** (Anthropic's coding agent) as a pair programmer.
My background: comfortable modeling in Blender's UI, new to scripting it with `bpy`. The goal
was a portfolio project for a Backend Engineer / Procedural 3D Developer role, and to learn
procedural modeling along the way.

**How we worked**
1. **I wrote the spec and the working rules up front:** the pipeline steps, the CLI commands,
   the tests I expected, and the process (small phases, run and test before moving on, one
   commit per phase, explain the `bpy` and geometry decisions as we go).
2. **The agent started by asking about my environment** (Blender version, OS), found my Blender
   install, and wrote a `CLAUDE.md` with the project conventions, which it kept updating as
   decisions were made.
3. **Each phase:** the agent implemented it, ran it against my real Blender, looked at the
   rendered output, fixed what it found, and, before each commit, explained what it did, why,
   and what it's needed for. I adjusted that process along the way: the first walkthrough was
   too dense, so I asked for plain-language explanations that map each piece of code to the
   Blender UI actions I already know (`Ctrl+B`, `Shift+N`, Cube Projection...). That table is
   now part of this README.

**What the loop of "run it, measure it, look at it" caught.** None of these came from the
first draft of the code; each was found by running something and reading the result:
- A chair backrest 2.5 mm deeper than declared, caught by the layout grid test.
- `read_factory_settings` costing 3 s per item, caught by per-stage timings.
- SQLite commits costing 0.4 s each on a WSL-mounted drive, caught by log timestamps.
- Shelves failing validation only as GLB, diagnosed by printing the exact faulty edge
  instead of guessing.
- A 1 % size tolerance that a test showed would accept 2 cm errors on a sofa (now 0.5 %).
- Washed-out white furniture in thumbnails, caught by looking at the renders.

**What I took away**
- Treating Blender as a *measurement instrument* and keeping decisions in testable Python
  made AI-generated code much easier to trust: claims are checked by tests, not by reading.
- Asking for explanations tied to tools I already know turned generated code into something
  I can explain and extend myself.
- The agent was most useful when every step produced evidence (a test result, a timing, a
  rendered image) that both of us could check.
