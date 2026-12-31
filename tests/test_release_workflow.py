"""Static checks for the manual pre-release workflow (issue #486)."""

from __future__ import annotations

import contextlib
import copy
import json
import re
import textwrap
import types
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
RELEASE = ROOT / ".github" / "workflows" / "release.yml"
EMS_NG_CI = ROOT / ".github" / "workflows" / "ems-ng-ci.yml"

PREFLIGHT, TAG, RELEASE_STEP = "Guard and preflight", "Tag", "Release"
PROMOTE_GUARD, PROMOTE_STEP = "Promote guard", "Promote release"
PROMOTE_IF = "${{ inputs.promote_existing }}"
NOT_PROMOTE_IF = "${{ !inputs.promote_existing }}"
CREATING_STEPS = (
    PREFLIGHT,
    "Dashboard export",
    "Dashboard artifact",
    TAG,
    RELEASE_STEP,
    "Release assets",
)
# Built from parts so this file never contains the banned sequence itself.
BANNED_CLI = "g" + "h "
PUSH_GATE = re.compile(r"""\[\s*["']push["']\s*\]|["']push["']\s+in\b|\.push\b""")


def _triggers(wf: dict) -> set[str]:
    on = wf.get("on", wf.get(True))
    if isinstance(on, str):
        return {on}
    if isinstance(on, list):
        return set(on)
    return set(on or {})


def _guard() -> str:
    wf = yaml.safe_load(EMS_NG_CI.read_text())
    return wf["jobs"]["targeted"]["runs-on"]


def _job(wf: dict) -> dict:
    assert set(wf["jobs"]) == {"publish-release"}
    return wf["jobs"]["publish-release"]


def _step(wf: dict, name: str) -> dict:
    (step,) = [s for s in _job(wf)["steps"] if s.get("name") == name]
    return step


def _names(wf: dict) -> list[str]:
    return [s.get("name", s.get("uses")) for s in _job(wf)["steps"]]


HACS_JSON = ROOT / "hacs.json"
HACS_FORBIDDEN = ("zip_release", "filename", "hide_default_branch")
BETA_PHRASES = (
    "show beta versions",
    "beta versions are enabled",
    "commit sha",
    "enable-beta-versions",
)
BETA_DOCS = (
    "docs/en/installation.md",
    "docs/nl/installation.md",
    "README.md",
    "docs/ems-ng/INSTALLATION.md",
    "docs/ems-ng/README.md",
)


def _real_hacs() -> dict:
    return json.loads(HACS_JSON.read_text())


def _real_docs() -> dict[str, str]:
    return {name: (ROOT / name).read_text() for name in BETA_DOCS}


GUARD_START = "# prerelease flag guard (start)"
GUARD_END = "# prerelease flag guard (end)"


def _guard_block(wf: dict) -> str:
    run = _step(wf, PREFLIGHT)["run"]
    start = run.index(GUARD_START)
    return run[start : run.index(GUARD_END) + len(GUARD_END)]


