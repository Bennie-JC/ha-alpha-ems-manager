"""The shared manifest requirements guard rejects anything but the pinned solver."""

from __future__ import annotations

import pytest

from .manifest_requirements import assert_only_allowed_requirements


def test_the_pinned_solver_alone_is_accepted() -> None:
    assert_only_allowed_requirements(["highspy==1.16.1"])


@pytest.mark.parametrize(
    "requirements",
    [
        [],
        ["highspy==1.16.1", "requests==2.0"],
        ["requests==2.0"],
        ["highspy>=1.16.1"],
        ["highspy"],
        ["highspy==1.16.0"],
    ],
)
def test_extra_missing_or_unpinned_requirements_are_rejected(
    requirements: list[str],
) -> None:
    with pytest.raises(AssertionError):
        assert_only_allowed_requirements(requirements)
