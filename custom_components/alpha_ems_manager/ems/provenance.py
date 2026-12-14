"""Shared provenance type: a value, where it came from and how sure we are (pure)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

SOURCE_OVERRIDE = "override"
SOURCE_LEARNED = "learned"
SOURCE_SPEC = "spec"
SOURCE_DERIVED = "derived"
SOURCE_DEFAULT_UNCONFIRMED = "default_unconfirmed"

#: The source vocabulary, strongest claim first. ``spec`` is an empty tier for
#: now: nothing resolves to it until manufacturer data is wired in.
SOURCES: tuple[str, ...] = (
    SOURCE_OVERRIDE,
    SOURCE_LEARNED,
    SOURCE_SPEC,
    SOURCE_DERIVED,
    SOURCE_DEFAULT_UNCONFIRMED,
)


@dataclass(frozen=True, slots=True)
class Sourced:
    """A value with its provenance; ``confidence`` is None when not measured."""

    value: Any
    source: str
    confidence: float | None = None

    def __post_init__(self) -> None:
        if self.source not in SOURCES:
            raise ValueError(f"unknown provenance source: {self.source!r}")
