"""Structure test of .github/workflows/ems-ng-ci.yml."""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

WORKFLOW = (
    Path(__file__).resolve().parents[1] / ".github" / "workflows" / "ems-ng-ci.yml"
)
BASE = "agent/ems-next-generation"
PROGRAMME_GLOB = "agent/ems-*"

NIGHTLY = "agent/ems-ng-nightly"
BASE_CHECK = "agent/ems-ng-base-check"
PR_NUMBER = (
    "github.event.pull_request.number || "
    "github.ref_name == 'agent/ems-ng-base-check' && 'basecheck' || 'nightly'"
)
CANCEL = "${{ github.event_name == 'pull_request' }}"


def _load() -> dict:
    return yaml.safe_load(WORKFLOW.read_text())


def test_trigger_pull_request_for_programme_branches_and_nightly_push():
    wf = _load()
    on = wf.get("on", wf.get(True))
    assert set(on) == {"pull_request", "push"}
    pr = on["pull_request"]
    assert pr["types"] == ["opened", "synchronize", "reopened"]
    assert pr["branches"] == [PROGRAMME_GLOB]
    assert "main" not in pr["branches"]
    assert "paths" not in pr
    assert "paths-ignore" not in pr
    assert on["push"] == {"branches": [NIGHTLY, BASE_CHECK]}
    assert "workflow_dispatch" not in on


def test_permissions_read_only():
    assert _load()["permissions"] == {"contents": "read"}


def test_workflow_level_concurrency_cancels_only_pull_requests():
    conc = _load()["concurrency"]
    assert conc["group"] == (
        "ems-ng-ci-${{ github.event.pull_request.number || github.ref_name }}"
    )
    assert conc["cancel-in-progress"] == CANCEL


def test_every_job_has_timeout_and_concurrency():
    jobs = _load()["jobs"]
    assert {
        "impact",
        "lint",
        "targeted",
        "twin",
        "hassfest",
        "hacs",
        "guard-checks",
    } <= set(jobs)
    groups = set()
    for name, job in jobs.items():
        assert isinstance(job.get("timeout-minutes"), int), name
        conc = job["concurrency"]
        assert conc["cancel-in-progress"] == CANCEL, name
        assert "|| 'nightly'" in conc["group"], name
        if name == "heavy":
            continue
        if name == "install":
            assert conc["group"].startswith("ems-ng-heavy-"), name
            assert conc["group"].endswith("-install"), name
            continue
        assert conc["group"].startswith("ems-ng-light-"), name
        assert conc["group"].endswith(f"-{name}"), name
        groups.add(conc["group"])
    assert len(groups) == len(jobs) - 2


def test_only_heavy_is_sharded():
    for name, job in _load()["jobs"].items():
        assert ("strategy" in job) == (name == "heavy"), name


def test_job_conditions():
    jobs = _load()["jobs"]
    not_pr = "github.event_name != 'pull_request' && "
    assert jobs["impact"]["if"] == "github.event_name != 'pull_request'"
    assert jobs["hassfest"]["if"] == not_pr + "needs.impact.outputs.code == 'true'"
    assert jobs["hacs"]["if"] == not_pr + "needs.impact.outputs.code == 'true'"
    assert jobs["guard-checks"]["if"] == not_pr + "needs.impact.outputs.code == 'true'"
    assert jobs["twin"]["if"] == not_pr + "needs.impact.outputs.twin == 'true'"
    assert jobs["targeted"]["if"] == not_pr + "needs.impact.outputs.tests != ''"
    assert set(jobs["targeted"]["needs"]) == {"impact", "lint"}
    assert "if" not in jobs["lint"]


def test_twin_job_installs_twin_requirements_and_runs_tests():
    steps = _load()["jobs"]["twin"]["steps"]
    runs = [s.get("run", "") for s in steps]
    assert "pip install -r experiments/twin/requirements.txt" in runs
    assert any(
        s.get("run") == "python -m pytest -q"
        and s.get("working-directory") == "experiments/twin"
        for s in steps
    )


def test_impact_job_fetches_full_history_and_exposes_outputs():
    job = _load()["jobs"]["impact"]
    assert job["steps"][0]["with"]["fetch-depth"] == 0
    assert set(job["outputs"]) == {"code", "twin", "tests"}


def test_lint_scope_excludes_experiments():
    runs = [s.get("run", "") for s in _load()["jobs"]["lint"]["steps"]]
    ruff = [r for r in runs if r.startswith("ruff ")]
    assert len(ruff) == 2
    for cmd in ruff:
        assert not cmd.rstrip().endswith(" .")
        assert "experiments" not in cmd
        assert "custom_components" in cmd and "tests" in cmd


CI = WORKFLOW.parent / "ci.yml"


def _heavy() -> dict:
    return _load()["jobs"]["heavy"]


def _step(job: dict, step_id_or_name: str) -> dict:
    for s in job["steps"]:
        if step_id_or_name in (s.get("id"), s.get("name")):
            return s
    raise AssertionError(step_id_or_name)


def _ci_test_job() -> dict:
    return yaml.safe_load(CI.read_text())["jobs"]["test"]


def test_heavy_condition_is_the_nightly_pushes_only():
    cond = " ".join(_heavy()["if"].split())
    assert cond == (
        "github.event_name == 'push' && "
        "(github.ref == 'refs/heads/agent/ems-ng-nightly' || "
        "github.ref == 'refs/heads/agent/ems-ng-base-check')"
    )


