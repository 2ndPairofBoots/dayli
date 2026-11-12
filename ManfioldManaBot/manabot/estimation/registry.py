"""Versioned model registry.

Every learned artefact (statistical model, ensemble weights) is stored as an
immutable, JSON-serialisable version with its validation metrics. Exactly one
version per kind is ``active``. Activation and rollback are explicit, audited
actions; nothing in the system activates a model on its own.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

from ..db.store import Store, loads


class ModelRegistry:
    def __init__(self, store: Store):
        self.store = store

    def _decode(self, row: dict[str, Any] | None) -> dict[str, Any] | None:
        if row:
            row["params"] = loads(row["params"], {})
            row["metrics"] = loads(row["metrics"], {})
        return row

    def active(self, kind: str) -> dict[str, Any] | None:
        return self._decode(self.store.one("SELECT * FROM model_registry WHERE kind = ? AND status = 'active'", (kind,)))

    def get(self, version: str) -> dict[str, Any] | None:
        return self._decode(self.store.one("SELECT * FROM model_registry WHERE version = ?", (version,)))

    def list(self, kind: str | None = None) -> list[dict[str, Any]]:
        if kind:
            rows = self.store.query("SELECT * FROM model_registry WHERE kind = ? ORDER BY created_ts DESC", (kind,))
        else:
            rows = self.store.query("SELECT * FROM model_registry ORDER BY created_ts DESC")
        return [self._decode(r) for r in rows]  # type: ignore[misc]

    def register(self, kind: str, params: dict[str, Any], metrics: dict[str, Any], *, notes: str = "", actor: str = "system") -> str:
        """Store a new candidate version. It has no effect until activated."""
        stamp = datetime.now(tz=timezone.utc).strftime("%Y%m%d-%H%M%S")
        version = f"{kind}-{stamp}"
        n = 1
        while self.get(version):
            n += 1
            version = f"{kind}-{stamp}-{n}"
        current = self.active(kind)
        self.store.insert(
            "model_registry",
            {"version": version, "kind": kind, "created_ts": time.time(), "params": params, "metrics": metrics,
             "status": "candidate", "parent": current["version"] if current else None, "notes": notes},
        )
        self.store.audit(actor, "model.register", version=version, kind=kind, metrics=metrics)
        return version

    def activate(self, version: str, actor: str) -> None:
        row = self.get(version)
        if not row:
            raise ValueError(f"unknown model version {version}")
        with self.store.tx():
            previous = self.active(row["kind"])
            if previous and previous["version"] == version:
                return
            if previous:
                self.store.update("model_registry", {"version": previous["version"]}, {"status": "retired"})
            # ``parent`` records what this version replaced when it went live (None = the
            # built-in defaults), which is exactly what a rollback has to restore.
            self.store.update("model_registry", {"version": version}, {"status": "active", "parent": previous["version"] if previous else None})
            self.store.audit(actor, "model.activate", version=version, kind=row["kind"], replaced=previous["version"] if previous else None)

    def deactivate(self, kind: str, actor: str) -> None:
        """Turn a model kind off entirely (the system falls back to built-in defaults)."""
        current = self.active(kind)
        if current:
            self.store.update("model_registry", {"version": current["version"]}, {"status": "retired"})
            self.store.audit(actor, "model.deactivate", version=current["version"], kind=kind)

    def rollback(self, kind: str, actor: str) -> str | None:
        """Undo the last activation: restore whatever the active version replaced.

        Returns the version now in effect, ``"built-in defaults"`` if the active
        version had replaced nothing, or None if there was nothing active to undo.
        """
        current = self.active(kind)
        if not current:
            return None
        parent = current.get("parent")
        if parent and self.get(parent):
            self.activate(parent, actor)
            restored = parent
        else:
            self.deactivate(kind, actor)
            restored = "built-in defaults"
        self.store.audit(actor, "model.rollback", kind=kind, from_version=current["version"], to_version=restored)
        return restored
