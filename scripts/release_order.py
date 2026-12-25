"""Release-order helpers: version order for the release list (standard library only).

The integration has no update entity. The "update available" notice comes from
HACS, which reads the GitHub Latest release; ``/releases/latest`` skips
pre-releases. These helpers compare versions numerically and detect a Latest
release that is lower than the newest release.
"""

from __future__ import annotations

import re

_TAG = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:-beta\.(\d+)(?:\.(\d+))?)?$")


def parse_version(tag: str) -> tuple[int, ...]:
    """Parse ``1.0.0``, ``1.0.0-beta.N`` or ``1.0.0-beta.N.M`` into a sortable tuple.

    A full release sorts above its betas (PEP 440 style); numbers compare
    numerically, never lexically.
    """
    match = _TAG.match(str(tag).strip())
    if not match:
        raise ValueError(f"unsupported version tag: {tag!r}")
    major, minor, patch, beta, hotfix = match.groups()
    base = (int(major), int(minor), int(patch))
    if beta is None:
        return (*base, 1, 0, 0)
    return (*base, 0, int(beta), int(hotfix or 0))


def newest_release(releases: list[dict]) -> dict | None:
    """Return the newest release by version; drafts ignored, pre-releases kept."""
    candidates = [r for r in releases if not r.get("draft")]
    if not candidates:
        return None
    return max(candidates, key=lambda r: parse_version(r["tag_name"]))


def update_offered(installed: str, latest_reported: str) -> bool:
    """True only when the reported latest is strictly higher than installed."""
    return parse_version(latest_reported) > parse_version(installed)


def latest_is_stale(releases: list[dict], latest_tag: str) -> bool:
    """True when the release marked Latest is lower than the newest release."""
    newest = newest_release(releases)
    if newest is None:
        return False
    return parse_version(latest_tag) < parse_version(newest["tag_name"])
