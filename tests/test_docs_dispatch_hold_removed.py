"""Guard: the ems-ng docs must not describe a hold written through dispatch."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

DOCS = Path(__file__).resolve().parents[1] / "docs" / "ems-ng"
DISPATCH = DOCS / "ALPHAESS_DISPATCH.md"

BANNED = [
    r"fallback\s+hold",
    r"floor\s+hold",
    r"hold\s+situations",
    r"stays\s+unchanged[^.\n]{0,60}hold|hold[^.\n]{0,60}stays\s+unchanged",
    r"EMS\s+hold\s+is\s+the\s+guard",
]


def _current_docs() -> list[Path]:
    return sorted(p for p in DOCS.glob("*.md") if not p.name.startswith("RELEASE_"))


def test_scan_covers_the_dispatch_doc() -> None:
    assert DISPATCH in _current_docs()


@pytest.mark.parametrize("path", _current_docs(), ids=lambda p: p.name)
def test_no_dispatch_hold_wording(path: Path) -> None:
    text = path.read_text()
    for pattern in BANNED:
        assert not re.search(pattern, text, re.IGNORECASE), (path.name, pattern)


@pytest.mark.parametrize(
    "needle",
    [
        "effective_reserve",
        "kept_on_unload",
        "hold_not_executable",
        "no expiry timer",
        "10-100",
        "12 h",
        "16 financial writes a day",
    ],
)
def test_dispatch_doc_describes_reserve_hold(needle: str) -> None:
    assert needle in DISPATCH.read_text()


def test_banned_patterns_catch_the_old_text() -> None:
    old = "the EMS fallback hold takes over; an existing floor hold; Hold situations"
    assert sum(bool(re.search(p, old, re.IGNORECASE)) for p in BANNED) == 3
