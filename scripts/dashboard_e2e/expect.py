"""What each seeded scenario must show in the browser (pure, no browser needed).

Strings come from the integration's own title tables and translation files, so a
wording change follows automatically instead of drifting from a copied literal.
"""

from __future__ import annotations

import importlib.util
import re
from typing import Any

from scripts.dashboard_e2e import seed
from tests.fixtures import beta58_seed as fixture

SCENARIOS = ("blocked", "confirmed")
#: The write scenario has no browser pass: it asserts the recorded EMS write on
#: the simulated inverter (see ``write_problems``).
WRITE_SCENARIO = seed.WRITE_SCENARIO
MID_QUARTER_SCENARIO = seed.MID_QUARTER_SCENARIO
WRITE_SCENARIOS = seed.WRITE_SCENARIOS
SIM_POWER_ENTITY = "number.sim_inverter_dispatch_power"
SIM_ENABLE_ENTITY = "switch.sim_inverter_dispatch_enable"
#: Planner limit of the seed (``battery_max_charge_kw``) in kW.
MAX_CHARGE_KW = fixture.BETA58_OPTIONS_FIXTURE["battery_max_charge_kw"]
BLOCKED_STATE = "blocked_unconfirmed_tariffs"
#: The decision card renders the benefit as ``12.34 EUR`` (generator template).
BENEFIT_PATTERN = r"-?\d+\.\d{2}\s*EUR"

#: Entity ids of the checked sensors (entry title ``Test EMS`` + translated name).
PRICE_ENTITIES = ("sensor.test_ems_import_price", "sensor.test_ems_export_price")
SOC_ENTITY = "sensor.test_ems_battery_soc"
UNREADABLE_STATES = ("unknown", "unavailable")
#: The sensors show all-in prices (tax, VAT and fees on top of the seeded market
#: price), so the range is the seeded market range widened by this margin.
PRICE_MARGIN_EUR_KWH = 0.30
#: Benefit in ``confirmed`` must exceed this (a rounding tolerance) and stay
#: below ``BENEFIT_MAX_EUR`` (a sanity bound for one planning horizon).
BENEFIT_TOLERANCE_EUR = 0.005
BENEFIT_MAX_EUR = 100.0

_TITLES_FILE = seed.INTEGRATION_SOURCE / "dashboard" / "titles.py"


