"""Baseline strategies without foresight."""

from __future__ import annotations

from ..simulator import Context, Info, State
from .base import Strategy


class NoBattery(Strategy):
    name = "no_battery"
    uses_battery = False

    def decide(self, state: State, info: Info) -> float:
        return 0.0


class SelfConsumption(Strategy):
    """AlphaESS default: charge from PV surplus, discharge to cover load.

    Never charges from the grid and never exports battery energy: the request is
    bounded by the instantaneous surplus / deficit of the household.
    """

    name = "self_consumption"

    def __init__(self) -> None:
        self._standby_kw = 0.0

    def reset(self, ctx: Context) -> None:
        self._standby_kw = ctx.battery.standby_kw

    def decide(self, state: State, info: Info) -> float:
        # info.load_kw / info.pv_kw are the live meter readings (nowcast).
        return info.pv_kw - info.load_kw - self._standby_kw
