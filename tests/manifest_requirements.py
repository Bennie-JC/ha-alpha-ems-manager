"""Shared guard for the manifest ``requirements`` list.

The only allowed requirement is ``highspy``: a pinned numerical LP solver that
runs locally with no network access, so it is not an API or network client.
Any other requirement, or a loose version specifier, is rejected.
"""

from __future__ import annotations

ALLOWED_REQUIREMENT_NAMES = frozenset({"highspy"})
HIGHSPY_PIN = "highspy==1.16.1"


def assert_only_allowed_requirements(requirements: list[str]) -> None:
    """Fail unless ``requirements`` is exactly the pinned local solver."""
    names = {r.split("==", 1)[0] for r in requirements}
    assert names <= ALLOWED_REQUIREMENT_NAMES, (
        f"unexpected requirements: {sorted(names - ALLOWED_REQUIREMENT_NAMES)}"
    )
    assert requirements == [HIGHSPY_PIN], f"expected exactly {HIGHSPY_PIN}"
