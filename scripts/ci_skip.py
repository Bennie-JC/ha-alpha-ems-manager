"""Skip gates for the CI workflows (stdlib only: the pool runners have no gh or jq).

``push``    decides whether ci.yml may skip its heavy jobs on a push to main or a tag.
``nightly`` decides whether the nightly workflow runs the full suite.

Both decisions are conservative: any doubt, missing data or API error means "run".
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from datetime import UTC, datetime, timedelta

CI_PATH = ".github/workflows/ci.yml"
NIGHTLY_PATH = ".github/workflows/nightly.yml"
NIGHTLY_JOB_PREFIX = "Nightly full suite"
MAX_AGE = timedelta(days=7)
PAGES = 3
PER_PAGE = 100


def decide_push(tree, success_runs, failed_trees) -> bool:
    """True when the heavy jobs may be skipped for the commit with this tree sha.

    ``success_runs``: dicts with ``tree`` and ``tests`` (the conclusions of that
    run's ``Tests (shard ...)`` jobs). ``failed_trees``: trees of failed runs.
    """
    if not tree or tree in (failed_trees or ()):
        return False
    for run in success_runs or ():
        if run.get("tree") != tree:
            continue
        tests = run.get("tests")
        if tests and all(c == "success" for c in tests):
            return True
    return False


def decide_nightly(
    head_sha, commits_since, last_real_full_run, now, max_age=MAX_AGE
) -> bool:
    """True when the nightly must run the full suite.

    ``last_real_full_run``: None or a dict with ``completed_at`` (aware datetime).
    ``commits_since``: number of commits on main newer than that run's head, or
    None when unknown.
    """
    if not head_sha or last_real_full_run is None:
        return True
    completed = last_real_full_run.get("completed_at")
    if completed is None or commits_since is None or commits_since > 0:
        return True
    return now - completed > max_age


def _parse_time(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _make_api():
    token = os.environ["GITHUB_TOKEN"]

    def api(path):
        req = urllib.request.Request(
            f"https://api.github.com/{path}",
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
            },
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.load(resp)

    return api


def _runs(api, repo, workflow_file, status):
    runs = []
    for page in range(1, PAGES + 1):
        data = api(
            f"repos/{repo}/actions/workflows/{workflow_file}/runs"
            f"?status={status}&per_page={PER_PAGE}&page={page}"
        )
        batch = data["workflow_runs"]
        runs.extend(batch)
        if len(batch) < PER_PAGE:
            break
    return runs


def _tree(api, repo, sha, cache):
    if sha not in cache:
        cache[sha] = api(f"repos/{repo}/git/commits/{sha}")["tree"]["sha"]
    return cache[sha]


def _test_conclusions(api, repo, run_id):
    jobs = api(f"repos/{repo}/actions/runs/{run_id}/jobs?per_page=100")["jobs"]
    return [j["conclusion"] for j in jobs if (j.get("name") or "").startswith("Tests")]


def push_decision(api, repo, sha) -> bool:
    cache: dict = {}
    tree = _tree(api, repo, sha, cache)
    file = CI_PATH.rsplit("/", 1)[1]
    success_runs = []
    for run in _runs(api, repo, file, "success"):
        if run.get("conclusion") != "success":
            continue
        run_tree = _tree(api, repo, run["head_sha"], cache)
        entry = {"id": run["id"], "tree": run_tree, "tests": None}
        if run_tree == tree:
            entry["tests"] = _test_conclusions(api, repo, run["id"])
        success_runs.append(entry)
    failed_trees = {
        _tree(api, repo, run["head_sha"], cache)
        for run in _runs(api, repo, file, "failure")
        if run.get("conclusion") == "failure"
    }
    return decide_push(tree, success_runs, failed_trees)


def _is_real_full_run(api, repo, run_id) -> bool:
    jobs = api(f"repos/{repo}/actions/runs/{run_id}/jobs?per_page=100")["jobs"]
    mine = [j for j in jobs if (j.get("name") or "").startswith(NIGHTLY_JOB_PREFIX)]
    return (
        bool(mine)
        and any(j.get("conclusion") == "success" for j in mine)
        and not any(j.get("conclusion") == "failure" for j in mine)
    )


def nightly_decision(api, repo, head_sha, now, max_age=MAX_AGE) -> bool:
    file = NIGHTLY_PATH.rsplit("/", 1)[1]
    last = None
    for run in _runs(api, repo, file, "success"):
        if run.get("conclusion") == "success" and _is_real_full_run(
            api, repo, run["id"]
        ):
            last = run
            break  # newest first
    if last is None:
        return True
    commits_since = api(f"repos/{repo}/compare/{last['head_sha']}...{head_sha}")[
        "ahead_by"
    ]
    return decide_nightly(
        head_sha,
        commits_since,
        {"completed_at": _parse_time(last["updated_at"])},
        now,
        max_age,
    )


def _emit(name, value):
    with open(os.environ["GITHUB_OUTPUT"], "a") as fh:
        fh.write(f"{name}={'true' if value else 'false'}\n")
    print(f"{name}={'true' if value else 'false'}")


def _min_one(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be an integer of at least 1")
    return number


def _parse_nightly_args(argv):
    parser = argparse.ArgumentParser(prog="ci_skip.py nightly")
    parser.add_argument(
        "--max-age-days",
        type=_min_one,
        default=MAX_AGE.days,
        help="run the full suite when the last real full run is older (default 7)",
    )
    return parser.parse_args(argv)


def main(argv=None, api=None, env=None, now=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    env = os.environ if env is None else env
    mode = argv[0] if argv else "push"
    name = "run" if mode == "nightly" else "already_passed"
    max_age = MAX_AGE
    if mode == "nightly":
        max_age = timedelta(days=_parse_nightly_args(argv[1:]).max_age_days)
    try:
        api = api or _make_api()
        repo, sha = env["REPO"], env["SHA"]
        if mode == "nightly":
            value = nightly_decision(api, repo, sha, now or datetime.now(UTC), max_age)
        else:
            ref_type, event = env.get("REF_TYPE"), env.get("EVENT_NAME")
            # On the nightly (schedule event) the suite always runs: this branch only
            # skips on a push to main or a tag.
            if env.get("PROGRAMME_REF"):
                value = False
                print("Programme preview: the suite runs.")
            elif not (event == "push" and ref_type in ("branch", "tag")):
                value = False
                print("Not a push to main or a tag: the suite runs.")
            else:
                value = push_decision(api, repo, sha)
    except Exception as exc:  # any doubt means: run everything
        print(f"Gate error ({exc!r}): running everything.")
        value = mode == "nightly"
    _emit(name, value)
    return 0


if __name__ == "__main__":
    sys.exit(main())
