"""Boot a real Home Assistant, stop the process fully, start it again.

Built on ``scripts.dashboard_e2e`` (venv, seed, token, entry polling): the same
config directory is reused for the second start, so stored state survives.
"""

from __future__ import annotations

import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from scripts.dashboard_e2e import boot, seed, token

STOP_TIMEOUT_S = 60


@dataclass
class Session:
    """One running hass process on a fixed config dir and port."""

    workdir: Path
    config: Path
    exe: Path
    port: int
    scenario: str
    proc: subprocess.Popen | None = None
    access: str = ""
    boots: int = 0

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> None:
        """Spawn hass on the existing config dir (cwd outside the repo tree)."""
        self.boots += 1
        log = (self.workdir / f"hass-{self.boots}.out").open("w")
        try:
            self.proc = subprocess.Popen(
                [str(self.exe), "-m", "homeassistant", "-c", str(self.config)],
                cwd=self.workdir,
                env={**os.environ, **seed.e2e_environment(self.scenario)},
                stdout=log,
                stderr=subprocess.STDOUT,
            )
        finally:
            log.close()  # the child keeps its own descriptor

    def wait_settled(self, timeout: float) -> str:
        """Wait until the HTTP API answers and the entry is loaded; return state."""
        assert self.proc is not None
        deadline = time.monotonic() + timeout
        boot.wait_ready(self.base_url, self.proc, deadline)
        if not self.access:
            self.access = token.create_owner(
                self.base_url, "restart-" + os.urandom(8).hex()
            )
            token.finish_onboarding(self.base_url, self.access)
        while True:
            state = boot.entry_state(self.base_url, self.access)
            if state == "loaded" or state in boot.FAILED_STATES:
                return state
            if time.monotonic() > deadline or self.proc.poll() is not None:
                return state or "unreachable"
            time.sleep(2)

    def stop(self) -> bool:
        """Terminate the process and wait for it; True when it is gone."""
        proc = self.proc
        if proc is None:
            return True
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=STOP_TIMEOUT_S)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        return proc.poll() is not None


def prepare(
    workdir: Path | None,
    ha_version: str,
    python: str,
    scenario: str,
    emergency_reserve: str = "off",
    charge_ahead: bool = False,
):
    """Create venv and a fresh seeded config dir; return an unstarted Session.

    ``charge_ahead`` seeds the write scenario's charge trough in a future quarter
    (see ``seed.WRITE_CHARGE_LEAD``), so the first boot plans a charge that has not
    opened yet.
    """
    workdir = boot.resolve_workdir(workdir)
    where = boot.paths(workdir, ha_version)
    exe = boot.ensure_venv(where["venv"], python, ha_version)
    port = boot.free_port()
    options = {"charge_ahead": True} if charge_ahead else {}
    seed.seed_config_dir(where["config"], port, scenario, emergency_reserve, **options)
    return Session(workdir, where["config"], exe, port, scenario)