def _load_titles() -> dict[str, dict[str, str]]:
    """Load ``titles.py`` by path: importing the package would need Home Assistant."""
    spec = importlib.util.spec_from_file_location("e2e_dashboard_titles", _TITLES_FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.TITLES


def state_problems(scenario: str, states: list[dict]) -> list[str]:
    """Check the raw state ``blocked_unconfirmed_tariffs`` in HA's state machine.

    The dashboard never prints that state: it only shows the notice card when a
    sensor holds it. So the state is read from the API, and the notice in the DOM
    proves the card condition on it fired.
    """
    held = any(item.get("state") == BLOCKED_STATE for item in states)
    if scenario == "blocked" and not held:
        return [f"missing state: {BLOCKED_STATE}"]
    if scenario != "blocked" and held:
        return [f"unexpected state: {BLOCKED_STATE}"]
    return []


def seeded_price_range() -> tuple[float, float]:
    """Lowest and highest sensor price allowed, derived from the seeded shape."""
    market = [seed.synthetic_price(q / 4) for q in range(96)]
    return min(market) - PRICE_MARGIN_EUR_KWH, max(market) + PRICE_MARGIN_EUR_KWH


def _number(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def value_problems(scenario: str, states: list[dict]) -> list[str]:
    """Check sensor VALUES: readable, prices in the seeded range, SoC, benefit."""
    if scenario not in SCENARIOS:
        raise ValueError(f"unknown scenario {scenario!r}")
    by_id = {item.get("entity_id"): item for item in states}
    low, high = seeded_price_range()
    reserve = float(fixture.BETA58_OPTIONS_FIXTURE["battery_min_soc_percent"])
    problems: list[str] = []
    for entity_id in (*PRICE_ENTITIES, SOC_ENTITY):
        item = by_id.get(entity_id)
        if item is None:
            problems.append(f"missing sensor: {entity_id}")
            continue
        raw = item.get("state")
        if raw in UNREADABLE_STATES:
            problems.append(f"unreadable sensor: {entity_id} is {raw}")
            continue
        number = _number(raw)
        if number is None:
            problems.append(f"not numeric: {entity_id} is {raw!r}")
        elif entity_id == SOC_ENTITY:
            if number < reserve:
                problems.append(f"soc below reserve: {number} < {reserve}")
        elif not low <= number <= high:
            problems.append(
                f"price out of range: {entity_id} {number} not in {low:.3f}..{high:.3f}"
            )
    if scenario == "confirmed":
        entity = explanation_entity(states)
        if entity is not None and entity.get("state") in UNREADABLE_STATES:
            problems.append(f"unreadable sensor: {entity['entity_id']}")
        benefit = benefit_eur(states)
        if benefit is None:
            problems.append("benefit_eur is not a number")
        elif not BENEFIT_TOLERANCE_EUR < benefit < BENEFIT_MAX_EUR:
            problems.append(f"benefit_eur out of range: {benefit}")
    return problems


def view_title(key: str, language: str) -> str:
    """A dashboard title from the integration's own table."""
    return _load_titles()[language][key]


def explanation_entity(states: list[dict]) -> dict | None:
    """The decision explanation sensor (the one carrying ``benefit_eur``)."""
    for item in states:
        if str(item.get("entity_id", "")).startswith("sensor.") and (
            "benefit_eur" in (item.get("attributes") or {})
        ):
            return item
    return None


def gate_reasons(states: list[dict]) -> list[str]:
    """The tariff gate's block reasons on the explanation sensor (empty: none)."""
    entity = explanation_entity(states)
    reasons = None if entity is None else entity["attributes"].get("gate_reasons")
    return sorted(str(r) for r in reasons) if isinstance(reasons, list) else []


def benefit_eur(states: list[dict]) -> float | None:
    """The explanation's euro benefit when it is a number, else ``None``."""
    entity = explanation_entity(states)
    value = None if entity is None else entity["attributes"].get("benefit_eur")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def recorded_writes(states: list[dict], entity_id: str) -> list:
    """The values the simulated entity recorded (its ``writes`` attribute)."""
    for item in states:
        if item.get("entity_id") == entity_id:
            writes = (item.get("attributes") or {}).get("writes")
            return list(writes) if isinstance(writes, list) else []
    return []


def write_problems(states: list[dict]) -> list[str]:
    """What is wrong with the EMS charge write on the simulated inverter.

    The Dispatch power is signed and negative charges, so a charge setpoint is a
    recorded value in ``-MAX_CHARGE_KW .. 0`` (exclusive of zero), sent together
    with an armed enable. A zero setpoint (the EMS's floor hold) may precede it.
    """
    problems = []
    powers = recorded_writes(states, SIM_POWER_ENTITY)
    if not powers:
        problems.append(f"no write recorded on {SIM_POWER_ENTITY}")

    def is_charge(value: Any) -> bool:
        return (
            not isinstance(value, bool)
            and isinstance(value, (int, float))
            and -MAX_CHARGE_KW <= value < 0
        )

    def is_hold(value: Any) -> bool:
        return not isinstance(value, bool) and value == 0

    # The EMS writes its floor hold (a zero setpoint at the floor cutoff) before the
    # charge starts, so a zero is fine next to a charge; it is never the charge.
    charged = any(is_charge(value) for value in powers)
    for value in powers:
        if is_charge(value) or (charged and is_hold(value)):
            continue
        problems.append(f"{SIM_POWER_ENTITY} recorded {value!r}, not a charge")
    if True not in recorded_writes(states, SIM_ENABLE_ENTITY):
        problems.append(f"{SIM_ENABLE_ENTITY} was never turned on")
    return problems


def plan_reached(scenario: str, states: list[dict]) -> bool:
    """Whether HA reached the state the scenario asserts on.

    ``blocked``: a sensor holds ``blocked_unconfirmed_tariffs`` (the live selector
    chose the LP and refused it on unconfirmed tariffs). ``confirmed``: the
    explanation carries a numeric euro benefit. ``charge_write``: a charge write
    is recorded on the simulated inverter. ``charge_write_mid_quarter``: the same,
    after a takeover more than the admission lookback into the charge quarter.
    """
    if scenario == "blocked":
        return not state_problems(scenario, states)
    if scenario == "confirmed":
        return benefit_eur(states) is not None and not state_problems(scenario, states)
    if scenario in WRITE_SCENARIOS:
        # A charge write, not any write: while the plan recovers the EMS holds the
        # battery with a zero setpoint, which must not end the wait.
        return not write_problems(states)
    raise ValueError(f"unknown scenario {scenario!r}")


def normalize(text: str) -> str:
    """Collapse whitespace, so a rendered paragraph matches its source sentence."""
    return re.sub(r"\s+", " ", text).strip()


def _plain(text: str) -> str:
    """Markdown source to the text the browser shows (bold markers removed)."""
    return normalize(text.replace("**", ""))


def expectations(scenario: str, language: str) -> dict[str, list[tuple[str, ...]]]:
    """``present`` (each tuple: regexes, any one must match) and ``absent`` regexes."""
    if scenario not in SCENARIOS:
        raise ValueError(f"unknown scenario {scenario!r}")
    titles = _load_titles()[language]
    if scenario == "blocked":
        notice = _plain(titles["plan_blocked_warning"]).split(". ")[0]
        return {
            "present": [
                (re.escape(titles["card_plan_blocked"]),),
                (re.escape(notice),),
            ],
            "absent": [],
        }
    return {
        "present": [
            (re.escape(titles["card_plan_decision"]),),
            (re.escape(titles["plan_label_benefit"]) + r".{0,20}?" + BENEFIT_PATTERN,),
        ],
        "absent": [re.escape(titles["card_plan_blocked"])],
    }


def missing(
    scenario: str,
    language: str,
    page_text: str,
    states: list[dict] | None = None,
) -> list[str]:
    """Readable list of failed expectations against the text of the pages."""
    text = normalize(page_text)
    wanted = expectations(scenario, language)
    problems = [
        "missing: " + " | ".join(alts)
        for alts in wanted["present"]
        if not any(re.search(p, text, re.I | re.S) for p in alts)
    ]
    problems += [
        f"unexpected: {p}" for p in wanted["absent"] if re.search(p, text, re.I)
    ]
    if states is not None:
        problems += state_problems(scenario, states)
    return problems
