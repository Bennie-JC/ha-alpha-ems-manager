"""Boot a real Home Assistant with the integration and a synthetic config entry.

``python -m scripts.dashboard_e2e.boot [--ha-version X] [--workdir D]``

Steps: create a venv with the pinned ``homeassistant`` (never in the repo), seed a
temp config dir (synthetic sources and entry, working-tree integration), start
``hass`` on a free port, create the onboarding owner, finish onboarding, write an
access token to the temp dir, wait until the entry is loaded (and, with
``--expect-dashboard``, until that dashboard is registered). One JSON status line
per step; non-zero exit on failure. The browser part lives elsewhere.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
from datetime import UTC, datetime
from pathlib import Path

from scripts.dashboard_e2e import RELEASE_CHECK_HA_VERSION, seed, token

REPO_ROOT = Path(__file__).resolve().parents[2]
LOAD_TIMEOUT_S = 300
#: url_path of the managed dashboard; a test pins it to
#: ``ems_runtime/dashboard_sync.DASHBOARD_URL_PATH`` (importing that needs HA).
DASHBOARD_URL_PATH = "alpha-ems"
FAILED_STATES = frozenset({"setup_error", "migration_error", "failed_unload"})


def status(**fields) -> None:
    print(json.dumps(fields, sort_keys=True), flush=True)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m scripts.dashboard_e2e.boot",
        description="Boot a real Home Assistant with the integration.",
    )
    parser.add_argument("--ha-version", default=RELEASE_CHECK_HA_VERSION)
    parser.add_argument(
        "--workdir",
        type=Path,
        default=None,
        help="Temp dir outside the repo (default: $AGENT_DISK_TMPDIR or system temp).",
    )
    parser.add_argument(
        "--python",
        default=sys.executable,
        help="Interpreter for the venv (HA 2026.12 needs Python >= 3.14.2).",
    )
    parser.add_argument("--timeout", type=int, default=LOAD_TIMEOUT_S)
    parser.add_argument(
        "--scenario",
        choices=("blocked", "confirmed", *seed.WRITE_SCENARIOS),
        default="blocked",
        help=(
            "Seed variant: an unconfirmed supplier (blocked), confirmed, or the "
            "active-control write scenario (simulated inverter only)."
        ),
    )
    parser.add_argument(
        "--expect-dashboard",
        nargs="?",
        const=DASHBOARD_URL_PATH,
        default=None,
        metavar="URL_PATH",
        help="Also wait until this dashboard url_path is registered "
        f"(no value: the managed dashboard, {DASHBOARD_URL_PATH!r}).",
    )
    parser.add_argument(
        "--keep-running",
        action="store_true",
        help="Leave HA running after the checks (prints its pid).",
    )
    return parser


def inside_repo(path: Path) -> bool:
    resolved = path.resolve()
    return resolved == REPO_ROOT or REPO_ROOT in resolved.parents


def resolve_workdir(workdir: Path | None) -> Path:
    """A workdir outside the repo tree; raise ``ValueError`` for one inside."""
    if workdir is None:
        base = os.environ.get("AGENT_DISK_TMPDIR") or tempfile.gettempdir()
        workdir = Path(tempfile.mkdtemp(prefix="dashboard-e2e-", dir=base))
    workdir = workdir.resolve()
    if inside_repo(workdir):
        raise ValueError(f"--workdir {workdir} is inside the repository tree")
    workdir.mkdir(parents=True, exist_ok=True)
    return workdir


def paths(workdir: Path, ha_version: str) -> dict[str, Path]:
    return {
        "config": workdir / "config",
        "venv": workdir / f"venv-{ha_version}",
        "token": token.token_path(workdir),
    }


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


_COMPONENT_IMPORT = re.compile(r"from homeassistant\.components\.(\w+)")


def _imported_components(components_dir: Path, name: str) -> list[str]:
    """Components an integration's own modules import (often not in its manifest)."""
    found: set[str] = set()
    for path in (components_dir / name).glob("*.py"):
        found.update(_COMPONENT_IMPORT.findall(path.read_text()))
    found.discard(name)
    return sorted(found)