def check(
    wf: dict,
    text: str,
    hacs: dict | None = None,
    docs: dict[str, str] | None = None,
) -> list[str]:
    """Return the problems of a release workflow (empty means it is fine)."""
    problems: list[str] = []
    if _triggers(wf) != {"workflow_dispatch"}:
        problems.append("triggers")
    on = wf.get("on", wf.get(True)) or {}
    version = (on.get("workflow_dispatch") or {}).get("inputs", {}).get("version", {})
    if not (version.get("required") is True and version.get("type") == "string"):
        problems.append("version input")
    pre_in = (on.get("workflow_dispatch") or {}).get("inputs", {}).get("prerelease", {})
    if not (
        pre_in.get("type") == "choice"
        and pre_in.get("options") == ["auto", "true", "false"]
        and pre_in.get("default") == "auto"
    ):
        problems.append("prerelease input")
    promote_in = (
        (on.get("workflow_dispatch") or {})
        .get("inputs", {})
        .get("promote_existing", {})
    )
    if not (promote_in.get("type") == "boolean" and promote_in.get("default") is False):
        problems.append("promote_existing input")
    if wf.get("permissions") != {"contents": "write"}:
        problems.append("permissions")
    job = _job(wf)
    if job.get("runs-on") != _guard():
        problems.append("runs-on")
    if not job.get("timeout-minutes"):
        problems.append("timeout")
    # In the job container the default run shell is dash, which has no
    # pipefail (run 49410370038): run steps must default to bash.
    if (job.get("defaults") or {}).get("run", {}).get("shell") != "bash":
        problems.append("shell")
    names = _names(wf)
    try:
        if not names.index(PREFLIGHT) < names.index(TAG) < names.index(RELEASE_STEP):
            problems.append("order")
    except ValueError:
        problems.append("steps missing")
        return problems
    try:
        guard_step = _step(wf, PROMOTE_GUARD)
        promote_step = _step(wf, PROMOTE_STEP)
    except ValueError:
        problems.append("promote steps missing")
        return problems
    for step in (guard_step, promote_step):
        if step.get("if") != PROMOTE_IF:
            problems.append("promote condition " + step["name"])
    for name in CREATING_STEPS:
        if _step(wf, name).get("if") != NOT_PROMOTE_IF:
            problems.append("normal-mode condition " + name)
    guard_run = guard_step["run"]
    for needle in (
        "refs/heads/main",
        "version input is empty",
        "ls-remote",
        "releases/tags/",
        "sys.exit(1)",
    ):
        if needle not in guard_run:
            problems.append("promote guard lacks " + needle)
    promote_run = promote_step["run"]
    if (
        'method="PATCH"' not in promote_run
        or '{"prerelease": False, "make_latest": "true"}' not in promote_run
        or "!= 200" not in promote_run
        or "git tag" in promote_run
        or "RELEASE_NOTES" in promote_run
    ):
        problems.append("promote payload")
    pre = _step(wf, PREFLIGHT)["run"]
    for needle in (
        "refs/heads/main",
        "manifest.json",
        "ls-remote",
        "RELEASE_NOTES_",
        "sys.exit(1)",
        "api.github.com/repos/",
        "status != 200",
        "range(7, 12)",
        "Gate %d:",
        "lack a pass line",
    ):
        if needle not in pre:
            problems.append("preflight lacks " + needle)
    # The token's reported push flag is a false negative for the workflow
    # token, so the preflight must not gate on it (the tag push fails safely).
    if PUSH_GATE.search(pre):
        problems.append("push permission gate")
    rel = _step(wf, RELEASE_STEP)["run"]
    if (
        "/releases" not in rel
        or '"prerelease": is_pre' not in rel
        or '"make_latest": "false" if is_pre else "true"' not in rel
        or 'is_pre = suffixed or os.environ["RELEASE_PRERELEASE"]' not in rel
        or _step(wf, RELEASE_STEP)["env"].get("RELEASE_PRERELEASE")
        != "${{ inputs.prerelease }}"
    ):
        problems.append("release payload")
    if (
        _step(wf, PREFLIGHT)["env"].get("RELEASE_PRERELEASE")
        != "${{ inputs.prerelease }}"
        or GUARD_START not in pre
        or GUARD_END not in pre
    ):
        problems.append("prerelease guard")
    if '"tag_name"' not in rel or "!= 201" not in rel:
        problems.append("release checks")
    # The tag HACS installs is "v" + the version the preflight matched against
    # the manifest, in the preflight, the tag step and the release payload.
    if '"tag_name": "v" + version' not in rel or 'tag = "v" + version' not in pre:
        problems.append("release tag")
    if 'git tag -a "v${RELEASE_VERSION}"' not in _step(wf, TAG)["run"]:
        problems.append("tag step")
    hacs = _real_hacs() if hacs is None else hacs
    for key in HACS_FORBIDDEN:
        if key in hacs:
            problems.append("hacs.json has " + key)
    docs = _real_docs() if docs is None else docs
    for name in BETA_DOCS:
        for phrase in BETA_PHRASES:
            if phrase in docs.get(name, "").lower():
                problems.append(name + " has " + phrase)
    for banned in (BANNED_CLI, "jq", "GH_TOKEN", "concurrency", "secrets.", "cosign"):
        if banned in text:
            problems.append("banned " + banned)
    return problems


