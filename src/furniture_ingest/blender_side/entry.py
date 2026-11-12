"""Blender entry point: ``blender -b --python-exit-code 3 -P entry.py -- <job.json>``.

Job file:    {"action": "...", "result_path": "...", "items": [{"sku": ..., ...}, ...]}
Result file: {"action": "...", "blender_version": "...",
              "items": [{"sku": ..., "ok": true, ...} | {"sku": ..., "ok": false, "error": ...}]}

One Blender process handles a whole batch (startup costs seconds). Every item runs in its
own try/except, so one broken product never takes the rest of the batch down. Process-level
failures (crash, timeout) are handled by the host runner.
"""

import json
import sys
import time
import traceback
from pathlib import Path

# Make `furniture_ingest` importable from Blender's own Python.
# This file lives at <src>/furniture_ingest/blender_side/entry.py, so <src> is parents[2].
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import bpy  # noqa: E402

from furniture_ingest.blender_side.actions import ACTIONS  # noqa: E402


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    if len(argv) != 1:
        raise SystemExit("usage: blender -b -P entry.py -- <job.json>")
    job = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    action = ACTIONS[job["action"]]

    results = []
    for item in job["items"]:
        start = time.perf_counter()
        try:
            out = action(item)
            results.append({"sku": item["sku"], "ok": True, **out})
        except Exception as exc:  # noqa: BLE001 - isolate every item
            results.append(
                {
                    "sku": item["sku"],
                    "ok": False,
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                    "traceback": traceback.format_exc(),
                }
            )
        results[-1]["duration_s"] = round(time.perf_counter() - start, 4)
        print(f"[furniture-ingest] {item['sku']}: {'ok' if results[-1]['ok'] else 'FAILED'}")

    result_path = Path(job["result_path"])
    tmp = result_path.with_suffix(".tmp")
    payload = {"action": job["action"], "blender_version": bpy.app.version_string, "items": results}
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp.replace(result_path)  # atomic: the host never reads a half-written file


main()
