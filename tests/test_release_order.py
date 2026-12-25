"""Version order guard for the release list (#4043)."""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location(
    "release_order", ROOT / "scripts" / "release_order.py"
)
ro = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ro)


def rel(tag, prerelease=True, draft=False):
    return {"tag_name": tag, "prerelease": prerelease, "draft": draft}


@pytest.mark.parametrize(
    ("installed", "latest", "offered"),
    [
        ("1.0.0-beta.101", "1.0.0-beta.96", False),  # AC-1 regression
        ("1.0.0-beta.10", "1.0.0-beta.9", False),  # lexical trap
        ("1.0.0-beta.9", "1.0.0-beta.10", True),
        ("1.0.0-beta.101", "1.0.0-beta.101", False),
        ("1.0.0-beta.101", "1.0.0-beta.102", True),  # AC-2
        ("1.0.0-beta.77", "1.0.0-beta.77.1", True),
        ("1.0.0-beta.101", "1.0.0", True),
        ("1.0.0", "1.0.0-beta.101", False),
    ],
)
def test_update_offered(installed, latest, offered):
    assert ro.update_offered(installed, latest) is offered


def test_newest_release_mixed_list_ignores_drafts():
    releases = [
        rel("1.0.0-beta.96", prerelease=False),
        rel("1.0.0-beta.101"),
        rel("1.0.0-beta.9"),
        rel("1.0.0-beta.200", draft=True),
        rel("1.0.0-beta.77.1"),
    ]
    assert ro.newest_release(releases)["tag_name"] == "1.0.0-beta.101"


def test_newest_release_hotfix_and_full():
    assert (
        ro.newest_release([rel("1.0.0-beta.77"), rel("1.0.0-beta.77.1")])["tag_name"]
        == "1.0.0-beta.77.1"
    )
    assert (
        ro.newest_release([rel("1.0.0-beta.101"), rel("1.0.0", prerelease=False)])[
            "tag_name"
        ]
        == "1.0.0"
    )


def test_newest_release_empty_or_only_drafts():
    assert ro.newest_release([]) is None
    assert ro.newest_release([rel("1.0.0-beta.1", draft=True)]) is None


def test_latest_is_stale():
    releases = [rel("1.0.0-beta.101"), rel("1.0.0-beta.96", prerelease=False)]
    assert ro.latest_is_stale(releases, "1.0.0-beta.96") is True
    promoted = [rel("1.0.0-beta.101", prerelease=False), releases[1]]
    assert ro.latest_is_stale(promoted, "1.0.0-beta.101") is False
    assert ro.latest_is_stale([], "1.0.0-beta.96") is False


def test_unsupported_tag_raises():
    with pytest.raises(ValueError, match="unsupported"):
        ro.parse_version("nightly")