def test_impact_short_circuits_on_push_without_calling_the_script():
    steps = _load()["jobs"]["impact"]["steps"]
    run = next(s["run"] for s in steps if s.get("id") == "impact")
    push_branch, _, rest = run.partition("exit 0")
    assert '"$GITHUB_EVENT_NAME" = "push"' in push_branch
    for line in ("code=true", "twin=true", "tests="):
        assert f'echo "{line}"' in push_branch
    assert "ems_impact.py" not in push_branch
    assert "ems_impact.py" in rest


def test_install_job_runs_like_heavy_and_is_bounded():
    job = _load()["jobs"]["install"]
    assert " ".join(job["if"].split()) == " ".join(_heavy()["if"].split())
    assert job["timeout-minutes"] == 20
    assert job["needs"] == ["impact", "lint"]
    assert "strategy" not in job
    runs = " ".join(s.get("run", "") for s in job["steps"])
    assert "scripts/ems_install_check.py" in runs
    assert "tests/install/test_clean_install.py" in runs
    assert "grep -E '^pytest-homeassistant-custom-component=='" in runs


def test_heavy_needs_impact_and_lint():
    assert _heavy()["needs"] == ["impact", "lint"]


def test_heavy_has_8_shards_and_60_minute_timeout():
    job = _heavy()
    assert job["strategy"]["matrix"]["shard"] == [1, 2, 3, 4, 5, 6, 7, 8]
    assert job["timeout-minutes"] == 60


def test_heavy_concurrency_is_own_group_per_pr_and_shard():
    conc = _heavy()["concurrency"]
    assert conc["cancel-in-progress"] == CANCEL
    assert conc["group"] == (
        "ems-ng-heavy-${{ " + PR_NUMBER + " }}-${{ matrix.shard }}"
    )
    for name, job in _load()["jobs"].items():
        if name == "install":
            assert job["concurrency"]["group"] == (
                "ems-ng-heavy-${{ " + PR_NUMBER + " }}-install"
            )
        elif name != "heavy":
            assert job["concurrency"]["group"] != conc["group"]
            assert not job["concurrency"]["group"].startswith("ems-ng-heavy-")


def test_every_group_gives_a_base_check_push_its_own_group():
    jobs = _load()["jobs"]
    # impact, lint, targeted, twin, hassfest, hacs, guard-checks, heavy, install
    assert len(jobs) == 9
    groups = set()
    for name, job in jobs.items():
        group = job["concurrency"]["group"]
        assert PR_NUMBER in group, name
        assert "'basecheck'" in group, name
        assert "|| 'nightly'" in group, name
        assert group.index("'basecheck'") < group.index("'nightly'"), name
        # Never cancelled by a push: only pull_request events cancel.
        assert job["concurrency"]["cancel-in-progress"] == CANCEL, name
        groups.add(group)
    assert len(groups) == len(jobs)


def test_heavy_checkout_full_history_and_python_setup():
    steps = _heavy()["steps"]
    assert steps[0]["uses"].startswith("actions/checkout@")
    assert steps[0]["with"]["fetch-depth"] == 0
    # Python 3.13 comes from the job container; the pip cache from actions/cache.
    assert _heavy()["container"].startswith("python:3.13-bookworm")
    # Git must trust the checkout, which another uid owns, before any git call.
    assert steps[1]["run"] == (
        'git config --global --add safe.directory "$GITHUB_WORKSPACE"'
    )
    cache = steps[2]
    assert cache["uses"].startswith("actions/cache@")
    assert cache["with"]["path"] == _heavy()["env"]["PIP_CACHE_DIR"]
    assert cache["with"]["path"].startswith("/")
    assert "hashFiles('requirements-test.txt')" in cache["with"]["key"]
    assert {"run": "pip install -r requirements-test.txt"} in steps


def test_heavy_commands_match_ci_yml():
    ci = _ci_test_job()
    heavy = _heavy()
    assert _step(heavy, "select")["run"] == _step(ci, "select")["run"]
    ci_run = _step(ci, "Run this shard")["run"]
    ci_run = "".join(
        line + "\n"
        for line in ci_run.splitlines()
        # Timings and the report-only coverage run belong to main's ci.yml.
        if "--junitxml" not in line and "--cov" not in line
    )
    assert _step(heavy, "Run this shard")["run"] == ci_run


def test_heavy_hash_seed_and_no_artifacts():
    heavy = _heavy()
    assert _load()["env"]["PYTHONHASHSEED"] == "0"
    assert heavy["env"]["PYTHONHASHSEED"] == "0"
    text = yaml.safe_dump(heavy)
    assert "junitxml" not in text
    assert "upload-artifact" not in text


SMOKE = (
    Path(__file__).resolve().parents[1]
    / ".github"
    / "workflows"
    / "ems-ng-highspy-smoke.yml"
)


def _smoke_wf() -> dict:
    return yaml.safe_load(SMOKE.read_text())


def test_smoke_triggers_and_permissions():
    wf = _smoke_wf()
    on = wf.get("on", wf.get(True))
    assert set(on) == {"pull_request", "push", "workflow_dispatch"}
    assert on["push"] == {"branches": [NIGHTLY]}
    pr = on["pull_request"]
    assert pr["types"] == ["opened", "synchronize", "reopened"]
    assert pr["branches"] == ["main"]
    assert "paths" not in pr
    assert "paths-ignore" not in pr
    assert BASE not in SMOKE.read_text().split("jobs:")[0]
    assert wf["permissions"] == {"contents": "read"}