def _real() -> tuple[dict, str]:
    text = RELEASE.read_text()
    return yaml.safe_load(text), text


def test_real_workflow_is_clean():
    wf, text = _real()
    assert check(wf, text) == []


def test_inputs_and_token_go_through_env_only():
    wf, _ = _real()
    for step in _job(wf)["steps"]:
        if "run" in step:
            assert "${{" not in step["run"], step.get("name")
    assert "github.token" in _step(wf, PREFLIGHT)["env"]["API_TOKEN"]
    assert _step(wf, TAG)["env"]["RELEASE_VERSION"] == "${{ inputs.version }}"


def test_prerelease_flag_reaches_the_release_step_through_env():
    wf, _ = _real()
    env = _step(wf, RELEASE_STEP)["env"]
    assert env["RELEASE_PRERELEASE"] == "${{ inputs.prerelease }}"


def test_tag_is_annotated_and_pushed():
    run = _step(_real()[0], TAG)["run"]
    assert "git tag -a" in run and "git push origin" in run


def test_no_zip_asset_and_recovery_are_documented():
    text = RELEASE.read_text()
    assert "zip_release" in text
    assert "git push origin :refs/tags/" in text


def test_only_container_python_and_standard_library():
    wf, _ = _real()
    # Python 3.13 comes from the job container (as in ci.yml); setup-python
    # finds no 3.13 build for Debian 12 inside it (run 49407018343).
    assert _job(wf)["container"].startswith("python:3.13-bookworm@sha256:")
    uses = [s["uses"] for s in _job(wf)["steps"] if "uses" in s]
    assert uses == [
        "actions/checkout@v5",
        "actions/cache@v4",
        "actions/upload-artifact@v4",
    ]
    pips = re.findall(r"pip [^\n]*", RELEASE.read_text())
    assert pips == ["pip install -r requirements-test.txt"]


def test_every_run_step_uses_bash_or_python():
    # dash (the container default) rejects `set -o pipefail`; only bash (the
    # job default) and python are valid shells in this job.
    wf, _ = _real()
    assert _job(wf)["defaults"] == {"run": {"shell": "bash"}}
    for step in _job(wf)["steps"]:
        if "run" in step:
            assert step.get("shell", "bash") in {"bash", "python"}, step.get("name")


def test_dashboard_is_exported_as_artifact_and_release_assets():
    wf, _ = _real()
    names = _names(wf)
    assert names.index("Dashboard export") < names.index(TAG)
    export = _step(wf, "Dashboard export")["run"]
    assert "scripts/export_dashboard.py --check --json dist/alpha-ems.json" in export
    assert "docs/dashboards/alpha-ems.yaml dist/alpha-ems.yaml" in export
    upload = _step(wf, "Dashboard artifact")
    assert upload["uses"] == "actions/upload-artifact@v4"
    paths = upload["with"]["path"].split()
    assert paths == ["dist/alpha-ems.yaml", "dist/alpha-ems.json"]
    assert names.index(RELEASE_STEP) < names.index("Release assets")
    assets = _step(wf, "Release assets")["run"]
    for needle in ("uploads.github.com", "releases/tags/", "alpha-ems.*", "!= 201"):
        assert needle in assets


def _mutated(fn) -> tuple[dict, str]:
    wf, text = _real()
    wf = copy.deepcopy(wf)
    text = fn(wf, text) or text
    return wf, text


