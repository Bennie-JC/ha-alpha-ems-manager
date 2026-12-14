"""Obtain an older release of the integration without relying on local tags.

The release tags are usually absent from a CI checkout, so a tag is looked up
locally first, then fetched (``git fetch --depth 1 origin tag <tag>``, then
``git fetch --tags --force origin``) and the integration directory is extracted
with ``git archive`` into a temporary directory outside the repository.
"""

from __future__ import annotations

import io
import subprocess
import tarfile
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import NamedTuple

REPO_ROOT = Path(__file__).resolve().parents[2]
INTEGRATION_PATH = "custom_components/alpha_ems_manager"
FETCH_TIMEOUT_S = 60
#: Tag spellings tried for the targeted fetch (the prefix is not known locally).
TAG_PREFIXES = ("v", "")


class RestartCycleError(RuntimeError):
    """A scenario precondition of the restart cycle cannot be met."""


class Completed(NamedTuple):
    returncode: int
    stdout: str
    stderr: str


Runner = Callable[[Sequence[str], int], Completed]


def run_git(args: Sequence[str], timeout: int = FETCH_TIMEOUT_S) -> Completed:
    """Run ``git <args>`` in the repository; a timeout is a failed command."""
    try:
        done = subprocess.run(
            ["git", *args],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return Completed(124, "", f"timed out after {timeout} s")
    return Completed(done.returncode, done.stdout, done.stderr)


def _first_line(text: str) -> str:
    lines = [line for line in text.splitlines() if line.strip()]
    return lines[0].strip() if lines else "no output"


def _local_tags(version: str, runner: Runner) -> list[str]:
    done = runner(["tag", "-l", f"*{version}"], FETCH_TIMEOUT_S)
    if done.returncode != 0:
        return []
    return [line.strip() for line in done.stdout.splitlines() if line.strip()]


def _unique(tags: list[str], version: str) -> str | None:
    if len(tags) > 1:
        raise RestartCycleError(
            f"ambiguous release tag for {version}: {', '.join(sorted(tags))}"
        )
    return tags[0] if tags else None


def resolve_tag(version: str, runner: Runner = run_git) -> str:
    """Return the one tag ending in ``version``, fetching it when missing."""
    found = _unique(_local_tags(version, runner), version)
    if found:
        return found
    failure = ""
    for prefix in TAG_PREFIXES:
        tag = f"{prefix}{version}"
        done = runner(["fetch", "--depth", "1", "origin", "tag", tag], FETCH_TIMEOUT_S)
        if done.returncode == 0:
            break
        failure = failure or _first_line(done.stderr)
    else:
        done = runner(["fetch", "--tags", "--force", "origin"], FETCH_TIMEOUT_S)
        if done.returncode != 0:
            failure = failure or _first_line(done.stderr)
    found = _unique(_local_tags(version, runner), version)
    if found:
        return found
    raise RestartCycleError(
        f"cannot obtain release tag for {version}: git fetch failed "
        f"({failure or 'tag still missing after fetch'}); "
        "fetch tags first (checkout fetch-depth: 0)"
    )


def extract_release(version: str, runner: Runner = run_git) -> Path:
    """Extract the integration of release ``version``; return its directory."""
    tag = resolve_tag(version, runner)
    done = subprocess.run(
        ["git", "archive", tag, INTEGRATION_PATH],
        cwd=REPO_ROOT,
        capture_output=True,
        timeout=FETCH_TIMEOUT_S,
        check=False,
    )
    if done.returncode != 0:
        detail = _first_line(done.stderr.decode(errors="replace"))
        raise RestartCycleError(f"git archive failed for {tag}: {detail}")
    target = Path(tempfile.mkdtemp(prefix="restart-cycle-release-"))
    with tarfile.open(fileobj=io.BytesIO(done.stdout)) as archive:
        archive.extractall(target, filter="data")
    return target / INTEGRATION_PATH