def _requirements_of(
    components_dir: Path, names: list[str], *, follow_imports: bool = False
) -> list[str]:
    """Requirements of ``names`` and of everything they depend on.

    With ``follow_imports`` the components an integration imports count as well:
    the manifest of ``google_translate`` does not list ``tts``, yet its config flow
    imports it.
    """
    todo = list(names)
    seen: set[str] = set()
    requirements: set[str] = set()
    while todo:
        name = todo.pop()
        manifest = components_dir / name / "manifest.json"
        if name in seen or not manifest.exists():
            continue
        seen.add(name)
        data = json.loads(manifest.read_text())
        requirements.update(data.get("requirements", []))
        todo += data.get("dependencies", []) + data.get("after_dependencies", [])
        if follow_imports:
            todo += _imported_components(components_dir, name)
    return sorted(requirements)


def base_component_requirements(components_dir: Path) -> list[str]:
    """Requirements of the components ``helpers/service.py`` imports eagerly.

    ``get_services`` (needed by the frontend before any view renders) imports a
    fixed set of base components, e.g. ``ai_task`` -> ``conversation`` ->
    ``hassil``. A plain ``pip install homeassistant`` lacks their requirements, so
    the frontend hangs on "Loading data". Read from the installed version's own
    files, so the pins follow ``--ha-version``.
    """
    source = (components_dir.parent / "helpers" / "service.py").read_text()
    found = re.search(r"def _base_components.*?import \((.*?)\)", source, re.S)
    if found is None:
        return []
    names = re.sub(r"#[^\n]*", "", found.group(1)).split(",")
    return _requirements_of(components_dir, [n.strip() for n in names if n.strip()])


def onboarding_component_requirements(components_dir: Path) -> list[str]:
    """Requirements of the integrations the core-config onboarding step sets up.

    Finishing onboarding starts config flows for a few default integrations
    (``google_translate``, ``met``, ...). Their flow imports a dependency (``tts``
    -> ``mutagen``) before Home Assistant has installed its requirement, and the
    step answers 500 on the older core of the core-update scenario. Installing the
    requirements up front removes that race. Read from the installed version.
    """
    source = (components_dir / "onboarding" / "views.py").read_text()
    found = re.search(r"onboard_integrations = \[(.*?)\]", source, re.S)
    if found is None:
        return []
    names = re.findall(r'"([a-z0-9_]+)"', found.group(1))
    return _requirements_of(components_dir, names, follow_imports=True)


def pycares_constraint(aiodns_version: str | None) -> str | None:
    """The ``pycares`` pin an old ``aiodns`` needs, or ``None``.

    ``aiodns`` before 3.5 reads ``pycares.ares_query_a_result``, which ``pycares`` 5
    dropped, and its requirement has no upper bound: a fresh venv of a 2025 core
    gets the newest ``pycares`` and aiohttp fails to import.
    """
    if aiodns_version is None:
        return None
    parts = aiodns_version.split(".")
    try:
        old = (int(parts[0]), int(parts[1])) < (3, 5)
    except (ValueError, IndexError):
        return None
    return "pycares<5" if old else None


def pycares_pin(exe: Path) -> str | None:
    """Ask the venv which ``aiodns`` it got and return the pin it needs."""
    probe = subprocess.run(
        [
            str(exe),
            "-c",
            "import importlib.metadata as m; print(m.version('aiodns'))",
        ],
        capture_output=True,
        text=True,
    )
    version = probe.stdout.strip() if probe.returncode == 0 else None
    return pycares_constraint(version)


