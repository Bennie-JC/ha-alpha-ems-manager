"""The regime label follows the law (``netting_ends``), not ``tariff_rules_from``.

With the override set later than 2027-01-01 every day from 2027-01-01 is
``post_netting_2027``, also the gap days before the override date, and every
reader of the label agrees. The gap days are priced without netting credit.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.diagnostics import _tariff_gate_block
from custom_components.alpha_ems_manager.ems.insight.day_history import (
    _calendar_regime,
)
from custom_components.alpha_ems_manager.ems.tariffs import (
    gate,
    options_from_mapping,
    prices_for_quarters,
)
from custom_components.alpha_ems_manager.ems.tariffs.from_options import (
    _UNSET_EXPORT_ADJUSTMENT_EUR_KWH,
    _UNSET_PURCHASE_MARGIN_EUR_KWH,
)
from custom_components.alpha_ems_manager.ems.tariffs.model import (
    TariffRules,
    quarter_prices,
)
from custom_components.alpha_ems_manager.ems.tariffs.rules import DUTCH_RULES
from custom_components.alpha_ems_manager.ems_runtime import missed

AMS = ZoneInfo("Europe/Amsterdam")
OVERRIDE = date(2027, 3, 1)
FEE = 0.02
TAX = 0.10

TABLE = [
    (date(2026, 12, 31), "netting_2026"),
    (date(2027, 1, 1), "post_netting_2027"),
    (date(2027, 2, 28), "post_netting_2027"),  # gap day before the override
    (date(2027, 3, 1), "post_netting_2027"),
]


def _options():
    return options_from_mapping(
        {
            "tariff_rules_from": OVERRIDE.isoformat(),
            "energy_tax_eur_kwh": TAX,
            "feed_in_fee_eur_kwh": FEE,
        }
    )


def test_override_is_really_later_than_the_law() -> None:
    opts = _options()
    assert opts.rules_from == OVERRIDE
    assert opts.rules_from > DUTCH_RULES.netting_ends


@pytest.mark.parametrize(("day", "expected"), TABLE)
def test_gate_readers(day: date, expected: str) -> None:
    assert gate.regime_of(day) == expected
    assert gate._regime(day, DUTCH_RULES) == expected


@pytest.mark.parametrize(("day", "expected"), TABLE)
def test_day_history_calendar_regime(day: date, expected: str) -> None:
    assert _calendar_regime(day) == expected


@pytest.mark.parametrize(("day", "expected"), TABLE)
def test_diagnostics_regime_today(day: date, expected: str) -> None:
    block = _tariff_gate_block(SimpleNamespace(), day)
    assert block["regime_today"] == expected


@pytest.mark.parametrize(("day", "expected"), TABLE)
def test_missed_regime_of(day: date, expected: str) -> None:
    assert missed.regime_of(day) == expected


def _prices(day: date) -> tuple[float, float]:
    start = datetime(day.year, day.month, day.day, 12, tzinfo=AMS).astimezone(UTC)
    imp, exp = prices_for_quarters([0.10], [start], _options(), AMS)
    return imp[0], exp[0]


def test_gap_day_is_not_netted_and_last_netted_day_is() -> None:
    def rules(netting: bool, fee: float = 0.0) -> TariffRules:
        return TariffRules(
            energy_tax=TAX,
            purchase_margin=_UNSET_PURCHASE_MARGIN_EUR_KWH,
            export_adjustment=_UNSET_EXPORT_ADJUSTMENT_EUR_KWH,
            netting=netting,
            feed_in_fee=fee,
        )

    imp_net, exp_net = _prices(date(2026, 12, 31))
    imp_gap, exp_gap = _prices(date(2027, 2, 28))
    netted = quarter_prices([0.10], rules(True))
    # Last netted day: export credit equals the import price.
    assert (imp_net, exp_net) == pytest.approx((netted[0][0], netted[1][0]))
    assert exp_net == pytest.approx(imp_net)
    # Gap day: not netted, so the export price is below the import price.
    not_netted = quarter_prices([0.10], rules(False))
    assert exp_gap < imp_gap
    assert (imp_gap, exp_gap) == pytest.approx((not_netted[0][0], not_netted[1][0]))


def test_override_day_is_not_netted_and_carries_the_feed_in_fee() -> None:
    _, exp_override = _prices(OVERRIDE)
    _, exp_gap = _prices(date(2027, 2, 28))
    # FINDING (pinned, not changed here): the gap day is priced without the
    # feed-in fee, the override day with it (``segment`` in from_options.py
    # only builds the fee rules for ``local >= rules_from``).
    assert exp_gap - exp_override == pytest.approx(FEE)