#: The static aarch64 wheel check (no aarch64 code runs) and the amd64 integration
#: smoke: both run on the guarded pool runner.
WHEEL_LEG = "aarch64-wheel-check"
INTEGRATION_LEG = "smoke-ha-integration"
ALL_LEGS = (WHEEL_LEG, INTEGRATION_LEG)  # the order of gate.needs
POOL_RUNS_ON = (
    "${{ github.event.pull_request && "
    "github.event.pull_request.head.repo.full_name != github.repository && "
    "'ubuntu-latest' || "
    'fromJSON(\'["self-hosted","linux","alpha-ems-ci"]\') }}'
)
LEG_CONDITION = "needs.impact.outputs.relevant == 'true'"
HA_IMAGE_RE = r"ghcr\.io/home-assistant/home-assistant:2026\.11\.\d+"


def test_smoke_legs_runner_timeout_and_needs():
    jobs = _smoke_wf()["jobs"]
    assert set(jobs) == {"impact", *ALL_LEGS, "gate"}
    for leg in ALL_LEGS:
        assert jobs[leg]["runs-on"] == POOL_RUNS_ON, leg
        assert jobs[leg]["needs"] == "impact"
        assert "concurrency" not in jobs[leg]
    assert jobs[WHEEL_LEG]["timeout-minutes"] == 10
    assert jobs[INTEGRATION_LEG]["timeout-minutes"] == 20


def test_smoke_wheel_leg_runs_the_static_check_script():
    steps = _smoke_wf()["jobs"][WHEEL_LEG]["steps"]
    runs = [s["run"] for s in steps if "run" in s]
    assert runs == ["python scripts/aarch64_wheel_check.py"]
    assert any(s.get("uses", "").startswith("actions/checkout@") for s in steps)
    assert any(s.get("uses", "").startswith("actions/setup-python@") for s in steps)


def test_ci_wheel_check_job_runs_the_static_check_script():
    job = _ci_wf()["jobs"]["aarch64_wheel_check"]
    assert job["runs-on"] == POOL_RUNS_ON
    assert job["timeout-minutes"] == 10
    assert job["if"] == (
        "github.event.action != 'labeled' || github.event.label.name == 'ci:heavy'"
    )
    runs = [s["run"] for s in job["steps"] if "run" in s]
    assert runs == ["python scripts/aarch64_wheel_check.py"]
    uses = [s.get("uses", "") for s in job["steps"]]
    assert "./.github/actions/merge-main" in uses
    assert any(u.startswith("actions/checkout@") for u in uses)


def test_smoke_workflow_level_concurrency():
    wf = _smoke_wf()
    assert wf["concurrency"]["cancel-in-progress"] == CANCEL
    assert wf["concurrency"]["group"] == (
        "ems-ng-highspy-smoke-${{ github.event.pull_request.number || github.run_id }}"
    )


def test_no_job_has_a_matrix_and_every_job_has_a_timeout():
    for name, job in _smoke_wf()["jobs"].items():
        assert "matrix" not in job.get("strategy", {}), name
        assert "timeout-minutes" in job, name


def test_smoke_legs_depend_on_impact_only():
    jobs = _smoke_wf()["jobs"]
    for leg in ALL_LEGS:
        cond = jobs[leg]["if"]
        assert cond == LEG_CONDITION
        assert "label" not in cond


def test_smoke_impact_is_relevant_on_push():
    steps = _smoke_wf()["jobs"]["impact"]["steps"]
    run = next(s["run"] for s in steps if s.get("id") == "impact")
    assert '"$GITHUB_EVENT_NAME" = "push"' in run.split("exit 0")[0]


MIRROR = "public.ecr.aws/docker/library/"


def _assert_mirror_pull_retry(runs: str, image: str) -> None:
    assert f"docker pull {MIRROR}{image}" in runs
    assert f"-w /w {MIRROR}{image} sh" in runs
    assert "for i in 1 2 3; do" in runs
    assert "exit 1" in runs and "sleep $((i * 15))" in runs


def test_smoke_gate_job():
    gate = _smoke_wf()["jobs"]["gate"]
    assert gate["name"] == "HiGHS smoke gate"
    assert gate["needs"] == ["impact", *ALL_LEGS]
    assert gate["if"] == "always()"
    step = gate["steps"][0]
    env = step["env"]
    assert env["IMPACT"] == "${{ needs.impact.result }}"
    assert env["RELEVANT"] == "${{ needs.impact.outputs.relevant }}"
    for leg in ALL_LEGS:
        assert f"${{{{ needs.{leg}.result }}}}" in env["LEGS"]
    assert env["LEGS"].count("needs.") == len(ALL_LEGS)
    run = step["run"]
    assert '[ "$IMPACT" = "success" ] ||' in run
    assert '[ "$RELEVANT" = "true" ] && [ "$r" != "success" ]' in run
    assert '"$r" = "cancelled"' in run
    assert '[ "$RELEVANT" != "true" ] && [ "$r" != "skipped" ]' in run
    assert "label" not in str(step).lower()


def _gate_passes(impact: str, relevant: str, legs: list[str], event: str) -> bool:
    run = _smoke_wf()["jobs"]["gate"]["steps"][0]["run"]
    assert len(legs) == len(ALL_LEGS)
    env = {
        "IMPACT": impact,
        "RELEVANT": relevant,
        "LEGS": " ".join(legs),
        "GITHUB_EVENT_NAME": event,
        "PATH": os.environ["PATH"],
    }
    return subprocess.run(["bash", "-c", run], env=env).returncode == 0


