"""Case table of the actuation matrix (pure, no HA, invented values only).

Every cell is ``mode x permit x safety x device`` with the expected outcome of
the device's write path: its status, its blocker code and the number of service
calls it may make. The expectations are spelled out here from the rules, not read
back from the code under test.

``safety`` is the device's own safety fact: a boiler or airco that lacks the
target-temperature capability, or a charger whose dispatch is owned by someone
else (the only safety input the EV write path takes).
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import product

MODES: tuple[str, ...] = ("off", "trial", "active")
PERMITS: tuple[bool, ...] = (True, False)
SAFETIES: tuple[bool, ...] = (True, False)
DEVICES: tuple[str, ...] = ("boiler", "airco", "ev")


@dataclass(frozen=True)
class Cell:
    device: str
    mode: str
    permit: bool
    safe: bool
    status: str
    detail: str | None
    calls: int

    @property
    def id(self) -> str:
        permit = "permit" if self.permit else "nopermit"
        safe = "safe" if self.safe else "unsafe"
        return f"{self.device}-{self.mode}-{permit}-{safe}"


def expected(device: str, mode: str, permit: bool, safe: bool) -> Cell:
    """The expected outcome of one cell; the first matching rule wins."""
    if device == "ev":
        # The shared permission checks mode first, then the permit, then safety.
        if mode == "off":
            outcome = ("skipped", "mode_off", 0)
        elif mode == "trial":
            outcome = ("skipped", "mode_trial", 0)
        elif not permit:
            outcome = ("skipped", "not_permitted", 0)
        elif not safe:
            outcome = ("skipped", "foreign_dispatch", 0)
        else:
            outcome = ("written", None, 1)
    else:
        # Boiler and airco close on the permit first, then the mode.
        if not permit:
            outcome = ("skipped", "gate_closed", 0)
        elif mode != "active":
            outcome = ("skipped", "mode_not_active", 0)
        elif not safe:
            status = "skipped" if device == "boiler" else "invalid"
            outcome = (status, "capability_not_available", 0)
        else:
            outcome = ("written", None, 1)
    return Cell(device, mode, permit, safe, *outcome)


CELLS: tuple[Cell, ...] = tuple(
    expected(d, m, p, s) for d, m, p, s in product(DEVICES, MODES, PERMITS, SAFETIES)
)
