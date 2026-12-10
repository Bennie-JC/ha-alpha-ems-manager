"""Versioned schema for learned forecast parameters (pure Python, no I/O).

``LearnedState`` bundles the learned parameters of the forecasters. The
sections are ``load``, ``pv``, ``thermal``, ``price``, ``battery`` and
``weather`` (added in version 3; empty until the weather forecast pipeline
stores its observation buffer, stored forecast and chain step there). The
``thermal``, ``price`` and ``weather`` sections are opaque dicts here. Unknown top-level
keys are kept in ``extra`` and written back unchanged. Validation only rejects
non-finite floats; a section holding one is reset on its own, never the whole
state.
"""

from __future__ import annotations

import copy
import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

LEARNED_STATE_VERSION = 3
SECTIONS = ("load", "pv", "thermal", "price", "battery", "weather")


class UnsupportedVersion(ValueError):
    """The state was written by a newer schema version than this code knows."""


@dataclass(frozen=True)
class LearnedState:
    """Learned forecast parameters per section plus unknown extra keys."""

    version: int = LEARNED_STATE_VERSION
    load: dict[str, Any] = field(default_factory=dict)
    pv: dict[str, Any] = field(default_factory=dict)
    thermal: dict[str, Any] = field(default_factory=dict)
    price: dict[str, Any] = field(default_factory=dict)
    battery: dict[str, Any] = field(default_factory=dict)
    weather: dict[str, Any] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialise to a plain dict; ``extra`` keys are written at top level."""
        out: dict[str, Any] = copy.deepcopy(self.extra)
        out["version"] = self.version
        for name in SECTIONS:
            out[name] = copy.deepcopy(getattr(self, name))
        return out

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> LearnedState:
        """Build a state from ``raw``, migrating older versions."""
        version = _read_version(raw)
        if version > LEARNED_STATE_VERSION:
            raise UnsupportedVersion(
                f"learned state version {version} is newer than {LEARNED_STATE_VERSION}"
            )
        data = migrate(raw, version) if version < LEARNED_STATE_VERSION else dict(raw)
        sections = {name: _clean_section(data.get(name)) for name in SECTIONS}
        extra = {
            k: copy.deepcopy(v)
            for k, v in data.items()
            if k != "version" and k not in SECTIONS
        }
        return cls(version=LEARNED_STATE_VERSION, extra=extra, **sections)


def migrate(raw: Mapping[str, Any], from_version: int) -> dict[str, Any]:
    """Migrate ``raw`` from ``from_version`` to the current version (pure)."""
    if (
        isinstance(from_version, bool)
        or not isinstance(from_version, int)
        or from_version < 0
    ):
        raise ValueError(f"invalid learned state version: {from_version!r}")
    if from_version > LEARNED_STATE_VERSION:
        raise UnsupportedVersion(
            f"learned state version {from_version} is newer than "
            f"{LEARNED_STATE_VERSION}"
        )
    out: dict[str, Any] = {}
    # 0 -> 1: sections are copied, every other key moves along as extra.
    for key, value in raw.items():
        if key != "version":
            out[key] = copy.deepcopy(value)
    # 1 -> 2: the ``battery`` section is added (empty unless already present).
    if from_version < 2:
        out.setdefault("battery", {})
    # 2 -> 3: the ``weather`` section is added (empty unless already present).
    if from_version < 3:
        out.setdefault("weather", {})
    out["version"] = LEARNED_STATE_VERSION
    return out


def _read_version(raw: Mapping[str, Any]) -> int:
    version = raw.get("version", 0)
    if isinstance(version, bool) or not isinstance(version, int) or version < 0:
        raise ValueError(f"invalid learned state version: {version!r}")
    return version


def _clean_section(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping) or not _is_finite(value):
        return {}
    return copy.deepcopy(dict(value))


def _is_finite(value: Any) -> bool:
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, Mapping):
        return all(_is_finite(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return all(_is_finite(v) for v in value)
    return True