MUTATIONS = {
    "pull_request added": lambda wf, t: wf[True].update(pull_request={}),
    "prerelease hardcoded": lambda wf, t: _step(wf, RELEASE_STEP).update(
        run=_step(wf, RELEASE_STEP)["run"].replace(
            '"prerelease": is_pre', '"prerelease": True'
        )
    ),
    "prerelease hard-coded false": lambda wf, t: _step(wf, RELEASE_STEP).update(
        run=_step(wf, RELEASE_STEP)["run"].replace(
            '"prerelease": is_pre', '"prerelease": False'
        )
    ),
    "make_latest hard-coded": lambda wf, t: _step(wf, RELEASE_STEP).update(
        run=_step(wf, RELEASE_STEP)["run"].replace(
            '"false" if is_pre else "true"', '"true"'
        )
    ),
    "prerelease env dropped": lambda wf, t: _step(wf, RELEASE_STEP)["env"].pop(
        "RELEASE_PRERELEASE"
    ),
    "prerelease input default true": lambda wf, t: wf[True]["workflow_dispatch"][
        "inputs"
    ]["prerelease"].update(default="true"),
    "suffix guard removed": lambda wf, t: _step(wf, PREFLIGHT).update(
        run=_step(wf, PREFLIGHT)["run"]
        .replace(GUARD_START, "# x")
        .replace(GUARD_END, "# y")
    ),
    "suffix guard moved after tag": lambda wf, t: (
        _step(wf, TAG).update(run=_step(wf, TAG)["run"] + "\n" + _guard_block(wf)),
        _step(wf, PREFLIGHT).update(
            run=_step(wf, PREFLIGHT)["run"].replace(_guard_block(wf), "")
        ),
    ),
    "prerelease preflight env dropped": lambda wf, t: _step(wf, PREFLIGHT)["env"].pop(
        "RELEASE_PRERELEASE"
    ),
    "promote_existing input dropped": lambda wf, t: wf[True]["workflow_dispatch"][
        "inputs"
    ].pop("promote_existing"),
    "promote_existing default true": lambda wf, t: wf[True]["workflow_dispatch"][
        "inputs"
    ]["promote_existing"].update(default=True),
    "promote guard unconditioned": lambda wf, t: _step(wf, PROMOTE_GUARD).pop("if"),
    "promote step unconditioned": lambda wf, t: _step(wf, PROMOTE_STEP).pop("if"),
    "promote step main guard dropped": lambda wf, t: _step(wf, PROMOTE_GUARD).update(
        run=_step(wf, PROMOTE_GUARD)["run"].replace("refs/heads/main", "x")
    ),
    "promote step tag check dropped": lambda wf, t: _step(wf, PROMOTE_GUARD).update(
        run=_step(wf, PROMOTE_GUARD)["run"].replace("ls-remote", "x")
    ),
    "promote step payload changed": lambda wf, t: _step(wf, PROMOTE_STEP).update(
        run=_step(wf, PROMOTE_STEP)["run"].replace('"make_latest": "true"', '"x": 1')
    ),
    "promote guard removed": lambda wf, t: _job(wf)["steps"].remove(
        _step(wf, PROMOTE_GUARD)
    ),
    "make_latest dropped": lambda wf, t: _step(wf, RELEASE_STEP).update(
        run=_step(wf, RELEASE_STEP)["run"].replace('"make_latest":', '"x":')
    ),
    "prerelease input dropped": lambda wf, t: wf[True]["workflow_dispatch"][
        "inputs"
    ].pop("prerelease"),
    "tag stops being v+version": lambda wf, t: _step(wf, RELEASE_STEP).update(
        run=_step(wf, RELEASE_STEP)["run"].replace('"v" + version', "version")
    ),
    "preflight tag changed": lambda wf, t: _step(wf, PREFLIGHT).update(
        run=_step(wf, PREFLIGHT)["run"].replace('tag = "v" + version', "tag = version")
    ),
    "tag step changed": lambda wf, t: _step(wf, TAG).update(
        run=_step(wf, TAG)["run"].replace(
            '"v${RELEASE_VERSION}"', '"${RELEASE_VERSION}"'
        )
    ),
    "ubuntu-latest": lambda wf, t: _job(wf).update({"runs-on": "ubuntu-latest"}),
    "reordered": lambda wf, t: _job(wf)["steps"].reverse(),
    "no timeout": lambda wf, t: _job(wf).pop("timeout-minutes"),
    "no bash default": lambda wf, t: _job(wf).pop("defaults"),
    "wider permissions": lambda wf, t: wf["permissions"].update(actions="write"),
    "cli added": lambda wf, t: t + "\n" + BANNED_CLI + "release create\n",
    "ref guard dropped": lambda wf, t: _step(wf, PREFLIGHT).update(
        run=_step(wf, PREFLIGHT)["run"].replace("refs/heads/main", "x")
    ),
    "remote tag check dropped": lambda wf, t: _step(wf, PREFLIGHT).update(
        run=_step(wf, PREFLIGHT)["run"].replace("ls-remote", "x")
    ),
    "200 check dropped": lambda wf, t: _step(wf, PREFLIGHT).update(
        run=_step(wf, PREFLIGHT)["run"].replace("status != 200", "status < 0")
    ),
    "gate check dropped": lambda wf, t: _step(wf, PREFLIGHT).update(
        run=_step(wf, PREFLIGHT)["run"].replace("range(7, 12)", "range(0)")
    ),
    "gate message dropped": lambda wf, t: _step(wf, PREFLIGHT).update(
        run=_step(wf, PREFLIGHT)["run"].replace("lack a pass line", "x")
    ),
    "push gate added": lambda wf, t: _step(wf, PREFLIGHT).update(
        run=_step(wf, PREFLIGHT)["run"]
        + 'if not data["permissions"]["push"]:\n    fail("no push")\n'
    ),
    "push membership gate added": lambda wf, t: _step(wf, PREFLIGHT).update(
        run=_step(wf, PREFLIGHT)["run"] + 'if "push" in permissions:\n    pass\n'
    ),
}


