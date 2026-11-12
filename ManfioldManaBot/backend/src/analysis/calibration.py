"""Simple online calibration for probability estimates.

Stores a lightweight bin calibrator to disk so p_hat becomes better aligned
with realized outcomes over time.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Tuple


def _clamp(p: float) -> float:
    return max(1e-6, min(1 - 1e-6, float(p)))


@dataclass
class BinStats:
    n: int = 0
    sum_y: float = 0.0


class OnlineBinnerCalibrator:
    def __init__(self, bins: int = 20, path: str = "state/calibration_bins.json"):
        self.bins = max(5, int(bins))
        self.path = Path(path)
        self._stats: Dict[str, BinStats] = {str(i): BinStats() for i in range(self.bins)}
        self._loaded = False

    def load(self):
        if self._loaded:
            return
        self._loaded = True
        try:
            if self.path.exists():
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and raw.get("bins") == self.bins:
                    stats = raw.get("stats", {})
                    for i in range(self.bins):
                        row = stats.get(str(i), {})
                        self._stats[str(i)] = BinStats(
                            n=int(row.get("n", 0) or 0),
                            sum_y=float(row.get("sum_y", 0.0) or 0.0),
                        )
        except Exception:
            # If corrupt, start fresh
            self._stats = {str(i): BinStats() for i in range(self.bins)}

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        body = {
            "bins": self.bins,
            "stats": {k: {"n": v.n, "sum_y": v.sum_y} for k, v in self._stats.items()},
        }
        self.path.write_text(json.dumps(body), encoding="utf-8")

    def _bin_index(self, p: float) -> int:
        p = _clamp(p)
        idx = int(p * self.bins)
        return min(self.bins - 1, max(0, idx))

    def predict(self, p_hat: float) -> float:
        """Return calibrated probability; identity until enough data exists."""
        self.load()
        p = _clamp(p_hat)
        idx = self._bin_index(p)
        s = self._stats[str(idx)]
        if s.n < 30:
            return p
        return _clamp(s.sum_y / max(1, s.n))

    def update(self, p_hat: float, y: int):
        """Update calibrator with realized outcome y in {0,1}."""
        self.load()
        p = _clamp(p_hat)
        idx = self._bin_index(p)
        s = self._stats[str(idx)]
        s.n += 1
        s.sum_y += 1.0 if int(y) == 1 else 0.0
        self._stats[str(idx)] = s
        self.save()

