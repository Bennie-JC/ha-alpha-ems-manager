"""The post-restart checks: one pure function per check, each returning a Check.

The functions get canned data (entity states, flow answers, log text), so they
run without Home Assistant. ``scenarios`` collects the data from the real core
after the restart and records every result under its own name in the result JSON.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping

from scripts.dashboard_e2e import boot, expect, seed
from scripts.restart_cycle.result import Check

#: Plan cycles the EMS gets after a restart to resume or recompute its plan and
#: steer the simulated battery. The only definition; docs import it from here.
PLAN_CYCLE_BOUND = 3

CHECK_NAMES = (
    "entities_loaded",
    "flows_render",
    "dashboard_exists",
    "plan_steering",
    "log_clean",
    "repairs_expected",
)

#: Attributes that explain an unknown or unavailable entity.
REASON_ATTRIBUTES = ("unavailable_reason", "reason")
#: Plan statuses that must be gone once the bound has passed.
PLAN_MISSING = frozenset({"lp_missing", "plan_missing"})
PLAN_RECOVERING = frozenset({"lp_recovering", "recovering", "recovery_timeout"})
_PLAN_ATTRIBUTES = ("fallback_reason", "unavailable_reason", "reason")

CUTOFF_ENTITY = f"number.{seed.SIM_OBJECT_PREFIX}dispatch_cutoff_soc"
GUARD_ATTRIBUTE = "reserve_guard"
RESERVE_PERCENT_SUFFIX = "_emergency_reserve_percent"
#: Percentage points a written cutoff may sit under the reserve (rounding).
CUTOFF_TOLERANCE = 0.5

#: Repair issue ids the scenario is expected to leave open (domain issues only).
#: A clean restart leaves none; a scenario that should raise a notice lists it.
EXPECTED_REPAIRS: dict[str, frozenset[str]] = {
    "install": frozenset(),
    "upgrade-beta63": frozenset(),
    "upgrade-beta64": frozenset(),
    "core-update": frozenset(),
    "warm": frozenset(),
    "planned-charge": frozenset(),
}

_LOG_LINE = re.compile(
    r"\b(?:ERROR|WARNING)\b.*?\[custom_components\.alpha_ems_manager(?:\.[\w.]*)?\]"
)


def _attrs(item: Mapping) -> Mapping:
    return item.get("attributes") or {}


def check_entities(states: list[dict], entity_ids: Iterable[str]) -> Check:
    """Every enabled integration entity exists; unknown or unavailable needs a reason.

    ``entity_ids`` holds only enabled registry entries: a disabled one never
    reaches the state machine (``scenarios._registry_entity_ids`` drops it).
    """
    wanted = sorted(set(entity_ids))
    if not wanted:
        return Check("entities_loaded", False, "no integration entities found")
    by_id = {item.get("entity_id"): item for item in states}
    problems = []
    for entity_id in wanted:
        item = by_id.get(entity_id)
        if item is None:
            problems.append(f"{entity_id}: missing from the state machine")
        elif item.get("state") in expect.UNREADABLE_STATES and not any(
            _attrs(item).get(key) for key in REASON_ATTRIBUTES
        ):
            problems.append(f"{entity_id}: {item['state']} without a reason")
    detail = "; ".join(problems) if problems else f"{len(wanted)} entities readable"
    return Check("entities_loaded", not problems, detail)


def _renders(answer: Mapping | None) -> bool:
    return bool(answer) and answer.get("type") in ("form", "menu")


def check_flows(
    options_flow: Mapping | None, config_flow: Mapping | None, *, errors: str = ""
) -> Check:
    """Both flows answered with a form or menu (``None``: the call failed)."""
    problems = []
    for name, answer in (("options", options_flow), ("config", config_flow)):
        if not _renders(answer):
            shown = "no answer" if answer is None else f"type {answer.get('type')!r}"
            problems.append(f"{name} flow did not render: {shown}")
    if errors:
        problems.append(errors)
    return Check(
        "flows_render", not problems, "; ".join(problems) or "options and config flow"
    )


def check_dashboard(url_paths: Iterable[str]) -> Check:
    """The generated dashboard is registered."""
    found = boot.DASHBOARD_URL_PATH in set(url_paths)
    return Check(
        "dashboard_exists",
        found,
        f"dashboard {boot.DASHBOARD_URL_PATH!r} "
        + ("registered" if found else "not registered"),
    )


def _tokens(states: list[dict]) -> set[str]:
    seen = set()
    for item in states:
        seen.add(str(item.get("state")))
        seen.update(str(_attrs(item).get(key)) for key in _PLAN_ATTRIBUTES)
    return seen


def _reserve_percent(states: list[dict]) -> float | None:
    for item in states:
        if str(item.get("entity_id", "")).endswith(RESERVE_PERCENT_SUFFIX):
            return expect._number(item.get("state"))
    return None


def reserve_guard(states: list[dict]) -> str | None:
    """The guard choice a state carries in its ``reserve_guard`` attribute."""
    for item in states:
        value = _attrs(item).get(GUARD_ATTRIBUTE)
        if value is not None:
            return str(value)
    return None


def check_plan(
    states: list[dict],
    cycles: int,
    emergency_reserve: str = "off",
    expected_guard: str | None = None,
) -> Check:
    """The plan is back and steers the simulated battery within the bound.

    ``cycles`` is the number of plan cycles it took to see a charge write on the
    simulated inverter. Fails on ``lp_missing``, on a plan still recovering, on
    no steering, and on more than ``PLAN_CYCLE_BOUND`` cycles. Raised reserve: the
    reserve must sit above zero and no written cutoff may undercut it. The guard
    block's ``reserve_guard`` attribute, when present, must be one of the two
    guard choices (and ``expected_guard``, when given).
    """
    if emergency_reserve not in seed.EMERGENCY_RESERVE_STATES:
        raise ValueError(f"unknown emergency reserve state {emergency_reserve!r}")
    seen = _tokens(states)
    problems = []
    if seen & PLAN_MISSING:
        problems.append("lp_missing still present")
    if seen & PLAN_RECOVERING:
        problems.append("plan still recovering")
    if cycles > PLAN_CYCLE_BOUND:
        problems.append(f"{cycles} plan cycles, bound is {PLAN_CYCLE_BOUND}")
    writes = expect.write_problems(states)
    problems.extend(writes)
    guard = reserve_guard(states)
    if guard is not None and guard not in seed.RESERVE_GUARDS:
        problems.append(f"unknown reserve guard {guard!r}")
    elif expected_guard is not None and guard != expected_guard:
        problems.append(f"reserve guard {guard!r}, expected {expected_guard!r}")
    if emergency_reserve == "on_raised":
        reserve = _reserve_percent(states)
        if reserve is None or reserve <= 0:
            problems.append(f"reserve not raised: reserve percent {reserve!r}")
        else:
            for value in expect.recorded_writes(states, CUTOFF_ENTITY):
                number = expect._number(value)
                if number is None or number < reserve - CUTOFF_TOLERANCE:
                    problems.append(
                        f"cutoff {value!r} below the raised reserve {reserve}"
                    )
    detail = "; ".join(problems) or f"steering within {cycles} cycle(s)"
    return Check("plan_steering", not problems, f"[{emergency_reserve}] {detail}")


def check_log(text: str, allow: Iterable[str] = ()) -> Check:
    """No ERROR or WARNING line from the integration's loggers (nothing allowed)."""
    allowed = tuple(allow)
    bad = [
        line.strip()
        for line in text.splitlines()
        if _LOG_LINE.search(line) and not any(part in line for part in allowed)
    ]
    shown = "; ".join(line[:200] for line in bad[:5])
    return Check(
        "log_clean",
        not bad,
        f"{len(bad)} integration ERROR/WARNING line(s): {shown}"
        if bad
        else "no integration ERROR or WARNING lines",
    )