@pytest.mark.parametrize("name", CREATING_STEPS)
def test_dropping_normal_mode_condition_is_detected(name):
    wf, text = _mutated(lambda wf, t: _step(wf, name).pop("if"))
    assert check(wf, text) != []


def test_creating_steps_skip_and_promote_steps_run_in_promote_mode():
    wf, _ = _real()
    for name in CREATING_STEPS:
        assert _step(wf, name)["if"] == NOT_PROMOTE_IF
    for name in (PROMOTE_GUARD, PROMOTE_STEP):
        assert _step(wf, name)["if"] == PROMOTE_IF
    names = _names(wf)
    assert names.index(PROMOTE_GUARD) < names.index(PROMOTE_STEP)


def test_default_is_full_release_and_header_no_longer_says_prerelease_default():
    wf, text = _real()
    inputs = wf[True]["workflow_dispatch"]["inputs"]
    assert inputs["prerelease"]["default"] == "auto"
    assert inputs["prerelease"]["type"] == "choice"
    assert inputs["prerelease"]["options"] == ["auto", "true", "false"]
    assert inputs["promote_existing"]["default"] is False
    assert "By default (prerelease = true)" not in text


@pytest.mark.parametrize("key", HACS_FORBIDDEN)
def test_hacs_json_key_is_detected(key):
    wf, text = _real()
    assert check(wf, text, hacs={**_real_hacs(), key: True}) != []


@pytest.mark.parametrize("name", BETA_DOCS)
def test_doc_with_beta_phrase_is_detected(name):
    wf, text = _real()
    docs = _real_docs()
    assert check(wf, text, docs=docs) == []
    for extra in (
        "Enable **Show beta versions**.",
        "Zet **Show beta versions** aan.",
        "HACS only offers it when beta versions are enabled.",
        "HACS shows a commit sha as the update.",
        "See [x](INSTALLATION.md#enable-beta-versions).",
    ):
        bad = {**docs, name: docs[name] + "\n" + extra}
        assert check(wf, text, docs=bad) != []


@pytest.mark.parametrize("name", sorted(MUTATIONS))
def test_mutation_is_detected(name):
    def apply(wf, text):
        out = MUTATIONS[name](wf, text)
        return out if isinstance(out, str) else text

    wf, text = _mutated(apply)
    assert check(wf, text) != []


def test_preflight_checks_200_and_has_no_push_permission_gate():
    pre = _step(_real()[0], PREFLIGHT)["run"]
    assert "if status != 200:" in pre
    assert not PUSH_GATE.search(pre)
    assert "permissions" not in pre


def test_no_forbidden_token_prefix():
    assert not re.search("ghs" + "_", RELEASE.read_text())


def test_gate_pattern_requires_each_gate_line():
    pre = _step(_real()[0], PREFLIGHT)["run"]
    assert "for gate in range(7, 12):" in pre
    pattern = re.search(r'pattern = r"(.*)" % gate', pre).group(1)
    full = "\n".join(f"Gate {n}: pass" for n in range(7, 12))
    for n in range(7, 12):
        assert re.search(pattern % n, full, re.M)
        without = "\n".join(x for x in full.split("\n") if f"Gate {n}:" not in x)
        assert not re.search(pattern % n, without, re.M)
    assert re.search(pattern % 7, "- Gate 7: evidence FOO.md", re.M)
    assert not re.search(pattern % 7, "Gate 7: fail", re.M)