@pytest.mark.parametrize(
    ("event", "impact", "relevant", "legs", "ok"),
    [
        # PR to main, change not relevant: every leg skipped.
        ("pull_request", "success", "false", ["skipped"] * 2, True),
        # PR to main, change not relevant, but a leg ran or failed.
        ("pull_request", "success", "false", ["success"] * 2, False),
        ("pull_request", "success", "false", ["success", "failure"], False),
        # PR to main, relevant: every leg must succeed (the wheel leg first).
        ("pull_request", "success", "true", ["success"] * 2, True),
        ("pull_request", "success", "true", ["success", "skipped"], False),
        ("pull_request", "success", "true", ["skipped", "success"], False),
        ("pull_request", "success", "true", ["skipped"] * 2, False),
        ("pull_request", "success", "true", ["failure", "success"], False),
        ("pull_request", "success", "true", ["success", "failure"], False),
        ("pull_request", "success", "true", ["cancelled", "success"], False),
        # impact itself did not succeed.
        ("pull_request", "failure", "false", ["skipped"] * 2, False),
        ("pull_request", "cancelled", "", ["skipped"] * 2, False),
        # push (nightly) and dispatch: impact reports relevant=true.
        ("push", "success", "true", ["success"] * 2, True),
        ("workflow_dispatch", "success", "true", ["success"] * 2, True),
        ("push", "success", "true", ["skipped", "success"], False),
        ("workflow_dispatch", "success", "true", ["skipped"] * 2, False),
        ("push", "success", "true", ["failure", "success"], False),
        ("workflow_dispatch", "success", "true", ["cancelled", "success"], False),
    ],
)
def test_smoke_gate_pass_rule(event, impact, relevant, legs, ok):
    assert _gate_passes(impact, relevant, legs, event) is ok


@pytest.mark.parametrize("result", ["failure", "cancelled", "skipped"])
def test_smoke_gate_is_red_when_the_wheel_leg_is_not_green(result):
    gate = _smoke_wf()["jobs"]["gate"]
    ids = re.findall(r"needs\.([\w-]+)\.result", gate["steps"][0]["env"]["LEGS"])
    assert WHEEL_LEG in gate["needs"] and WHEEL_LEG in ids
    results = ["success"] * len(ids)
    results[ids.index(WHEEL_LEG)] = result
    assert _gate_passes("success", "true", results, "pull_request") is False
    assert _gate_passes("success", "true", ["success"] * len(ids), "push") is True


def test_smoke_gate_needs_and_legs_match_the_job_ids_in_the_yaml():
    jobs = _smoke_wf()["jobs"]
    gate = jobs["gate"]
    legs = set(jobs) - {"impact", "gate"}
    assert set(gate["needs"]) == {"impact", *legs}
    env_ids = re.findall(r"needs\.([\w-]+)\.result", gate["steps"][0]["env"]["LEGS"])
    assert sorted(env_ids) == sorted(legs)


def test_smoke_gate_uses_the_w14_runs_on_guard():
    # W14: the gate is one of the three light jobs (lint, impact, gate); it uses
    # the light-tier form of the fork guard, not the heavy pool expression.
    gate = _smoke_wf()["jobs"]["gate"]
    assert gate["runs-on"] == (
        "${{ github.event.pull_request && "
        "github.event.pull_request.head.repo.full_name != github.repository && "
        "'ubuntu-latest' || 'orchestrator-light' }}"
    )


def test_highspy_pin_matches_manifest_and_test_requirements():
    root = Path(__file__).resolve().parents[1]
    manifest = json.loads(
        (root / "custom_components/alpha_ems_manager/manifest.json").read_text()
    )
    manifest_pins = [r for r in manifest["requirements"] if r.startswith("highspy")]
    test_pins = [
        line.strip()
        for line in (root / "requirements-test.txt").read_text().splitlines()
        if line.startswith("highspy")
    ]
    assert len(manifest_pins) == 1
    assert len(test_pins) == 1
    assert manifest_pins == test_pins


def test_smoke_impact_job_checks_relevant_paths():
    job = _smoke_wf()["jobs"]["impact"]
    assert job["timeout-minutes"] == 5
    assert job["outputs"]["relevant"] == "${{ steps.impact.outputs.relevant }}"
    assert job["steps"][0]["with"]["fetch-depth"] == 0
    script = job["steps"][1]["run"]
    for path in (
        r"custom_components/alpha_ems_manager/manifest\.json",
        r"requirements[^/]*\.txt",
        r"scripts/highspy_smoke\.py",
        r"scripts/ha_runtime_install_check\.py",
        r"scripts/ha_integration_smoke\.py",
        r"tests/fixtures/beta58_seed\.py",
        "custom_components/alpha_ems_manager/",
        r"\.github/workflows/ems-ng-highspy-smoke\.yml",
    ):
        assert path in script
    assert "workflow_dispatch" in script


def test_smoke_job_names_do_not_repeat_other_workflows():
    def names(path: Path) -> set[str]:
        jobs = yaml.safe_load(path.read_text())["jobs"]
        return {job.get("name", key) for key, job in jobs.items()}

    # ci.yml deliberately carries copies of the smoke jobs for pull requests to
    # main (issue #648); tests/test_ci_main_startup_jobs.py guards those names.
    on_main_prs = {
        "HA 2026.11 integration smoke",
        "aarch64 wheel check (static)",
    }
    others: set[str] = set()
    for path in SMOKE.parent.glob("*.yml"):
        if path == SMOKE:
            continue
        found = names(path)
        if path.name == "ci.yml":
            found -= on_main_prs
        others |= found
    assert names(SMOKE) & others == set()