def ensure_venv(venv_dir: Path, python: str, ha_version: str) -> Path:
    """Create the venv and install the pinned Home Assistant (cached per version)."""
    exe = venv_dir / "bin" / "python"
    marker = venv_dir / ".ha-installed"
    if not marker.exists():
        subprocess.run([python, "-m", "venv", str(venv_dir)], check=True)
        subprocess.run(
            [str(exe), "-m", "pip", "install", "-q", f"homeassistant=={ha_version}"],
            check=True,
        )
        package = subprocess.run(
            [str(exe), "-c", "import homeassistant; print(homeassistant.__file__)"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        components = Path(package).parent / "components"
        extra = sorted(
            {
                *base_component_requirements(components),
                *onboarding_component_requirements(components),
            }
        )
        if extra:
            subprocess.run([str(exe), "-m", "pip", "install", "-q", *extra], check=True)
        pin = pycares_pin(exe)
        if pin:
            subprocess.run([str(exe), "-m", "pip", "install", "-q", pin], check=True)
        marker.write_text(ha_version)
    return exe


def wait_ready(base_url: str, proc: subprocess.Popen, deadline: float) -> None:
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"hass exited early with code {proc.returncode}")
        try:
            token._request(base_url + "/api/onboarding")
            return
        except urllib.error.HTTPError as err:
            # Once every onboarding step is done (a restart of a used config dir)
            # Home Assistant drops the onboarding views and answers 404: it is up.
            if err.code < 500:
                return
            time.sleep(1)
        except OSError:
            time.sleep(1)
    raise TimeoutError("Home Assistant did not answer in time")


def entry_state(base_url: str, access: str) -> str | None:
    """State of the integration's config entry; None while HA is not answering."""
    try:
        entries = token.api_get(base_url, access, "/api/config/config_entries/entry")
    except OSError:  # HA may restart itself while it settles
        return None
    for entry in entries:
        if entry["domain"] == seed.DOMAIN:
            return entry["state"]
    return "missing"


def dashboards(config_dir: Path) -> list[str]:
    """url_paths of the storage-mode dashboards HA has registered."""
    store = config_dir / ".storage" / "lovelace_dashboards"
    if not store.exists():
        return []
    items = json.loads(store.read_text()).get("data", {}).get("items", [])
    return [item.get("url_path", "") for item in items]


def run(args: argparse.Namespace) -> int:
    try:
        workdir = resolve_workdir(args.workdir)
    except ValueError as err:
        status(step="workdir", ok=False, error=str(err))
        return 2
    where = paths(workdir, args.ha_version)
    status(step="paths", ok=True, workdir=str(workdir), ha_version=args.ha_version)
    exe = ensure_venv(where["venv"], args.python, args.ha_version)
    status(step="venv", ok=True)
    port = free_port()
    # A fresh config dir per boot, so a second scenario never inherits storage.
    shutil.rmtree(where["config"], ignore_errors=True)
    if args.scenario == seed.MID_QUARTER_SCENARIO:
        # The takeover must land more than the admission lookback into a quarter.
        wait_s = seed.mid_quarter_wait_seconds(datetime.now(UTC))
        status(step="mid_quarter_wait", ok=True, seconds=round(wait_s, 1))
        time.sleep(wait_s)
    seed.seed_config_dir(
        where["config"],
        port,
        args.scenario,
        charge_ahead=args.scenario == seed.WRITE_SCENARIO,
    )
    status(step="seed", ok=True, port=port, integration=str(seed.INTEGRATION_SOURCE))
    base_url = f"http://127.0.0.1:{port}"
    log = (workdir / "hass.out").open("w")
    proc = subprocess.Popen(
        [str(exe), "-m", "homeassistant", "-c", str(where["config"])],
        # cwd is the temp dir: ``python -m`` puts the cwd on sys.path, and the repo
        # root would shadow the copied integration with the working tree itself.
        cwd=workdir,
        # The write-target markers reach only this Home Assistant process.
        env={**os.environ, **seed.e2e_environment(args.scenario)},
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    deadline = time.monotonic() + args.timeout
    try:
        wait_ready(base_url, proc, deadline)
        status(step="http", ok=True)
        access = token.create_owner(base_url, "e2e-" + os.urandom(8).hex())
        token.write_token(workdir, access)
        token.finish_onboarding(base_url, access)
        status(step="token", ok=True, token_file=str(where["token"]))
        while (state := entry_state(base_url, access)) != "loaded":
            if (
                state in FAILED_STATES
                or time.monotonic() > deadline
                or proc.poll() is not None
            ):
                status(
                    step="entry",
                    ok=False,
                    loaded=False,
                    state=state,
                    log=str(workdir / "home-assistant.log"),
                )
                return 1
            time.sleep(2)
        status(step="entry", ok=True, loaded=True)
        if args.expect_dashboard:
            # The dashboard sync runs as a background task after the entry loads.
            while (
                not (found := args.expect_dashboard in dashboards(where["config"]))
                and time.monotonic() < deadline
                and proc.poll() is None
            ):
                time.sleep(2)
            status(step="dashboard", ok=found, url_path=args.expect_dashboard)
            if not found:
                return 1
        status(step="done", ok=True, loaded=True, base_url=base_url, pid=proc.pid)
        return 0
    except Exception as err:  # report, never hide
        status(step="error", ok=False, error=f"{type(err).__name__}: {err}")
        return 1
    finally:
        if not args.keep_running:
            proc.terminate()
            try:
                proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                proc.kill()
        log.close()


def main(argv: list[str] | None = None) -> int:
    return run(build_parser().parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