def test_notes_with_gates_7_to_10_only_are_rejected():
    pre = _step(_real()[0], PREFLIGHT)["run"]
    pattern = re.search(r'pattern = r"(.*)" % gate', pre).group(1)
    old = "\n".join(f"Gate {n}: pass" for n in range(7, 11))
    missing = [n for n in range(7, 12) if not re.search(pattern % n, old, re.M)]
    assert missing == [11]
    assert re.search(pattern % 11, old + "\nGate 11: evidence RUN-1", re.M)


def test_suffix_guard_lives_in_preflight_before_tag_and_release():
    wf, _ = _real()
    names = _names(wf)
    assert names.index(PREFLIGHT) < names.index(TAG) < names.index(RELEASE_STEP)
    block = _guard_block(wf)
    assert "disagree" in block and "-(alpha|beta|rc)" in block
    for name in (TAG, RELEASE_STEP):
        assert "disagree" not in _step(wf, name)["run"]


def _run_guard(version: str, flag: str) -> str | None:
    """Execute the preflight guard block; return the failure message or None."""
    wf, _ = _real()
    code = textwrap.dedent(_guard_block(wf))
    failures: list[str] = []

    def fail(message):
        failures.append(message)
        raise SystemExit(1)

    env = {"RELEASE_PRERELEASE": flag}
    scope = {
        "os": types.SimpleNamespace(environ=env),
        "re": re,
        "fail": fail,
        "version": version,
    }
    with contextlib.suppress(SystemExit):
        exec(code, scope)
    return failures[0] if failures else None


@pytest.mark.parametrize(
    ("version", "flag", "ok"),
    [
        ("1.0.0-beta.5", "false", False),
        ("1.0.0-rc.1", "false", False),
        ("1.0.0-beta.81.1", "false", False),
        ("1.0.0-beta.81.1", "auto", True),
        ("1.0.0-alpha.2", "false", False),
        ("1.0.0-beta.5", "auto", True),
        ("1.0.0-beta.5", "true", True),
        ("1.0.0", "false", True),
        ("1.0.0", "auto", True),
        ("1.0.0", "true", True),
        ("1.0.0", "maybe", False),
    ],
)
def test_preflight_guard_decision(version, flag, ok):
    message = _run_guard(version, flag)
    assert (message is None) is ok
    if message and flag == "false":
        assert version in message and "'false'" in message


def _run_release_flags(version, flag, tmp_path, monkeypatch) -> dict:
    wf, _ = _real()
    run = _step(wf, RELEASE_STEP)["run"].split("request = urllib.request.Request(")[0]
    notes = tmp_path / "docs" / "ems-ng"
    notes.mkdir(parents=True)
    (notes / f"RELEASE_NOTES_{version}.md").write_text("notes", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("RELEASE_VERSION", version)
    monkeypatch.setenv("RELEASE_PRERELEASE", flag)
    monkeypatch.setenv("REPO", "r")
    scope: dict = {}
    exec(textwrap.dedent(run), scope)
    return scope["payload"]


@pytest.mark.parametrize(
    ("version", "flag", "pre"),
    [
        ("1.0.0-beta.5", "auto", True),
        ("1.0.0-beta.5", "true", True),
        ("1.0.0-beta.81.1", "auto", True),
        ("1.0.0", "auto", False),
        ("1.0.0", "false", False),
        ("1.0.0", "true", True),
    ],
)
def test_release_payload_flags(version, flag, pre, tmp_path, monkeypatch):
    payload = _run_release_flags(version, flag, tmp_path, monkeypatch)
    assert payload["prerelease"] is pre
    assert payload["make_latest"] == ("false" if pre else "true")


@pytest.mark.parametrize(
    "name", ["suffix guard removed", "suffix guard moved after tag"]
)
def test_suffix_guard_mutations_are_detected(name):
    wf, text = _mutated(MUTATIONS[name])
    assert check(wf, text) != []