GUARD_LIST = Path(__file__).resolve().parent / "guard_tests.txt"


def _guard_entries() -> list[str]:
    return [
        line
        for line in GUARD_LIST.read_text().splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def test_guard_list_is_unique_has_no_inline_comments_and_exists_on_disk():
    entries = _guard_entries()
    assert entries
    assert len(entries) == len(set(entries))
    root = GUARD_LIST.parents[1]
    for entry in entries:
        assert "#" not in entry and " " not in entry, entry
        path, _, node = entry.partition("::")
        assert (root / path).is_file(), entry
        if node:
            assert re.search(
                rf"^(async )?def {re.escape(node)}\(", (root / path).read_text(), re.M
            ), entry


def test_guard_checks_job_matches_targeted_setup_and_reads_the_list():
    jobs = _load()["jobs"]
    guard, targeted = jobs["guard-checks"], jobs["targeted"]
    assert guard["name"] == "Guard checks"
    assert guard["runs-on"] == targeted["runs-on"]
    assert guard["container"] == targeted["container"]
    assert guard["env"] == targeted["env"]
    assert guard["needs"] == "impact"
    assert isinstance(guard["timeout-minutes"], int)
    assert guard["steps"][:-1] == targeted["steps"][:-1]
    assert guard["steps"][-1]["run"] == (
        "python -m pytest -q -n 4 $(grep -vE '^\\s*(#|$)' tests/guard_tests.txt)"
    )


# --- HA 2026.11 integration smoke (amd64 and aarch64) -------------------------

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "custom_components" / "alpha_ems_manager"


def _load_runner():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "ha_integration_smoke", ROOT / "scripts" / "ha_integration_smoke.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_integration_legs_run_the_runner_in_the_pinned_image():
    jobs = _smoke_wf()["jobs"]
    for leg in (INTEGRATION_LEG,):
        job = jobs[leg]
        assert re.fullmatch(HA_IMAGE_RE, job["env"]["HA_IMAGE"])
        run = "\n".join(s["run"] for s in job["steps"] if "run" in s)
        assert '"$HA_IMAGE"' in run
        assert "--entrypoint sh" in run
        assert "-e PYTHONPATH=/w" in run
        assert "custom_components/alpha_ems_manager/manifest.json" in run
        assert '--only-binary=:all: "$HIGHSPY_PIN"' in run
        assert "platform.machine()" in run
        assert "python3 scripts/ha_integration_smoke.py" in run
        upload = job["steps"][-1]
        assert upload["uses"].startswith("actions/upload-artifact@")
        assert upload["if"] == "always()"
        assert "home-assistant.log" in upload["with"]["path"]
        assert "ha-integration-smoke.jsonl" in upload["with"]["path"]
    names = {
        jobs[leg]["steps"][-1]["with"]["name"] for leg in jobs if "integration" in leg
    }
    assert names == {"ha-integration-smoke"}


def test_integration_runner_uses_the_shared_pytest_free_seed():
    import ast

    from . import test_ems_ng_beta58_entry_startup as startup
    from .fixtures import beta58_seed

    runner = _load_runner()
    assert runner.seed is beta58_seed
    for name in (
        "BETA58_OPTIONS_FIXTURE",
        "DATA_KEYS",
        "SOURCE_STATES",
        "PLANTED_DAYS",
        "PLANTED_BALANCE",
        "DAY_ONE",
    ):
        assert getattr(startup, name) is getattr(beta58_seed, name), name
    source = (ROOT / "tests" / "fixtures" / "beta58_seed.py").read_text()
    modules = {
        (n.module if isinstance(n, ast.ImportFrom) else a.name).split(".")[0]
        for n in ast.walk(ast.parse(source))
        if isinstance(n, (ast.Import, ast.ImportFrom))
        for a in (n.names if isinstance(n, ast.Import) else [n])
    }
    assert modules <= {"__future__", "datetime"}


def test_integration_runner_seeds_the_beta58_entry_as_a_disabled_2_1_entry(tmp_path):
    runner = _load_runner()
    from .fixtures import beta58_seed as seed

    entry_id = runner.seed_config_dir(tmp_path)
    storage = tmp_path / ".storage"
    entries = json.loads((storage / "core.config_entries").read_text())["data"][
        "entries"
    ]
    mine = next(e for e in entries if e["entry_id"] == entry_id)
    assert (mine["version"], mine["minor_version"]) == (2, 1)
    assert mine["disabled_by"] == "user"
    assert {**mine["data"], **mine["options"]}.keys() == set(
        seed.BETA58_OPTIONS_FIXTURE
    )
    assert set(mine["data"]) == set(seed.DATA_KEYS)
    frank = next(e for e in entries if e["domain"] == seed.FRANK_DOMAIN)
    assert mine["data"]["frank_entry_id"] == frank["entry_id"]
    assert (storage / f"alpha_ems_manager.{entry_id}.learning").exists()
    assert (
        tmp_path / "custom_components" / "alpha_ems_manager" / "manifest.json"
    ).exists()


def _seam_bindings(tree) -> dict[tuple[str, str], tuple[str, str]]:
    """``domain, service, _ = resolve_step("<lit>", "<lit>", ...)`` -> literal pair.

    Keyed by the bound (domain, service) variable names. Only a ``resolve_step``
    call whose first two arguments are string literals is recognised.
    """
    import ast

    out: dict[tuple[str, str], tuple[str, str]] = {}
    for node in ast.walk(tree):
        if not (
            isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Name)
            and node.value.func.id == "resolve_step"
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Tuple)
        ):
            continue
        names, args = node.targets[0].elts, node.value.args[:2]
        if (
            len(names) >= 2
            and all(isinstance(n, ast.Name) for n in names[:2])
            and len(args) == 2
            and all(
                isinstance(a, ast.Constant) and isinstance(a.value, str) for a in args
            )
        ):
            out[(names[0].id, names[1].id)] = (args[0].value, args[1].value)
    return out


