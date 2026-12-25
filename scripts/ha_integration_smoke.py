"""Start the real integration inside Home Assistant and prove it loads, with no writes.

Runs in-process (never through ``python -m homeassistant``) so the recording stubs
live in the same process as the integration. Steps:

1. Seed a temp config dir: a beta.58-shaped ``(2, 1)`` config entry (disabled, so
   bootstrap does not set it up before the sources exist), the Frank entry it
   references, and the learned-data stores beta.58 wrote.
2. ``homeassistant.bootstrap.async_setup_hass`` with ``skip_pip=True``.
3. Set the invented source sensors, register a recording stub for every service
   the integration can WRITE with, load ``energy``, enable the entry and wait
   until it is ``loaded``.
4. Print one JSON line per check; exit non-zero when any check fails.

The seed comes from ``tests/fixtures/beta58_seed.py`` (standard library only).
Run it with ``PYTHONPATH=<repo root>``. Needs Home Assistant and ``highspy``.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests.fixtures import beta58_seed as seed  # noqa: E402

DOMAIN = "alpha_ems_manager"
LOADED_TIMEOUT_S = 60
#: Lower bound: beta.58 registered 18 entities; later releases only add.
MIN_ENTITIES = 18

#: Every service the package calls to WRITE to a device. A pin test derives this
#: list from the ``hass.services.async_call`` sites, so a new write site cannot be
#: missed. The AlphaESS steps go through ``input_*`` helpers; the rest are literal.
WRITE_SERVICES: tuple[tuple[str, str], ...] = (
    ("input_number", "set_value"),
    ("input_boolean", "turn_on"),
    ("input_boolean", "turn_off"),
    ("input_select", "select_option"),
    ("easee", "set_charger_dynamic_limit"),
    ("easee", "action_command"),
    ("climate", "set_temperature"),
    ("water_heater", "set_temperature"),
)
#: Read-type service calls: tolerated, reported separately, never counted as writes.
READ_SERVICES: tuple[tuple[str, str], ...] = (
    ("weather", "get_forecasts"),
    ("solcast_solar", "query_forecast_data"),
    ("solcast_solar", "diagnostic"),
)

CHECKS: list[dict[str, Any]] = []
#: Monotonic start of the run; ``phase`` prints seconds since then.
_T0 = time.monotonic()

#: The one ERROR the smoke tolerates. The smoke config has no forecast source by
#: design, so the runner's documented skip escalation (``SKIP_ERROR_ROUNDS`` in
#: ``ems_runner._note_skip``) is expected once the drive runs past the 30 s retry.
#: Anchored on the logger and the full message; every other ERROR still fails.
TOLERATED_ERROR_RE = re.compile(
    r" ERROR \(\w+\) \[custom_components\.alpha_ems_manager\.ems_runner\] "
    r"EMS plan round skipped \d+ rounds in a row: no_forecast$"
)


def expected_version() -> tuple[int, int]:
    """Return the config-entry ``(version, minor_version)`` the migration ends on.

    Read from the integration's own constants, never a literal here, so adding a
    migration step cannot leave this smoke pinned to an older minor version. The
    import is lazy because the package needs Home Assistant, which the smoke
    runner has but a bare import of this module may not.
    """
    from custom_components.alpha_ems_manager.const import (
        CONFIG_ENTRY_MINOR_VERSION,
        CONFIG_ENTRY_VERSION,
    )

    return (CONFIG_ENTRY_VERSION, CONFIG_ENTRY_MINOR_VERSION)


def check(name: str, ok: bool, **detail: Any) -> None:
    """Record and print one check as a JSON line."""
    line = {"check": name, "ok": bool(ok), **detail}
    CHECKS.append(line)
    print(json.dumps(line, sort_keys=True), flush=True)


def phase(name: str) -> None:
    """Print one JSON line with the seconds since the start of the run."""
    line = {"phase": name, "t": round(time.monotonic() - _T0, 3)}
    print(json.dumps(line, sort_keys=True), flush=True)


def _write_store(config_dir: Path, key: str, document: dict) -> None:
    storage = config_dir / ".storage"
    storage.mkdir(parents=True, exist_ok=True)
    (storage / key).write_text(json.dumps(document))


def _entry(entry_id: str, domain: str, title: str, **fields: Any) -> dict:
    """A config entry as HA stores it (all fields the loader reads)."""
    return {
        "created_at": "2026-08-01T00:00:00+00:00",
        "data": {},
        "disabled_by": "user",
        "discovery_keys": {},
        "domain": domain,
        "entry_id": entry_id,
        "minor_version": 1,
        "modified_at": "2026-08-01T00:00:00+00:00",
        "options": {},
        "pref_disable_new_entities": False,
        "pref_disable_polling": False,
        "source": "user",
        "subentries": [],
        "title": title,
        "unique_id": None,
        "version": 1,
        **fields,
    }


def seed_config_dir(config_dir: Path) -> str:
    """Write the entries, the stores and the integration; return the entry id."""
    entry_id = uuid.uuid4().hex.upper()[:26]
    frank_id = uuid.uuid4().hex.upper()[:26]
    merged = {**seed.BETA58_OPTIONS_FIXTURE, "frank_entry_id": frank_id}
    entries = [
        _entry(
            entry_id,
            DOMAIN,
            "Test EMS",
            data={k: v for k, v in merged.items() if k in seed.DATA_KEYS},
            options={k: v for k, v in merged.items() if k not in seed.DATA_KEYS},
            version=2,
            minor_version=1,
        ),
        _entry(
            frank_id,
            seed.FRANK_DOMAIN,
            seed.FRANK_TITLE,
            data=dict(seed.FRANK_DATA),
            unique_id=seed.FRANK_UNIQUE_ID,
        ),
    ]
    _write_store(
        config_dir,
        "core.config_entries",
        {
            "version": 1,
            "minor_version": 5,
            "key": "core.config_entries",
            "data": {"entries": entries},
        },
    )
    for key, document in seed.plant_documents(entry_id).items():
        _write_store(config_dir, key, document)
    target = config_dir / "custom_components"
    target.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        ROOT / "custom_components" / DOMAIN,
        target / DOMAIN,
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    (config_dir / "configuration.yaml").write_text(
        "homeassistant:\n  time_zone: " + seed.SEED_TIMEZONE + "\n"
        # The recorder must be in the config for bootstrap to start it (energy and
        # history need it); a bare async_setup_component cannot set it up.
        "recorder:\n"
        # INFO for the integration, so the uploaded log shows what the drive waits on.
        "logger:\n"
        "  default: warning\n"
        "  logs:\n"
        "    custom_components.alpha_ems_manager: info\n"
    )
    return entry_id


def log_problems(log_path: Path) -> tuple[list[str], list[str]]:
    """``(problems, tolerated)``: integration ERROR lines and tracebacks.

    ``tolerated`` holds the lines matching ``TOLERATED_ERROR_RE``; they do not
    fail the check but stay visible in the output.
    """
    if not log_path.exists():
        return ["home-assistant.log is missing"], []
    problems: list[str] = []
    tolerated: list[str] = []
    lines = log_path.read_text(errors="replace").splitlines()
    for index, line in enumerate(lines):
        if "custom_components.alpha_ems_manager" in line and " ERROR " in line:
            if TOLERATED_ERROR_RE.search(line):
                tolerated.append(line[:300])
            else:
                problems.append(line[:300])
        elif line.startswith("Traceback"):
            nearby = "\n".join(lines[index : index + 40])
            if "custom_components/alpha_ems_manager" in nearby:
                problems.append(line + " (integration frames follow)")
    return problems, tolerated


async def run(config_dir: Path) -> None:
    from homeassistant import bootstrap
    from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
    from homeassistant.helpers import entity_registry as er
    from homeassistant.runner import RuntimeConfig

    entry_id = seed_config_dir(config_dir)
    runtime = RuntimeConfig(
        config_dir=str(config_dir),
        skip_pip=True,
        safe_mode=False,
        verbose=False,
        log_rotate_days=None,
        log_file=str(config_dir / "home-assistant.log"),
        log_no_color=True,
        debug=False,
    )
    hass: HomeAssistant | None = await bootstrap.async_setup_hass(runtime)
    check("bootstrap", hass is not None)
    phase("bootstrap_done")
    if hass is None:
        return
    try:
        await _drive(hass, entry_id, config_dir, ServiceCall, SupportsResponse, er)
    finally:
        await hass.async_stop(force=True)


async def _drive(hass, entry_id, config_dir, ServiceCall, SupportsResponse, er) -> None:
    from homeassistant.setup import async_setup_component

    writes: list[dict] = []
    reads: list[dict] = []

    def recorder(into: list[dict], domain: str, service: str):
        async def handler(call: ServiceCall) -> dict | None:
            into.append({"service": f"{domain}.{service}", "data": dict(call.data)})
            return {} if into is reads else None

        return handler

    for domain, service in WRITE_SERVICES:
        hass.services.async_register(domain, service, recorder(writes, domain, service))
    for domain, service in READ_SERVICES:
        hass.services.async_register(
            domain,
            service,
            recorder(reads, domain, service),
            supports_response=SupportsResponse.ONLY,
        )

    for entity_id, state, unit, device_class, state_class in seed.SOURCE_STATES:
        hass.states.async_set(
            entity_id,
            state,
            {
                "unit_of_measurement": unit,
                "device_class": device_class,
                "state_class": state_class,
            },
        )
    check("energy_setup", await async_setup_component(hass, "energy", {}))

    entry = hass.config_entries.async_get_entry(entry_id)
    check("entry_seeded", entry is not None and entry.disabled_by is not None)
    phase("entry_seeded")
    if entry is None:
        return
    check(
        "seeded_version",
        (entry.version, entry.minor_version) == (2, 1),
        version=[entry.version, entry.minor_version],
    )
    await hass.config_entries.async_set_disabled_by(entry_id, None)
    for _ in range(LOADED_TIMEOUT_S * 4):
        if entry.state.value in ("loaded", "setup_error", "migration_error"):
            break
        await asyncio.sleep(0.25)
    phase("entry_state_reached")
    await hass.async_block_till_done()
    phase("block_till_done_after_load")

    state = entry.state.value
    check("entry_loaded", state == "loaded", state=state)
    phase("entry_loaded")
    version = [entry.version, entry.minor_version]
    want = expected_version()
    check(
        "entry_version",
        tuple(version) == want,
        version=version,
        expected=list(want),
    )
    ids = sorted(
        e.entity_id
        for e in er.async_entries_for_config_entry(er.async_get(hass), entry_id)
    )
    check(
        "entity_count",
        len(ids) >= MIN_ENTITIES,
        count=len(ids),
        minimum=MIN_ENTITIES,
    )
    check("write_calls", not writes, count=len(writes), calls=writes)
    check("read_calls_tolerated", True, count=len(reads), calls=reads)
    # Let the integration log everything it is going to before the log is read.
    await hass.async_block_till_done()
    phase("block_till_done_before_log")
    for handler in logging.getLogger().handlers:
        handler.flush()
    phase("log_problems_start")
    problems, tolerated = log_problems(config_dir / "home-assistant.log")
    check(
        "log_errors",
        not problems,
        count=len(problems),
        lines=problems[:5],
        tolerated_errors=tolerated,
    )


def main() -> int:
    import platform

    print(
        json.dumps(
            {"python": sys.version.split()[0], "machine": platform.machine()},
        ),
        flush=True,
    )
    workdir = Path(tempfile.mkdtemp(prefix="ha-integration-smoke-"))
    config_dir = workdir / "config"
    config_dir.mkdir()
    keep = workdir / "home-assistant.log"
    try:
        asyncio.run(run(config_dir))
    except Exception as err:  # report, never hide, a crash of the runner itself
        check("runner", False, error=f"{type(err).__name__}: {err}")
    finally:
        log = config_dir / "home-assistant.log"
        if log.exists():
            shutil.copy(log, Path.cwd() / "home-assistant.log")
            shutil.copy(log, keep)
    failed = [c["check"] for c in CHECKS if not c["ok"]]
    print(json.dumps({"summary": "fail" if failed else "pass", "failed": failed}))
    shutil.rmtree(workdir, ignore_errors=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
