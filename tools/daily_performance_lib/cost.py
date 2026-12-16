"""Window cost under the contract model (2026 netting, 2027 onward none)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Any

from .bootstrap import import_integration


def _z(values: Sequence[float | None]) -> list[float]:
    return [0.0 if v is None else float(v) for v in values]


def quarter_cash(
    imp: Sequence[float | None],
    exp: Sequence[float | None],
    pi: Sequence[float | None],
    pe: Sequence[float | None],
) -> list[float]:
    """Cash cost per quarter, ``import x price - export x price`` (no netting)."""
    return [
        i * a - e * b
        for i, e, a, b in zip(_z(imp), _z(exp), _z(pi), _z(pe), strict=True)
    ]


def window_cost(
    imp: Sequence[float | None],
    exp: Sequence[float | None],
    pi: Sequence[float | None],
    pe: Sequence[float | None],
    local_dates: Sequence[date],
) -> dict[str, Any]:
    """Cost of the window; netting credit only for quarters before its end date."""
    rules = import_integration("ems.tariffs.rules")
    netting = import_integration("ems.comparison.netting")
    cash = sum(quarter_cash(imp, exp, pi, pe))
    active = [i for i, d in enumerate(local_dates) if rules.netting_active_at(d)]
    credit = 0.0
    if active:
        credit = netting.netting_credit(
            [local_dates[i].year for i in active],
            [_z(imp)[i] for i in active],
            [_z(exp)[i] for i in active],
            [_z(pi)[i] for i in active],
            [_z(pe)[i] for i in active],
        )
    return {
        "cash_eur": cash,
        "netting_credit_eur": credit,
        "total_eur": cash - credit,
        "netting_active": bool(active),
    }


def baseline_flows(
    load: Sequence[float | None],
    pv: Sequence[float | None],
    imp: Sequence[float | None],
    exp: Sequence[float | None],
    charge: Sequence[float | None],
    discharge: Sequence[float | None],
    flags: list[str],
) -> tuple[list[float], list[float]]:
    """Grid import and export per quarter without the battery.

    Net grid flow = house load - PV. Without load or PV statistics the net
    flow is rebuilt from the balance (import - export + discharge - charge)
    and flagged ``baseline_from_balance``.
    """
    if all(v is not None for v in load) and all(v is not None for v in pv):
        net = [float(a) - float(b) for a, b in zip(load, pv, strict=True)]
    else:
        flags.append("baseline_from_balance")
        net = [
            i - e + d - c
            for i, e, c, d in zip(
                _z(imp), _z(exp), _z(charge), _z(discharge), strict=True
            )
        ]
    return [max(0.0, x) for x in net], [max(0.0, -x) for x in net]