def _async_call_sites(path: Path) -> tuple[set[tuple[str, str]], int]:
    """Literal (domain, service) pairs of ``hass.services.async_call`` and the rest."""
    import ast

    literal: set[tuple[str, str]] = set()
    dynamic = 0
    tree = ast.parse(path.read_text())
    # One seam map per function: two functions may bind the same names to
    # different literals (easee_write: ``_call_limit`` and ``_call_action``).
    seam_of: dict[int, dict[tuple[str, str], tuple[str, str]]] = {}
    for func in ast.walk(tree):
        if isinstance(func, ast.FunctionDef | ast.AsyncFunctionDef):
            local = _seam_bindings(func)
            for inner in ast.walk(func):
                seam_of[id(inner)] = local
    seam_default = _seam_bindings(tree)
    for node in ast.walk(tree):
        seam = seam_of.get(id(node), seam_default)
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "async_call"
            and ast.unparse(node.func.value).endswith("services")
        ):
            continue
        args = node.args[:2]
        if len(args) == 2 and all(
            isinstance(a, ast.Constant) and isinstance(a.value, str) for a in args
        ):
            literal.add((args[0].value, args[1].value))
        elif (
            len(args) == 2
            and all(isinstance(a, ast.Name) for a in args)
            and (args[0].id, args[1].id) in seam
        ):
            literal.add(seam[(args[0].id, args[1].id)])
        else:
            dynamic += 1
    return literal, dynamic


def test_stubbed_write_services_match_the_write_sites_in_the_code():
    from custom_components.alpha_ems_manager.alphaess_device import PERMITTED_SERVICES

    runner = _load_runner()
    expected: set[tuple[str, str]] = set()
    for name in ("easee_write", "airco_write", "boiler_write"):
        literal, dynamic = _async_call_sites(PACKAGE / f"{name}.py")
        assert literal and dynamic == 0, name
        expected |= literal
    # The AlphaESS adapter calls ``step.domain, step.service``, whose closed set is
    # PERMITTED_SERVICES (the adapter refuses every step outside it).
    literal, dynamic = _async_call_sites(PACKAGE / "alphaess_adapter.py")
    assert literal == set()
    assert dynamic == 2
    assert (
        "(step.domain, step.service) not in PERMITTED_SERVICES"
        in (PACKAGE / "alphaess_device.py").read_text()
    )
    expected |= set(PERMITTED_SERVICES)
    assert set(runner.WRITE_SERVICES) == expected
    assert len(runner.WRITE_SERVICES) == len(expected)


def test_no_other_module_calls_a_service_than_the_stubbed_writes_and_the_reads():
    write_files = {
        "easee_write",
        "ev_adapter",
        "outage_write",
        "backup_reserve",
        "airco_write",
        "boiler_write",
        "alphaess_adapter",
    }
    read_files = {"weather_source", "solcast_source", "calendar"}
    found = {
        path.stem
        for path in PACKAGE.rglob("*.py")
        if _async_call_sites(path) != (set(), 0)
    }
    assert found == write_files | read_files
    runner = _load_runner()
    reads = set(runner.READ_SERVICES)
    assert not reads & set(runner.WRITE_SERVICES)
    assert ("weather", "get_forecasts") in reads


def test_async_call_site_scan_accepts_the_seam_but_not_a_bare_variable(tmp_path):
    seam = tmp_path / "seam.py"
    seam.write_text(
        "async def f(hass, data):\n"
        '    domain, service, _ = resolve_step("easee", "set_x", None)\n'
        "    await hass.services.async_call(domain, service, data)\n"
    )
    assert _async_call_sites(seam) == ({("easee", "set_x")}, 0)
    bare = tmp_path / "bare.py"
    bare.write_text(
        "async def f(hass, data, domain, service):\n"
        "    await hass.services.async_call(domain, service, data)\n"
    )
    assert _async_call_sites(bare) == (set(), 1)
    nonlit = tmp_path / "nonlit.py"
    nonlit.write_text(
        "async def f(hass, data, step):\n"
        "    domain, service, _ = resolve_step(step.domain, step.service, None)\n"
        "    await hass.services.async_call(domain, service, data)\n"
    )
    assert _async_call_sites(nonlit) == (set(), 1)


ALL_WORKFLOWS = sorted(WORKFLOW.parent.glob("*.yml"))
#: Required checks per base branch (branch protection and the merge guard).
REQUIRED_CHECKS = {
    "agent/ems-*": {"Lint"},
    "main": {
        "Lint",
        "Hassfest",
        "HACS validation",
        "Twin tests",
        "Clean install",
        "HiGHS smoke gate",
    },
}


def _on_of(path: Path) -> dict:
    wf = yaml.safe_load(path.read_text())
    on = wf.get("on", wf.get(True))
    return on if isinstance(on, dict) else {}


