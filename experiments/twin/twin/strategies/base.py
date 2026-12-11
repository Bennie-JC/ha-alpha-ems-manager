"""Strategy interface: ``decide(state, info_known_at_t) -> battery_kw``."""

from __future__ import annotations

from abc import ABC, abstractmethod

from ..simulator import Context, Info, State


class Strategy(ABC):
    """A battery control strategy.

    ``decide`` returns the AC battery setpoint in kW for the coming 15-min interval:
    positive = charge (power taken from the AC bus), negative = discharge. A single
    signed value means charge and discharge can never be simultaneous. The simulator
    clips the request to the physical limits.

    Strategies must only use what ``info`` exposes (information known at decision
    time). Oracle strategies (perfect foresight) deliberately get the full frame in
    their constructor and are documented as such.
    """

    name: str = "strategy"
    uses_battery: bool = True  # False: no battery installed (no standby load either)

    def reset(self, ctx: Context) -> None:  # noqa: B027 - optional hook
        """Called once before a run."""

    @abstractmethod
    def decide(self, state: State, info: Info) -> float: ...
