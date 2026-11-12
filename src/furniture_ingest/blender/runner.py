"""Run batches of jobs in a headless Blender subprocess, with timeout and retries.

This is the ONLY module that knows Blender may be a Windows executable called from WSL
(paths must then be converted with ``wslpath -w``).
"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from furniture_ingest.config import Settings
from furniture_ingest.logging import get_logger

log = get_logger(__name__)

ENTRY_SCRIPT = Path(__file__).resolve().parent.parent / "blender_side" / "entry.py"
SCRIPT_ERROR_EXIT_CODE = 3

# Item errors worth retrying: I/O hiccups (Windows file locks, antivirus scanning a freshly
# written file...). A ValueError from bad parameters will fail the same way every time.
RETRYABLE_ITEM_ERRORS = {"OSError", "PermissionError", "TimeoutError", "RuntimeError"}


class BlenderError(Exception):
    """The Blender process itself failed (not found, crashed, timed out, no result)."""


@dataclass
class ItemResult:
    sku: str
    ok: bool
    attempts: int
    data: dict[str, Any]

    @property
    def error(self) -> str | None:
        if self.ok:
            return None
        return f"{self.data.get('error_type', 'Error')}: {self.data.get('error', 'unknown error')}"


class BlenderRunner:
    def __init__(self, settings: Settings, work_dir: Path | None = None) -> None:
        self.settings = settings
        self.executable = settings.blender_path
        self.work_dir = (work_dir or settings.output_dir.parent / "jobs").resolve()
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self._windows = self.executable.lower().endswith(".exe")

    # ------------------------------------------------------------------ paths
    def to_blender_path(self, path: Path) -> str:
        """Host path -> path as seen by the Blender process."""
        absolute = Path(path).resolve()
        if not self._windows:
            return str(absolute)
        # Exists-agnostic conversion: wslpath only needs the parent directory to exist.
        absolute.parent.mkdir(parents=True, exist_ok=True)
        out = subprocess.run(
            ["wslpath", "-w", str(absolute)], capture_output=True, text=True, check=True
        )
        return out.stdout.strip()

    def check_available(self) -> None:
        """Fail fast with a clear message if the Blender executable is missing."""
        if not (Path(self.executable).exists() or shutil.which(self.executable)):
            raise BlenderError(f"Blender not found at '{self.executable}' (set FI_BLENDER_PATH)")

    # ------------------------------------------------------------------ running
    def _run_once(self, action: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        job_id = f"{time.strftime('%Y%m%d-%H%M%S')}-{action}-{uuid.uuid4().hex[:6]}"
        job_path = self.work_dir / f"{job_id}.job.json"
        result_path = self.work_dir / f"{job_id}.result.json"
        log_path = self.work_dir / f"{job_id}.blender.log"
        job = {"action": action, "result_path": self.to_blender_path(result_path), "items": items}
        job_path.write_text(json.dumps(job, indent=2), encoding="utf-8")

        cmd = [
            self.executable,
            "-b",  # background: no UI
            "--factory-startup",  # ignore user prefs/addons -> reproducible
            "-noaudio",
            "--python-exit-code",  # WITHOUT this, a Python exception still exits 0!
            str(SCRIPT_ERROR_EXIT_CODE),
            "-P",
            self.to_blender_path(ENTRY_SCRIPT),
            "--",
            self.to_blender_path(job_path),
        ]
        log.debug("blender_start", job=job_id, items=len(items))
        try:
            proc = subprocess.run(
                cmd, capture_output=True, text=True, timeout=self.settings.blender_timeout_s
            )
        except subprocess.TimeoutExpired as exc:
            raise BlenderError(f"timed out after {self.settings.blender_timeout_s}s") from exc
        except OSError as exc:
            raise BlenderError(f"cannot start Blender '{self.executable}': {exc}") from exc
        log_path.write_text(proc.stdout + "\n--- stderr ---\n" + proc.stderr, encoding="utf-8")

        if proc.returncode != 0:
            tail = (proc.stderr or proc.stdout).strip().splitlines()[-5:]
            raise BlenderError(
                f"exit code {proc.returncode} (log: {log_path}): " + " | ".join(tail)
            )
        if not result_path.exists():
            raise BlenderError(f"Blender exited 0 but wrote no result (log: {log_path})")
        result = json.loads(result_path.read_text(encoding="utf-8"))
        log.debug("blender_done", job=job_id, blender_version=result.get("blender_version"))
        return result["items"]

    def run(self, action: str, items: list[dict[str, Any]]) -> dict[str, ItemResult]:
        """Run ``action`` for all items, retrying process failures and retryable item errors.

        Never raises for per-item problems: every sku gets an ItemResult (ok or not).
        """
        max_attempts = self.settings.blender_retries + 1
        pending = {item["sku"]: item for item in items}
        results: dict[str, ItemResult] = {}
        attempts = dict.fromkeys(pending, 0)

        for attempt in range(1, max_attempts + 1):
            if not pending:
                break
            if attempt > 1:
                delay = 2 ** (attempt - 2)  # 1s, 2s, 4s...
                log.info("blender_retry", attempt=attempt, items=len(pending), delay_s=delay)
                time.sleep(delay)
            for sku in pending:
                attempts[sku] += 1
            try:
                raw_results = self._run_once(action, list(pending.values()))
            except BlenderError as exc:
                log.warning("blender_process_failed", attempt=attempt, error=str(exc))
                for sku in pending:
                    results[sku] = ItemResult(
                        sku, False, attempts[sku], {"error_type": "BlenderError", "error": str(exc)}
                    )
                continue

            for raw in raw_results:
                sku = raw["sku"]
                results[sku] = ItemResult(sku, raw["ok"], attempts[sku], raw)
                if raw["ok"] or raw.get("error_type") not in RETRYABLE_ITEM_ERRORS:
                    pending.pop(sku, None)
                if not raw["ok"]:
                    log.warning(
                        "blender_item_failed",
                        sku=sku,
                        attempt=attempt,
                        error_type=raw.get("error_type"),
                        error=raw.get("error"),
                        will_retry=sku in pending and attempt < max_attempts,
                    )
        return results