def _branch_matches(pattern: str, branch: str) -> bool:
    regex = re.escape(pattern).replace(r"\*\*", ".*").replace(r"\*", "[^/]*")
    return re.fullmatch(regex, branch) is not None


def _all_workflow_jobs():
    for path in sorted(WORKFLOW.parent.glob("*.yml")):
        for job_id, job in yaml.safe_load(path.read_text())["jobs"].items():
            yield path.name, job_id, job


def test_w14_no_job_in_any_workflow_uses_an_arm_runner():
    jobs = list(_all_workflow_jobs())
    assert jobs
    for name, job_id, job in jobs:
        assert "arm" not in str(job.get("runs-on", "")).lower(), (name, job_id)
    assert "24.04-arm" not in "".join(
        p.read_text() for p in WORKFLOW.parent.rglob("*") if p.is_file()
    )


def test_w14_static_wheel_check_jobs_use_the_pool():
    wf_dir = WORKFLOW.parent
    for name, job_id in (
        ("ci.yml", "aarch64_wheel_check"),
        ("ems-ng-highspy-smoke.yml", "aarch64-wheel-check"),
    ):
        job = yaml.safe_load((wf_dir / name).read_text())["jobs"][job_id]
        assert "alpha-ems-ci" in job["runs-on"], (name, job_id)
        assert isinstance(job["timeout-minutes"], int)
        assert any(
            "scripts/aarch64_wheel_check.py" in s.get("run", "") for s in job["steps"]
        )


def test_every_job_in_every_workflow_has_a_timeout():
    for name, job_id, job in _all_workflow_jobs():
        if "uses" in job:
            continue  # a reusable-workflow call cannot set timeout-minutes
        timeout = job.get("timeout-minutes")
        # An int, or a matrix expression such as `${{ matrix.timeout }}`.
        assert isinstance(timeout, int) or str(timeout).startswith("${{"), (
            name,
            job_id,
        )


def test_w4_pr_workflows_have_no_paths_filter():
    for name in ("ems-ng-ci.yml", "ems-ng-highspy-smoke.yml"):
        on = _on_of(WORKFLOW.parent / name)
        for event in ("pull_request", "push"):
            cfg = on.get(event) or {}
            assert "paths" not in cfg, (name, event)
            assert "paths-ignore" not in cfg, (name, event)


def test_only_ems_ng_ci_triggers_on_programme_prs():
    matching = []
    for path in ALL_WORKFLOWS:
        pr = _on_of(path).get("pull_request") or {}
        branches = pr.get("branches") or []
        if any(_branch_matches(b, "agent/ems-beta68") for b in branches):
            matching.append(path.name)
    assert matching == ["ems-ng-ci.yml"]
    for name, job in _load()["jobs"].items():
        cond = " ".join(str(job.get("if", "")).split())
        if name == "lint":
            assert cond == ""
        else:
            # Every other job is skipped on pull_request events.
            assert "github.event_name != 'pull_request'" in cond or (
                "github.event_name == 'push'" in cond
            ), name


def test_required_checks_always_report():
    for path in (WORKFLOW, SMOKE, CI):
        pr = _on_of(path).get("pull_request") or {}
        assert "paths" not in pr, path.name
        assert "paths-ignore" not in pr, path.name
    assert "if" not in _load()["jobs"]["lint"]
    assert "paths" not in (_on_of(CI).get("pull_request") or {})
    assert _smoke_wf()["jobs"]["gate"]["if"] == "always()"
    ci_jobs = yaml.safe_load(CI.read_text())["jobs"]
    ci_names = {str(j.get("name", "")) for j in ci_jobs.values()}
    for check in REQUIRED_CHECKS["main"] - {"HiGHS smoke gate"}:
        assert check in ci_names, check
    assert _smoke_wf()["jobs"]["gate"]["name"] == "HiGHS smoke gate"
    ng_names = {str(j.get("name", "")) for j in _load()["jobs"].values()}
    assert REQUIRED_CHECKS["agent/ems-*"] <= ng_names


def _ci_wf() -> dict:
    return yaml.safe_load(CI.read_text())


def test_ci_has_dispatch_and_no_push_trigger_on_agent_branches():
    on = _on_of(CI)
    assert "workflow_dispatch" in on
    branches = (on.get("push") or {}).get("branches") or []
    assert branches == ["main"]
    assert not any(_branch_matches(b, "agent/ems-beta70") for b in branches)
    assert not any(_branch_matches(b, "agent/anything") for b in branches)


def test_ci_explains_how_to_dispatch_on_a_programme_branch():
    head = CI.read_text().split("\non:\n")[0]
    assert "workflow_dispatch" in head
    assert "gh workflow run ci.yml --ref agent/ems-beta70" in head


def test_ci_every_job_has_a_timeout():
    for name, job in _ci_wf()["jobs"].items():
        assert isinstance(job.get("timeout-minutes"), int), name


def test_ci_job_conditions_never_exclude_dispatch_or_push():
    jobs = _ci_wf()["jobs"]
    conds = {n: j["if"] for n, j in jobs.items() if "if" in j}
    # Every job except the unconditional arm-free ones carries a guard, and none
    # names a branch or excludes a dispatch.
    for name, cond in conds.items():
        assert "github.ref" not in cond, name
        assert "workflow_dispatch" not in cond, name
    # The skip gate outputs already_passed=false for a dispatch (see
    # tests/test_ci_skip.py), so these conditions are true.
    assert " ".join(conds["coverage-report"].split()) == (
        "${{ always() && needs.test.result != 'skipped' && "
        "(github.event.action != 'labeled' || "
        "github.event.label.name == 'ci:heavy') }}"
    )


