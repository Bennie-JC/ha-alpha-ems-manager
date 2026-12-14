"""Result model and JSON writer of the restart-cycle harness."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1


@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "ok": bool(self.ok), "detail": self.detail}


@dataclass
class RestartResult:
    scenario: str
    ha_version: str
    integration_version: str
    checks: list[Check] = field(default_factory=list)
    #: Core-update scenario only: the HA version of the second start.
    ha_version_after: str | None = None

    def add(self, name: str, ok: bool, detail: str = "") -> Check:
        check = Check(name, ok, detail)
        self.checks.append(check)
        return check

    @property
    def ok(self) -> bool:
        """True only with at least one check and every check passing."""
        return bool(self.checks) and all(check.ok for check in self.checks)

    def as_dict(self) -> dict[str, Any]:
        extra = (
            {"ha_version_after": self.ha_version_after} if self.ha_version_after else {}
        )
        return {
            **extra,
            "schema": SCHEMA_VERSION,
            "scenario": self.scenario,
            "ha_version": self.ha_version,
            "integration_version": self.integration_version,
            "checks": [check.as_dict() for check in self.checks],
            "ok": self.ok,
        }

    def write(self, path: Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.as_dict(), indent=2, sort_keys=True) + "\n")
        return path
