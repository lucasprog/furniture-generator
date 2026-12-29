# furniture-ingest

**Catalog data in, validated 3D models out.** A Python + headless Blender pipeline that reads
furniture catalogs (JSON/CSV), checks and normalizes the product data, builds each product as a
3D model from its dimensions (procedural modeling with `bpy`/`bmesh`), measures every model
against the catalog, and delivers it as **GLB, OBJ and FBX**, with a rendered thumbnail and a
validation report. Use it from the command line (whole catalogs), an HTTP API, or a React web
panel where you type dimensions and press **Generate model**.

![Generated assets](docs/images/generated-assets.png)

*Nine products from the sample catalogs: tables, chairs, shelves and sofas, each generated from
its catalog dimensions and validated to match them.*

---

## Contents
- [What the project does](#what-the-project-does)
- [How to run](#how-to-run)
- [The pipeline, step by step](#the-pipeline-step-by-step)
- [Architecture](#architecture)
- [Procedural modeling with bpy](#procedural-modeling-with-bpy)
- [Validation](#validation)
- [Operations: logging, retries, metrics, tests](#operations-logging-retries-metrics-tests)
- [HTTP API](#http-api)
- [Web panel](#web-panel)
- [Limitations and next steps](#limitations-and-next-steps)
- [How I used AI](#how-i-used-ai)

## What the project does

Furniture shops publish catalogs full of dimensions, but turning each product into a 3D model
for a website viewer, AR or a game engine is manual work, and catalogs contain mistakes (a
chair "900 cm" tall, a missing height, a duplicated SKU). This project automates the path:

1. **Check the data.** Every catalog row is converted to meters and checked. Bad rows are
   rejected with a reason and a suggested fix; they never stop the rest of the batch.
2. **Model it.** Blender builds each valid product from a parametric recipe: the same
   `table()` recipe makes a 40 cm side table or a 3.5 m dining table, with the right legs,
   top and aprons for that size.
3. **Prove it.** The finished model is measured (size, origin, transforms, holes, flipped
   faces, UVs, materials, triangle count) and judged by 11 rules. The result is a pass/fail
   report with a fix for each problem.
4. **Deliver it.** GLB (web/AR), OBJ + MTL (any 3D tool), FBX (Unity, Unreal), a `.blend`
   source file and a 512×512 thumbnail, downloadable from the API or the web panel.

| | |
|---|---|
| **Categories** | table (desk, coffee table), chair, shelf (bookcase), sofa (couch) |
| **Variants** | chair: `classic`, `armchair` · legs: `square`, `tapered`, `turned` |
| **Units** | m, cm, mm, in (decimal commas like `"45,5"` accepted) |
| **Outputs** | `.blend`, `.glb`, `.obj` + `.mtl`, `.fbx`, `thumbnail.png`, `validation_report.json` |
| **Interfaces** | CLI (`ingest`, `generate`, `validate`, `report`, `serve`), HTTP API, React panel |

## How to run

### Requirements

- Python **3.12** and [uv](https://docs.astral.sh/uv/)
- Blender **4.5 LTS** (any OS). Developed on WSL2 Ubuntu calling a Windows `blender.exe`; a
  native Linux Blender works too (the runner converts paths with `wslpath -w` only when the
  executable ends in `.exe`).
- Node.js **20.19+ or 22.12+**, only to build the web panel

```bash
uv sync --all-extras
export FI_BLENDER_PATH="/path/to/blender"     # or a blender.exe from WSL
```

### Option 1: the web panel (one product at a time)

```bash
cd web && npm install && npm run build && cd ..   # once, and after changing web/
uv run furniture-ingest serve
```

Open **http://127.0.0.1:8000/**, pick a category (and variant / leg style), type the
dimensions, press **Generate model**. A few seconds later you get a 3D preview, the
validation result and **Download OBJ / FBX / GLB** buttons.

### Option 2: the command line (whole catalogs)

```bash
uv run furniture-ingest ingest data/samples/catalog.json data/samples/catalog.csv
uv run furniture-ingest generate               # --no-thumbnails to skip rendering
uv run furniture-ingest validate
uv run furniture-ingest report --json var/report.json --html var/report.html
```

`var/report.html` opens straight from disk (no server): thumbnails are embedded, failing
products come first with their fixes, and a chart shows where the time per asset goes.

### Option 3: the HTTP API

```bash
uv run furniture-ingest serve        # interactive docs: http://127.0.0.1:8000/docs
```

See [HTTP API](#http-api) for `curl` examples.

### Where the files go

Everything generated goes to `var/` (gitignored):
```
var/furniture.db                  # SQLite: products, evidence, assets, check results
var/assets/TBL-OAK-160/
├── TBL-OAK-160.blend             # Blender source scene (126 KB)
├── TBL-OAK-160.glb               # web / AR deliverable (72 KB)
├── TBL-OAK-160.obj + .mtl        # universal mesh + its materials (129 KB)
├── TBL-OAK-160.fbx               # game engines (68 KB)
├── thumbnail.png                 # 512×512 product shot
└── validation_report.json        # 11 checks, each with a reason and a fix
var/jobs/                         # every Blender job, result and log, for debugging
```

### Configuration

| Variable | Default | Meaning |
|---|---|---|
| `FI_BLENDER_PATH` | `/mnt/d/Applications Installed/Blender/blender.exe` | Blender executable |
| `FI_DB_PATH` | `var/furniture.db` | SQLite file |
| `FI_OUTPUT_DIR` | `var/assets` | Asset folder |
| `FI_WEB_DIR` | `web/dist` | Built web panel, served at `/` when present |
| `FI_BBOX_ABS_TOLERANCE_M` / `FI_BBOX_REL_TOLERANCE` | `0.002` / `0.005` | Size tolerance: max(2 mm, 0.5 %) |
| `FI_BLENDER_TIMEOUT_S` / `FI_BLENDER_RETRIES` | `300` / `2` | Per-batch timeout, retry count |

### Tests

```bash
uv run pytest              # 792 tests, ~8 s, no Blender needed
uv run pytest -m blender   # 24 tests with the real Blender, ~1 min
uv run ruff check . && uv run ruff format --check .
cd web && npm run lint
```

## The pipeline, step by step

This section follows one real catalog row, the **Nordic Oak Dining Table**, from the JSON
file to the finished model. Every number below comes from an actual run.

```mermaid
flowchart TD
    A["1 · Read<br/>catalog.json / .csv"] --> B["2 · Normalize + check<br/>units → meters, plausibility"]
    B -->|rejected| X["ingest errors<br/>reason + suggested fix"]
    B -->|valid| C[("3 · Store<br/>SQLite: products + evidence")]
    C --> D["4 · Job spec<br/>job.json for Blender"]
    D --> E["5 · Build in Blender<br/>recipe → parts → bmesh → materials"]
    E --> F["6 · Save + export<br/>.blend · .glb · .obj/.mtl · .fbx · thumbnail"]
    F --> G["7 · Measure<br/>Blender reports facts"]
    G --> H["8 · Judge<br/>11 rules in pure Python"]
    H --> I["9 · Record + report<br/>status, report.json, HTML"]
    I --> J["10 · Deliver<br/>CLI files · API · web panel"]
```

### 1. Read the catalog
`ingest/readers.py` reads JSON (a list, or `{"products": [...]}`) and CSV into raw records,
exactly as written. Our row:
```json
{"sku": "TBL-OAK-160", "name": "Nordic Oak Dining Table", "category": "Dining Table",
 "width": 160, "depth": 90, "height": 75, "unit": "cm", "material": "oak",
 "color": "#B08850", "source_url": "https://example.com/catalog/tbl-oak-160"}
```
A file that can't be parsed is reported as unreadable; the other files continue.

### 2. Normalize and check each field
`ingest/normalize.py` turns the raw record into a validated `Product` (a pydantic model), or
into a list of field errors:
- `"Dining Table"` → category **table** (aliases: desk, coffee table, couch...).
- `160 × 90 × 75 cm` → **1.6 × 0.9 × 0.75 m**. All internal sizes are meters.
- Each size is compared with a **plausible range** for its category (a table is 0.3–1.2 m tall).
  A wrong unit is the most common catalog mistake, so the error names the unit that would fit:
  *"height 900.0 cm = 9.000 m is outside the plausible range for a chair (0.6-1.4 m) → value is
  plausible if the unit is 'mm' instead of 'cm'"*.
- Color must be `#RRGGBB`, `shelf_count` 1–12, `variant` one of the category's recipes
  (default: the first, here `standard`), `leg_style` only for furniture with legs, SKUs unique.

Every problem in a row is listed, not just the first. The sample catalogs contain 15 rows:
**9 accepted, 6 rejected**, and the batch never stops.

### 3. Store with its evidence
`db.py` upserts the product into SQLite with status `ingested`. The raw values, unit, file, row
and URL go to `source_evidence` (append-only), so every number in a model can be traced back to
the catalog line it came from. Rejected rows are stored too, as `validation_results` with
`stage = ingest`. A batch is written in **one transaction** (each commit is ~0.4 s on a Windows
drive mounted in WSL).

### 4. Write a job spec for Blender
`pipeline.generate_assets` creates a `generated_assets` row and writes one `job.json` for the
whole batch. Each item holds everything that decides the geometry, plus where to write files:
```json
{"sku": "TBL-OAK-160", "category": "table", "dimensions": [1.6, 0.9, 0.75],
 "params": {"variant": "standard"}, "material": "oak", "color": "#B08850",
 "generator_version": "1.2.0",
 "blend_path": "D:\\...\\TBL-OAK-160.blend", "glb_path": "D:\\...\\TBL-OAK-160.glb",
 "obj_path": "...", "fbx_path": "...", "thumbnail_path": "...\\thumbnail.png"}
```
The same parameters are saved with the asset, so any model can be rebuilt exactly.
`blender/runner.py` starts **one** headless Blender for the whole batch
(`blender -b --factory-startup --python-exit-code 1 -P entry.py -- job.json`), with a timeout
and retries. Paths are converted to Windows form here and nowhere else.

### 5. Build the model inside Blender
`blender_side/actions.generate` runs once per item, each in its own `try/except`:
1. **Clear the scene** by deleting data blocks (milliseconds; reloading factory settings took 3 s).
2. **Recipe → parts** (`layouts.py`, pure Python): `table(1.6, 0.9, 0.75)` returns **13 parts**:
   a 3.75 cm top, four turned legs each with a square block at the top, and four aprons.
   Proportions are ratios of the size, clamped to real-world limits (a leg is 7 % of the
   smaller side, but 3.5–8 cm).
3. **Parts → mesh** (`mesh_builder.py`, `bmesh`): boxes are placed cubes with a 2–3 mm bevel;
   turned legs are a profile **spun** 360° (like the Spin tool); a curved backrest is a board
   **bisected** into slices and bent. Then normals are recalculated outward, edges marked sharp
   above 30°, and UVs projected at 1 UV unit = 1 m.
4. **Materials** (`materials.py`): an `oak` Principled BSDF preset with the catalog color,
   converted from sRGB to linear (Blender's color math is linear; catalog colors are sRGB).
   Upholstered pieces (fabric, leather) get dark wood legs as a second, "accent" material.
5. Everything is **one mesh object** with its origin at the floor center and clean transforms
   (scale 1, rotation 0), tagged with custom properties `sku` and `generator_version`.

Result for our table: **2,364 triangles** (budget for a table: 5,000), built in ~0.05 s.

### 6. Save and export
Still in the same Blender process (`export.py`):

| File | How | Why |
|---|---|---|
| `.blend` | Save As | source scene; topology is validated on it |
| `.glb` | glTF Binary, Y-up, `extras` | web/AR; the SKU travels inside the file |
| `.obj` + `.mtl` | Wavefront OBJ, Y-up, quads kept | opens in almost any 3D tool |
| `.fbx` | FBX, `FBX_SCALE_ALL`, axes baked | Unity/Unreal see 1.6 m, no stray 90° rotation |
| `thumbnail.png` | 3/4 camera, sun + sky light, floor shadow, EEVEE | product shot (CPU-only Workbench fallback without a GPU) |

Blender writes `result.json` (atomically) with the triangle count, part count and a timing
for each step. The host records it: asset `generated`, product `generated`.

### 7. Measure the model
`pipeline.validate_assets` starts Blender again with the `measure` action. It imports the
**GLB** (what ships) and reports facts only, no opinions: bounding box, location, rotation,
scale, mesh object count, UVs, empty material slots, triangle count. Topology facts (edges not
shared by exactly two faces, opposite winding, inside-out parts) come from the **.blend**,
because glTF splits vertices at every hard edge and UV seam (see [Validation](#validation)).

### 8. Judge the facts
`validation/rules.py` is plain Python: 11 rules compare the facts with the product. Our table
measured **1.600 × 0.900 × 0.750 m** against 1.6 × 0.9 × 0.75 declared (tolerance: max(2 mm,
0.5 %)), and passed all 11 checks. A failing check always says why and how to fix it, in
Blender terms: *"scale by 0.9091 and apply scale (Ctrl+A > Scale)"*.

### 9. Record and report
The report is written to `validation_report.json` and each check to `validation_results`
(`stage = asset`). The product becomes **`validated`** (or `invalid`). Status over a
product's life:
```
ingested/queued → generating → generated → validating → validated | invalid
                            ↘ generation_failed
```
`furniture-ingest report` summarizes everything: status per product, rejected rows with fixes,
and timings per step (average per asset in this run: build 0.05 s, GLB 0.06 s, OBJ 0.005 s,
FBX 0.015 s, thumbnail 0.57 s, measure 0.09 s).

### 10. Deliver
- **CLI:** the files in `var/assets/<SKU>/` and the JSON/HTML report.
- **API:** `GET /products/{sku}` for status and links; downloads at `/glb`, `/obj` (a zip with
  `.obj` + `.mtl`), `/fbx`, `/thumbnail`, `/report`.
- **Web panel:** the same steps 2–9 run in the background after **Generate model**; the page
  shows each step as it happens, then the 3D preview and the download buttons.

## Architecture

```mermaid
flowchart LR
    A[catalog.json / .csv] --> B[readers<br/>raw records]
    B --> C[normalizer<br/>units → meters<br/>field validation]
    C -->|valid| D[(SQLite<br/>products<br/>source_evidence)]
    C -->|invalid rows| V[(validation_results<br/>stage=ingest)]
    D --> E[BlenderRunner<br/>job.json]
    E --> F["headless Blender<br/>layouts → bmesh<br/>.blend · .glb · .obj · .fbx · .png"]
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
   asserts the result spans the declared bounding box *exactly*. This caught a real bug: a chair
   backrest that stuck 2.5 mm out of the declared depth on narrow chairs.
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
├── api.py              # FastAPI app (+ serves the web panel)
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
| File → Export Wavefront (.obj) | `wm.obj_export(forward_axis="NEGATIVE_Z", up_axis="Y", export_materials=True)` |
| File → Export FBX | `export_scene.fbx(apply_scale_options="FBX_SCALE_ALL", bake_space_transform=True)` |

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
| `deliverables_present` | files | GLB, OBJ, FBX or thumbnail missing/empty, a model file never recorded, or files not checked at all (a thumbnail skipped with `--no-thumbnails` is fine) | regenerate |

**Proof that it catches real defects.** `tests/test_broken_chair_blender.py` breaks a real chair
one defect at a time, measures each copy like a shipped asset (GLB + .blend), and asserts exactly
which checks fail. All 11 checks are covered, and the unbroken chair passes every one.

Defects can also be combined: here the `inject_defects` action takes a good table and
breaks it the way a careless edit would: deletes a face, flips a face, leaves a 1.1 object
scale, subdivides to 78k triangles. The validator reports all five problems, plus a
sixth: the broken copy is only a .blend, with no output files to ship:

```jsonc
// docs/examples/validation_report_fail.json (excerpt)
{
  "sku": "TBL-OAK-160",
  "status": "fail",
  "summary": { "checks": 11, "errors": 6, "warnings": 0 },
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
  - **792 unit tests** run in ~8 s without Blender: layouts (every category, variant and leg
    style over its whole size range), normalization, rules, retry logic (fake runner), DB and
    migrations, report and API.
  - **24 integration tests** (`uv run pytest -m blender`, auto-skipped without Blender) run the
    real pipeline on a table, a sofa and an armchair. They parse the GLB and the OBJ with the
    standard library to independently check Y-up axes, real size and the SKU in `extras`,
    re-import the FBX to check its size and transforms, and break a chair in 15 ways to assert
    that each defect fails exactly the expected checks.

```bash
uv run pytest              # fast suite
uv run pytest -m blender   # real Blender, ~1 min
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