def _eval_cond(cond, event, labels, already_passed="false", action="synchronize"):
    """Evaluate a ci.yml job condition (the subset of expression syntax it uses)."""
    py = " ".join(str(cond).split()).replace("&&", " and ").replace("||", " or ")
    py = re.sub(
        r"contains\(github\.event\.pull_request\.labels\.\*\.name, '([^']+)'\)",
        r"('\1' in L)",
        py,
    )
    py = py.replace("needs.verify_sha.outputs.already_passed", "P")
    py = py.replace("github.event_name", "E")
    py = py.replace("github.event.action", "A").replace("github.event.label.name", "N")
    scope = {"P": already_passed, "E": event, "L": labels, "A": action, "N": "x"}
    return bool(eval(py, scope))


HEAVY_COND = (
    "needs.verify_sha.outputs.already_passed != 'true' && "
    "(github.event_name != 'pull_request' || "
    "contains(github.event.pull_request.labels.*.name, 'ci:heavy'))"
)
LABEL_GUARD = (
    "github.event.action != 'labeled' || github.event.label.name == 'ci:heavy'"
)
LIGHT_RUNS_ON = (
    "${{ github.event.pull_request && "
    "github.event.pull_request.head.repo.full_name != github.repository && "
    "'ubuntu-latest' || 'orchestrator-light' }}"
)


def test_ci_heavy_jobs_run_on_a_pull_request_only_with_the_heavy_label():
    jobs = _ci_wf()["jobs"]
    for name in ("test", "twin"):
        cond = jobs[name]["if"]
        assert cond == HEAVY_COND, name
        assert _eval_cond(cond, "pull_request", []) is False, name
        assert _eval_cond(cond, "pull_request", ["other"]) is False, name
        assert _eval_cond(cond, "pull_request", ["ci:heavy"]) is True, name
        assert _eval_cond(cond, "pull_request", ["ci:heavy"], "true") is False, name
        for event in ("push", "workflow_dispatch", "workflow_call"):
            assert _eval_cond(cond, event, []) is True, (name, event)
            assert _eval_cond(cond, event, [], "true") is False, (name, event)


def test_ci_every_job_but_the_heavy_ones_has_the_unrelated_label_guard():
    for name, job in _ci_wf()["jobs"].items():
        if name in ("test", "twin"):
            continue
        assert LABEL_GUARD in " ".join(str(job.get("if", "")).split()), name
    # The heavy jobs are skipped on an unrelated label because their needs are.
    jobs = _ci_wf()["jobs"]
    assert "lint" in jobs["test"]["needs"] and "verify_sha" in jobs["test"]["needs"]
    assert jobs["twin"]["needs"] == ["verify_sha"]


def test_ci_concurrency_gives_an_unrelated_label_event_its_own_group():
    conc = _ci_wf()["concurrency"]
    assert (
        "${{ github.event.action == 'labeled' && github.event.label.name != "
        "'ci:heavy' && github.run_id || '' }}" in conc["group"]
    )
    assert conc["cancel-in-progress"] == "${{ github.event_name == 'pull_request' }}"


def test_ci_pull_request_types_include_labeled_without_paths():
    pr = _on_of(CI)["pull_request"]
    assert pr["types"] == ["opened", "synchronize", "reopened", "labeled"]
    assert pr["branches"] == ["main"]
    assert "paths" not in pr and "paths-ignore" not in pr


def test_heavy_label_is_the_only_label_and_only_two_workflows_have_labeled():
    labeled = set()
    for path in ALL_WORKFLOWS:
        text = path.read_text()
        names = set(re.findall(r"label\.name\s*[!=]=\s*'([^']+)'", text))
        names |= set(re.findall(r"labels\.\*\.name, '([^']+)'", text))
        assert names <= {"ci:heavy"}, path.name
        assert "unlabeled" not in text, path.name
        pr = _on_of(path).get("pull_request") or {}
        if "labeled" in (pr.get("types") or []):
            labeled.add(path.name)
    assert labeled == {"ci.yml", "dashboard-e2e.yml"}


def test_ems_ng_ci_never_runs_its_heavy_jobs_on_a_pull_request():
    assert "labeled" not in (_on_of(WORKFLOW)["pull_request"].get("types") or [])
    jobs = _load()["jobs"]
    for name in ("targeted", "twin", "heavy", "install"):
        cond = " ".join(str(jobs[name].get("if", "")).split())
        assert "github.event_name != 'pull_request'" in cond or (
            "github.event_name == 'push'" in cond
        ), name
        assert "label" not in cond, name


LIGHT_WORKFLOW_JOBS = (
    ("ci.yml", "lint"),
    ("ems-ng-ci.yml", "impact"),
    ("nightly.yml", "nightly-gate"),
)


def test_three_light_jobs_use_the_light_tier_and_need_no_docker():
    names = {"lint": "Lint", "impact": "Impact", "nightly-gate": "Nightly gate"}
    for file, job_id in LIGHT_WORKFLOW_JOBS:
        job = yaml.safe_load((WORKFLOW.parent / file).read_text())["jobs"][job_id]
        assert job["runs-on"] == LIGHT_RUNS_ON, (file, job_id)
        assert job["name"] == names[job_id]
        assert "container" not in job and "services" not in job, (file, job_id)
        assert "docker" not in yaml.safe_dump(job["steps"]).lower(), (file, job_id)
