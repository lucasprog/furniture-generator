"""Per-stage timing metrics.

Each ``stage()`` block logs a ``stage_completed`` / ``stage_failed`` event with its duration,
and accumulates totals so a command can print a summary (and persist it with the asset).
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

from furniture_ingest.logging import get_logger

log = get_logger(__name__)


@dataclass
class Metrics:
    durations_s: dict[str, float] = field(default_factory=dict)
    counts: dict[str, int] = field(default_factory=dict)

    @contextmanager
    def stage(self, name: str, **context: object) -> Iterator[None]:
        start = time.perf_counter()
        try:
            yield
        except Exception:
            elapsed = time.perf_counter() - start
            log.warning("stage_failed", stage=name, duration_ms=round(elapsed * 1000, 1), **context)
            self._add(name, elapsed)
            raise
        elapsed = time.perf_counter() - start
        log.info("stage_completed", stage=name, duration_ms=round(elapsed * 1000, 1), **context)
        self._add(name, elapsed)

    def _add(self, name: str, elapsed: float) -> None:
        self.durations_s[name] = self.durations_s.get(name, 0.0) + elapsed
        self.counts[name] = self.counts.get(name, 0) + 1

    def summary(self) -> dict[str, dict[str, float]]:
        return {
            name: {
                "count": self.counts[name],
                "total_s": round(total, 3),
                "avg_s": round(total / self.counts[name], 3),
            }
            for name, total in self.durations_s.items()
        }