#: Issue ids a scenario may leave open but need not (domain issues only).
#: The beta.63 options carry a Frank (FQP) entry id and the seeded Frank entry
#: stays installed, so the 2.3 -> 2.4 migration raises the informational notice
#: (``__init__.py:_migrate_2_3_to_2_4``, ``async_create_issue`` at line 236) and
#: setup keeps it while a Frank config entry exists and it is not dismissed
#: (``_clear_fqp_notice``). The issue is not persistent, so whether it is open
#: after the restart depends on which boot ran the migration: the old release
#: on the first boot
#: (the notice then lapses on restart) or the new code (a first boot that did not
#: flush its storage before stopping). Intended either way; beta.64 is past that
#: migration and raises nothing.
OPTIONAL_REPAIRS: dict[str, frozenset[str]] = {
    "upgrade-beta63": frozenset({"fqp_no_longer_needed"}),
}


def check_repairs(scenario: str, issues: Iterable[Mapping], domain: str) -> Check:
    """Open repair issues of the integration equal the scenario's expectation."""
    if scenario not in EXPECTED_REPAIRS:
        return Check("repairs_expected", False, f"no expectation for {scenario!r}")
    found = {
        str(issue.get("issue_id")) for issue in issues if issue.get("domain") == domain
    }
    expected = set(EXPECTED_REPAIRS[scenario])
    allowed = expected | set(OPTIONAL_REPAIRS.get(scenario, ()))
    missing = sorted(expected - found)
    extra = sorted(found - allowed)
    problems = []
    if missing:
        problems.append(f"missing: {', '.join(missing)}")
    if extra:
        problems.append(f"unexpected: {', '.join(extra)}")
    return Check(
        "repairs_expected",
        not problems,
        "; ".join(problems) or f"{len(found)} open issue(s), as expected",
    )
