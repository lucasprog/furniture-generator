# CLAUDE.md — furniture-ingest

Pipeline that turns furniture catalog data into validated, procedurally generated 3D assets
(Python host process + headless Blender).

## Environment
- Dev OS: **WSL2 Ubuntu**. Python **3.12**, managed with **uv** (`uv sync`, `uv run ...`).
- Blender: **4.5.7 LTS** (bundled Python 3.11). Installed on Windows and invoked from WSL:
  `FI_BLENDER_PATH="/mnt/d/Applications Installed/Blender/blender.exe"` (this is also the default).
  - Paths handed to a Windows `blender.exe` must be Windows paths — convert ONLY in
    `furniture_ingest/blender/runner.py` (via `wslpath -w`). Nowhere else.
  - A native Linux Blender also works: the runner detects `.exe` and skips conversion.

## Commands
- Install: `uv sync --all-extras`
- Tests (pure, no Blender): `uv run pytest`
- Blender integration test: `uv run pytest -m blender`
- Lint/format: `uv run ruff check . && uv run ruff format .`
- CLI: `uv run furniture-ingest --help` (`ingest`, `generate`, `validate`, `report`)
- API: `uv sync --extra api && uv run furniture-ingest serve` (OpenAPI docs at `/docs`)

## Architecture rules
- `src/furniture_ingest/` is the host package (Python 3.12, may use third-party deps).
- `src/furniture_ingest/blender_side/` runs **inside Blender**: it may import only `bpy`, `bmesh`,
  `mathutils` and the stdlib, and must be Python 3.11 compatible. It never touches SQLite.
  Blender imports `furniture_ingest/__init__.py` too, so keep that file free of third-party imports.
- Never call `bpy.ops.wm.read_factory_settings` per item (reloads add-ons, ~3 s); delete
  data blocks instead (`actions.reset_scene`).
- On `/mnt/*` every SQLite commit costs ~0.4 s: group batch writes in one `db.transaction()`.
- Host ↔ Blender contract is JSON files: host writes a job spec, Blender writes a result
  (measured facts). **Blender measures, the host judges**: validation rules live in pure
  Python (`furniture_ingest/validation/`) so they are unit-testable without Blender.
- Validation measures the **GLB** (what ships) for size/transforms/UVs/materials/polycount,
  but **topology** (manifold, winding, inside-out shells) on the **.blend**: glTF splits
  vertices at hard edges/UV seams, and welding by position fuses touching parts.
- Internal unit is **meters**. Dimensions convention: width = X, depth = Y, height = Z (Blender Z-up).
  Object origin at floor center (bbox min Z = 0).
- One bad catalog row must never abort a batch: collect errors, log them, persist them, continue.

## Conventions
- Code, comments, commits, README, and chat with the user: **English**.
- The user is learning bpy / procedural geometry: explain bpy and geometry decisions as we go.
- Type hints everywhere; pydantic v2 models for data crossing boundaries.
- Logging: `structlog` via `furniture_ingest.logging.get_logger`; snake_case event names with
  key/value context (`log.info("product_ingested", sku=...)`), never f-strings in log calls.
- Config via env vars prefixed `FI_` (see `furniture_ingest/config.py`).
- Tests: pytest; mark Blender-dependent tests with `@pytest.mark.blender`.
- Work in small phases; run + test before moving on; **one commit per phase**, imperative
  subject (`Add ...`). Git author for this repo is `lucasprog` (local config). No remote.
- Generated artifacts go to `var/` (gitignored). Curated screenshots go to `docs/`.
