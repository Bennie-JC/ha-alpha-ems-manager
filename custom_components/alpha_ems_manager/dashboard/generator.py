"""Build a Lovelace config (sections layout) from an installation profile.

Pure code: no Home Assistant imports, no I/O. Entity ids come only from the entity
registry through :func:`resolve_entity_id` (unique id ``<entry_id>_<key>``);
nothing here spells or derives an entity id. Only Home Assistant core card
types are emitted, and every ``statistic`` card carries a ``period`` (a card
without one fails in the frontend with "Period must be specified").
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable, Iterable
from typing import Any

from .. import const
from .profile_stub import DeviceView, InstallationProfile
from .titles import (
    DECISION_NOT_EXECUTABLE_CODES,
    DECISION_REASON_CODES,
    TitleLookup,
    title_lookup,
)

_LOGGER = logging.getLogger(__name__)

#: Card types the generator may emit (same vocabulary as tests/test_dashboard_yaml.py).
CORE_CARD_TYPES: frozenset[str] = frozenset(
    {
        "entities",
        "statistic",
        "history-graph",
        "horizontal-stack",
        "vertical-stack",
        "gauge",
        "glance",
        "markdown",
        "conditional",
    }
)

#: Device functions the devices view names, mapped to their title key. Any other
#: function, or an uncertain one, shows under the device name with a short note.
_FUNCTION_TITLES: dict[str, str] = {
    "boiler": "function_boiler",
    "ev_charger": "function_ev_charger",
    "air_conditioner": "function_air_conditioner",
    "heat_pump": "function_heat_pump",
    "washing_machine": "function_washing_machine",
    "dryer": "function_dryer",
    "dishwasher": "function_dishwasher",
}

#: Outage sensors (registered only when outage detection is configured) and the
#: problem binary sensor have no ``SENSOR_*`` constant in ``const.py``; their
#: sensor keys are named here once.
_OUTAGE_KEYS: tuple[str, ...] = (
    "outage_state",
    "outage_mode",
    "outage_autonomy",
    "outage_savings",
    "outage_status",
)
_PROBLEM_KEY = "problem"
#: Key of the system status sensor (#1095); resolved like every other key, so the
#: view omits it on an installation whose registry does not hold it.
_SYSTEM_STATUS_KEY = "system_status"

#: Decision reason of a selector refusal on unconfirmed tariffs (the state of the
#: decision reason sensor); the tests check it against the EMS reason keys (this
#: package stays free of EMS imports).
BLOCKED_UNCONFIRMED_TARIFFS = "blocked_unconfirmed_tariffs"

#: Plan-series sensor attributes and quarter keys the upcoming-actions template
#: reads; the tests check them against the sensor implementation.
PLAN_QUARTERS_ATTR = "quarters"
PLAN_STEP_MINUTES_ATTR = "step_minutes"
PLAN_RESERVE_ATTR = "reserve_pct"
#: Decision explanation sensor attributes read by the decision card.
EXPLANATION_ATTRS = (
    "action",
    "alternative",
    "benefit_eur",
    "best_alternative",
    "best_alternative_benefit_eur",
    "best_alternative_reason",
    "recovery_mode",
    "reserve_level",
    "level_source",
    "held_at_reserve",
    "reasons",
    "text_full_en",
    "text_full_nl",
    "executed_action",
    "executed_reason",
    "planned_action",
    "plan_differs",
)
#: Number of planned actions listed.
UPCOMING_ACTIONS = 8
#: Plan-series attribute of the plan-versus-executed card and the number of
#: latest closed quarters it lists.
PLAN_VS_EXECUTED_ATTR = "plan_vs_executed"
PLAN_VS_EXECUTED_ROWS = 12

#: Table of the latest closed quarters: planned versus executed battery kWh
#: (charge positive); a quarter without a measurement shows a dash.
_PLAN_VS_EXECUTED_TEMPLATE = (
    "{% set d = state_attr('@E@', '@ATTR@') -%}\n"
    "{% if d is mapping and d['quarter_start'] | length > 0 -%}\n"
    "| @QUARTER@ | @PLANNED@ | @EXECUTED@ |\n"
    "|---|---:|---:|\n"
    "{% set n = d['quarter_start'] | length -%}\n"
    "{% for i in range([n - @ROWS@, 0] | max, n) -%}\n"
    "{% set x = d['executed_kwh'][i] -%}\n"
    "| {{ d['quarter_start'][i][11:16] }} "
    "| {{ '%.2f' | format(d['planned_kwh'][i]) }} "
    "| {{ '%.2f' | format(x) if x is number else '-' }} |\n"
    "{% endfor -%}\n"
    "{%- else -%}\n"
    "@NONE@\n"
    "{%- endif %}"
)

#: Sensor ``action`` values the decision card shows in the dashboard language.
DECISION_ACTIONS = (
    "hold",
    "charge",
    "discharge",
    "curtail",
    "self_consume",
    "native",
    "export",
)

_DECISION_TEMPLATE = """\
{{ states('@E@') }}

{% set action_texts = {@ACTION_TEXTS@} -%}
{% set act = state_attr('@E@', 'action') -%}
{% set differs = state_attr('@E@', 'plan_differs') is sameas true -%}
{% set exe = state_attr('@E@', 'executed_action') -%}
{% set exe_codes = {@EXECUTED_REASONS@} -%}
{% set exe_code = state_attr('@E@', 'executed_reason') -%}
{% set plan = state_attr('@E@', 'planned_action') or act -%}
{% if differs and exe -%}
{% set exe_text = action_texts[exe] if exe in action_texts else exe -%}
{% set why = exe_codes[exe_code] if exe_code in exe_codes -%}
{% set why = why or '@REASON_OTHER@ (' ~ exe_code ~ ')' -%}
**@LABEL_ACTION@:** {{ exe_text }}{% if exe_code %}: @EXECUTED_PREFIX@ {{ why }}\
{% endif %}

@PLANNED_LINE@ {{ action_texts[plan] if plan in action_texts else plan }}
{%- else -%}
**@LABEL_ACTION@:** {{ action_texts[act] if act in action_texts else act }}
{%- endif %}
{% set full = state_attr('@E@', '@FULL_ATTR@') -%}
{% if full is string and full | trim != '' and full | trim != states('@E@') | trim -%}

{{ full }}
{% endif -%}
@NOW@
{% set reason_texts = {@REASON_TEXTS@} -%}
{% set values = {@VALUES@} -%}
{% set held = state_attr('@E@', 'held_at_reserve') -%}
{% set ba = state_attr('@E@', 'best_alternative') -%}
{% set bb = state_attr('@E@', 'best_alternative_benefit_eur') -%}
{% set br = state_attr('@E@', 'best_alternative_reason') -%}
{% set legacy = ba is none and bb is none and br is none -%}
{% set rs = state_attr('@E@', 'reasons') -%}
{% if held is sameas true -%}
{% set code = 'held_at_reserve' -%}
{% elif not legacy and br -%}
{% set code = br -%}
{% elif legacy and rs is iterable and rs is not string and rs | length > 0 -%}
{% set code = rs[0] -%}
{% else -%}
{% set code = '' -%}
{% endif -%}
{% if code == '' -%}
{% set reason_text = '@REASON_OTHER@' -%}
{% elif code in reason_texts -%}
{% set reason_text = reason_texts[code] -%}
{% else -%}
{% set reason_text = '@REASON_OTHER@ (' ~ code ~ ')' -%}
{% endif -%}
{% set alt = state_attr('@E@', 'alternative') if legacy else ba -%}
**@LABEL_ALT@:** {% if alt %}{{ alt }}
{%- else %}@NOT_CALC@ ({{ reason_text }}){% endif %}

{% set b = state_attr('@E@', 'benefit_eur') if legacy else bb -%}
**@LABEL_BENEFIT@:** {% if b is number %}{{ '%.2f' | format(b) }} EUR
{%- else %}@NOT_CALC@ ({{ reason_text }}){% endif %}

**@LABEL_MODE@:** {% set v = state_attr('@E@', 'recovery_mode') -%}
{{ '-' if v is none or v == '' else (values[v] if v in values else v) }}

**@LABEL_LEVEL@:** {% set v = state_attr('@E@', 'reserve_level') -%}
{{ '-' if v is none or v == '' else (values[v] if v in values else v) }}

**@LABEL_SOURCE@:** {% set v = state_attr('@E@', 'level_source') -%}
{{ '-' if v is none or v == '' else (values[v] if v in values else v) }}
@REASON@"""

#: Reserve floor card (F-200): the one floor and the rule that set it, read from
#: the decision explanation; an unreported value shows a reason text, never a
#: bare unknown.
_FLOOR_TEMPLATE = """\
{% set values = {@VALUES@} -%}
{% set lvl = state_attr('@E@', 'reserve_level') -%}
{% if lvl is none or lvl == '' -%}
@UNAVAILABLE@
{%- else -%}
**@LABEL_LEVEL@:** {{ values[lvl] if lvl in values else lvl }}

**@LABEL_RULE@:** {% set v = state_attr('@E@', 'level_source') -%}
{{ '-' if v is none or v == '' else (values[v] if v in values else v) }}
{%- set rb = state_attr('@E@', 'reserve_readback_pct') %}
{%- if rb is number %}

**@LABEL_READBACK@:** {{ rb | round(0) | int }} %
{%- endif %}
@EMERGENCY@
{%- set wf = state_attr('@E@', 'write_floor_pct') %}
{%- if wf is number %}

**@LABEL_WRITE_FLOOR@:** {{ wf | round(0) | int }} %
{%- endif %}
{%- endif %}"""

#: Emergency reserve line of the reserve floor card: a number only; the sensor is
#: unavailable while the emergency reserve is off, then the line is left out.
_FLOOR_EMERGENCY_LINE = """\
{%- set em = states('@R@') | float(none) %}
{%- if em is number %}

**@LABEL_EMERGENCY@:** {{ em | round(0) | int }} %
{%- endif %}"""

#: Recovery card (#1880): mode, level and source of the decision explanation and
#: whether the emergency reserve is off, armed but not raised, or raised. The
#: reserve sensor is unavailable while the emergency reserve is off; a raised
#: reserve is a level above ``normal`` and ``winter``.
_RECOVERY_TEMPLATE = """\
{% set values = {@VALUES@} -%}
**@LABEL_MODE@:** {% set v = state_attr('@E@', 'recovery_mode') -%}
{{ '-' if v is none or v == '' else (values[v] if v in values else v) }}

**@LABEL_LEVEL@:** {% set v = state_attr('@E@', 'reserve_level') -%}
{{ '-' if v is none or v == '' else (values[v] if v in values else v) }}

**@LABEL_SOURCE@:** {% set v = state_attr('@E@', 'level_source') -%}
{{ '-' if v is none or v == '' else (values[v] if v in values else v) }}

{% if states('@R@') in ['unknown', 'unavailable', 'none', ''] -%}
@OFF@
{%- elif state_attr('@E@', 'reserve_level') in ['normal', 'winter', none, ''] -%}
@ARMED@
{%- else -%}
@RAISED@
{%- endif %}"""

#: Machine codes of the missing-payback/return reasons that have a localised
#: card text (``payback_reason_<code>`` titles). Any other code falls back to
#: the sensor's published ``unavailable_reason_text``.
_PAYBACK_REASON_CODES: tuple[str, ...] = (
    "no_investment_configured",
    "no_realised_benefit",
    "battery_investment_not_configured",
    "no_realised_source",
    "insufficient_history",
)


def _payback_reason_map(t: TitleLookup) -> str:
    """Jinja dict body mapping each payback reason code to its localised text."""
    return ", ".join(
        f"'{c}': '{t('payback_reason_' + c)}'" for c in _PAYBACK_REASON_CODES
    )


#: Machine codes printed raw by the recovery, floor and decision cards
#: (``value_<code>`` titles): recovery modes, reserve risk levels, level
#: sources and the decision actions that can appear through the same dict.
_VALUE_CODES: tuple[str, ...] = (
    "normal",
    "winter",
    "elevated",
    "storm",
    "announced",
    "elevated_risk",
    "outage_imminent",
    "fresh",
    "last_good",
    "fallback",
    "hold",
    "charge_cheap_vs_future",
)


def _value_map(t: TitleLookup) -> str:
    """Jinja dict body mapping each display value code to its localised text."""
    return ", ".join(f"'{c}': '{t('value_' + c)}'" for c in _VALUE_CODES)


#: One row of the payback card: the value in years, or the reason the sensor
#: publishes while the payback cannot be computed (never a bare unknown).
_PAYBACK_ROW = (
    "{% set rt = {@REASON_MAP@} -%}"
    "**@LABEL@:** {% if states('@E@') in ['unknown', 'unavailable', 'none', ''] "
    "or state_attr('@E@', 'status') == 'not_applicable_shadow' -%}"
    "{{ rt.get(state_attr('@E@', 'unavailable_reason')) "
    "| default(state_attr('@E@', 'unavailable_reason_text'), true) "
    "| default(state_attr('@E@', 'unavailable_reason'), true) "
    "| default('@NO_REASON@', true) }}"
    "{%- else -%}{{ @VALUE@ }} @YEARS@{%- endif %}"
)

#: Boiler control line under the boiler payback row: the attribute
#: ``control_state`` (``active`` / ``shadow`` / ``not_executed``) of the payback
#: sensor. Empty when the attribute is missing.
_PAYBACK_CONTROL_ROW = (
    "{% set cs = state_attr('@E@', 'control_state') -%}"
    "{% if cs == 'active' -%}**@LABEL@:** @ACTIVE@"
    "{%- elif cs == 'shadow' -%}**@LABEL@:** @SHADOW@"
    "{%- elif cs == 'not_executed' -%}**@LABEL@:** @NOT_EXECUTED@{%- endif %}"
)

#: English prefix of the sensor reason when day rows are missing; the dates follow
#: it, comma separated (``ems/insight/self_consumption_saving.py``). Pinned by a test.
_SAVINGS_MISSING_PREFIX = "no finance-day row figure for "

#: One figure line of the net-return card: short label, euro amount, the basis
#: (window as dates and day count) from the entity attributes. A missing state or
#: attribute shows the no-value text; an unreconciled figure shows a dash and a
#: short reason in the dashboard language (never the sensor's English text).
_SAVINGS_BASIS_ROW = (
    "{% set w = state_attr('@E@', '@WINDOW@') -%}"
    "{% set d = state_attr('@E@', '@DAYS@') -%}"
    "{% set rs = state_attr('@E@', 'reconciliation_status') -%}"
    "{% set rr = (state_attr('@E@', 'reconciliation_reason') or '') | string -%}"
    "{% set v = states('@E@') | float(none) -%}"
    "{% set wp = (w | string).split('/') -%}"
    "**@LABEL@:** "
    "{% if rs in ['mismatch', 'unavailable'] -%}"
    "@DASH@ {% if rr.startswith('@PREFIX@') -%}"
    "@MISSING_DAYS@"
    "{%- else -%}@NOT_RECONCILED@{%- endif %}"
    "{%- elif v is none or w in [none, ''] or d is none -%}"
    "@NO_VALUE@"
    "{%- else -%}{{ @MONEY@ }} "
    "(@PATTERN@){%- endif %}"
)

#: Net-return card figures: sensor key, label title key, window attribute and
#: day-count attribute.
_SAVINGS_BASIS_FIGURES: tuple[tuple[str, str, str, str], ...] = (
    (const.SENSOR_NET_RETURN_AFTER_WEAR, "savings_label_net", "period", "sealed_days"),
    (
        const.SENSOR_SAVINGS_VS_NO_BATTERY,
        "savings_label_no_battery",
        "window",
        "days",
    ),
    (
        const.SENSOR_SAVINGS_VS_SELF_CONSUMPTION,
        "savings_label_self_consumption",
        "window",
        "days",
    ),
)


def _savings_date_expr(expr: str, lang: str) -> str:
    """Jinja expression: an ISO date as ``dd-mm-jjjj`` (nl); English keeps ISO."""
    if lang != "nl":
        return expr
    parts = f"({expr}).split('-')"
    return (
        f"({parts}[2] ~ '-' ~ {parts}[1] ~ '-' ~ {parts}[0] "
        f"if ({parts}|length) == 3 else {expr})"
    )


def _savings_basis_card(
    e: Callable[[str], str | None], t: TitleLookup
) -> dict[str, Any] | None:
    """Markdown card: every savings figure with its window and day count."""
    lang = t("number_locale")
    pattern = (
        t("savings_window_days")
        .replace("{from}", "{{ " + _savings_date_expr("wp[0]", lang) + " }}")
        .replace("{to}", "{{ " + _savings_date_expr("wp[-1]", lang) + " }}")
        .replace("{days}", "{{ d }}")
    )
    # Missing days: the dates after the prefix, each shown as dd-mm.
    day_list = (
        f"{{% for x in rr[{len(_SAVINGS_MISSING_PREFIX)}:].split(', ') -%}}"
        "{{ x[8:10] }}-{{ x[5:7] }}{{ ', ' if not loop.last }}{%- endfor %}"
    )
    missing_days = t("savings_missing_days").replace("{dates}", day_list)
    rows = [
        _fill(
            _SAVINGS_BASIS_ROW,
            {
                "E": entity,
                "WINDOW": window,
                "DAYS": days,
                "LABEL": t(label),
                "DASH": _DASH,
                "PREFIX": _SAVINGS_MISSING_PREFIX,
                "MISSING_DAYS": missing_days,
                "MONEY": _money_expr("v", lang),
                "NO_VALUE": t("savings_no_value"),
                "NOT_RECONCILED": t("savings_not_reconciled"),
                "PATTERN": pattern,
            },
        )
        for key, label, window, days in _SAVINGS_BASIS_FIGURES
        if (entity := e(key)) is not None
    ]
    if not rows:
        return None
    return {
        "type": "markdown",
        "title": t("card_net_return_savings"),
        "content": "\n\n".join(rows),
    }


#: Battery return and wear card codes with a short localised reason
#: (``bw_reason_<code>`` titles); any other code uses the generic fallback.
_BATTERY_WEAR_REASON_CODES: tuple[str, ...] = (
    "no_day_data",
    "no_usable_capacity",
    "no_ledger_yet",
    "no_investment_configured",
    "no_finalised_days",
    "no_finalised_days_in_accounting_period",
    "battery_investment_not_configured",
)

#: Battery return and wear rows: sensor key, label key, unit key (``None`` for %),
#: decimals.
_BATTERY_WEAR_ROWS: tuple[tuple[str, str, str | None, int], ...] = (
    (const.SENSOR_BATTERY_ROI, "bw_recovered", None, 1),
    (const.SENSOR_BATTERY_THROUGHPUT, "bw_throughput", "bw_unit_kwh", 3),
    (const.SENSOR_NG_EQUIVALENT_CYCLES_TODAY, "bw_cycles", "bw_unit_cycles", 3),
)

#: One row: value with unit, else a dash and the short reason (a real 0 is a value).
_BATTERY_WEAR_ROW = (
    "{% set rt = {@REASON_MAP@} -%}"
    "**@LABEL@:** {% if states('@E@') in ['unknown', 'unavailable', 'none', ''] -%}"
    "@DASH@ {{ rt.get(state_attr('@E@', 'unavailable_reason')) "
    "| default('@NO_REASON@', true) }}"
    "{%- else -%}{{ @NUMBER@ }} @UNIT@{%- endif %}"
)


def _battery_wear_card(
    e: Callable[[str], str | None], t: TitleLookup
) -> dict[str, Any] | None:
    """Markdown card: battery recovered share, throughput and cycles today."""
    lang = t("number_locale")
    reason_map = ", ".join(
        f"'{c}': '{t('bw_reason_' + c)}'" for c in _BATTERY_WEAR_REASON_CODES
    )
    rows = []
    for key, label, unit, decimals in _BATTERY_WEAR_ROWS:
        if (entity := e(key)) is None:
            continue
        rows.append(
            _fill(
                _BATTERY_WEAR_ROW,
                {
                    "E": entity,
                    "LABEL": t(label),
                    "DASH": _DASH,
                    "REASON_MAP": reason_map,
                    "NO_REASON": t("bw_no_reason"),
                    "NUMBER": _number_expr(
                        f"states('{entity}') | float(0)", decimals, lang
                    ),
                    "UNIT": "%" if unit is None else t(unit),
                },
            )
        )
    if not rows:
        return None
    return {
        "type": "markdown",
        "title": t("card_battery_return_wear"),
        "content": "\n\n".join(rows),
    }


#: Payback rows: sensor key, label key and the profile flag the device needs
#: (``None`` for the total).
_PAYBACK_ROWS: tuple[tuple[str, str, str | None], ...] = (
    (const.SENSOR_PAYBACK_TOTAL, "payback_total", None),
    (const.SENSOR_PAYBACK_BATTERY, "payback_battery", "has_battery"),
    (const.SENSOR_PAYBACK_BOILER, "payback_boiler", "has_boiler"),
    (const.SENSOR_PAYBACK_PV, "payback_pv", "has_pv"),
    (const.SENSOR_PAYBACK_HEAT_PUMP, "payback_heat_pump", "has_heating_cooling"),
)

#: One row of the expected-EV card: the value, else the EV status text (not
#: connected / charger delivers no data), else the reason text.
_EV_ROW = (
    "**@LABEL@:** {% if states('@E@') in ['unknown', 'unavailable', 'none', ''] -%}"
    "{{ state_attr('@E@', 'status_text') "
    "| default(state_attr('@E@', 'unavailable_reason_text'), true) "
    "| default(state_attr('@E@', 'unavailable_reason'), true) "
    "| default('@NO_REASON@', true) }}"
    "{%- else -%}{{ states('@E@') }} @YEARS@{%- endif %}"
)

#: Source kind suffix of an expected-EV row (``source_kind`` attribute).
_EV_SOURCE_SUFFIX = (
    "{% set k = state_attr('@E@', 'source_kind') -%}"
    "{% if k == 'plan' %} ({{ '@PLAN@' }})"
    "{%- elif k == 'user_set' %} ({{ '@USER_SET@' }})"
    "{%- elif k == 'history' %} ({{ '@HISTORY@' }})"
    "{%- endif %}"
)

#: One value of the investment card: a sensor attribute, or while it is unknown
#: the reason the sensor reports (``@REASON@`` attribute first, then the sensor's
#: reason text, then a fixed line). The card never computes or substitutes an amount.
_INVEST_VALUE = (
    "{% set v = state_attr('@E@', '@ATTR@') -%}"
    "{% if v is none -%}-"
    "{%- else -%}{{ @FORMAT@ }}{%- endif %}"
)

#: The reason sentence, shown once per card when any row has no value: the
#: realised reason first, then the forecast reason, the generic reason code, the
#: sensor's own reason text and a fixed line.
_INVEST_REASON_LINE = (
    "{% if @ANY_NONE@ -%}"
    "{% set rt = {@REASON_MAP@} -%}"
    "{{ rt.get(state_attr('@E@', 'annual_return_reason')) "
    "| default(rt.get(state_attr('@E@', 'forecast_reason')), true) "
    "| default(rt.get(state_attr('@E@', 'unavailable_reason')), true) "
    "| default(state_attr('@E@', 'unavailable_reason_text'), true) "
    "| default('@NO_REASON@', true) }}"
    "{%- endif %}"
)

#: Reason keys of ``incomplete_day_details``, in display order.
_INCOMPLETE_REASON_CODES: tuple[str, ...] = (
    "measurement_gap",
    "before_first_refresh",
    "unpriced_quarter",
    "unattributed",
)

#: Progress line while the payback lacks history: complete days of the needed
#: number and the incomplete days per cause. Empty without ``complete_days``.
_COMPLETE_DAYS_LINE = (
    "{% set cd = state_attr('@E@', 'complete_days') -%}"
    "{% if cd is not none -%}"
    "{% set det = state_attr('@E@', 'incomplete_day_details') or [] -%}"
    "{% set lab = {@LABELS@} -%}"
    "{% set ns = namespace(parts=[]) -%}"
    "{% for r in lab -%}"
    "{% set n = det | selectattr('reason', 'equalto', r) | list | length -%}"
    "{% if n %}{% set ns.parts = ns.parts + [n ~ ' x ' ~ lab[r]] %}{% endif -%}"
    "{% endfor -%}"
    "- @LINE@{% if ns.parts %} ({{ ns.parts | join(', ') }}){% endif %}"
    "{%- endif %}"
)

#: Investment cards: sensor key, title key and the profile flag the component needs.
_INVESTMENT_CARDS: tuple[tuple[str, str, str], ...] = (
    (const.SENSOR_PAYBACK_PV, "card_investment_pv", "has_pv"),
    (const.SENSOR_PAYBACK_BATTERY, "card_investment_battery", "has_battery"),
    (const.SENSOR_PAYBACK_BOILER, "card_investment_boiler", "has_boiler"),
)

#: Realised rows: label key, attribute, kind (``eur``, ``pct`` or ``years``).
#: Reason attribute: ``annual_return_reason``.
_INVEST_REALISED: tuple[tuple[str, str, str], ...] = (
    ("invest_net_saving", "realised_net_saving_eur", "eur"),
    ("invest_recovered", "recovered_pct", "pct2"),
    ("invest_annual_return", "annual_return_pct_realised", "pct"),
)

#: Forecast rows. Reason attribute is ``forecast_reason``.
_INVEST_FORECAST: tuple[tuple[str, str, str], ...] = (
    ("invest_remaining", "forecast_remaining_payback_years", "years"),
    ("invest_annual_return", "forecast_annual_return_pct", "pct"),
)


def _number_expr(expr: str, decimals: int, lang: str) -> str:
    """Jinja expression that rounds ``expr`` to ``decimals`` decimals.

    A number (not a boolean) becomes ``7.5`` in English and ``7,5`` in Dutch (the
    dot is swapped for a comma). Anything else passes through unchanged. A real 0
    is a number. Display only.
    """
    text = f"'{{:.{decimals}f}}'.format({expr})"
    if lang == "nl":
        text += ".replace('.', ',')"
    return f"({text} if ({expr} is number and {expr} is not boolean) else {expr})"


def _decimal_state_expr(entity: str, lang: str) -> str:
    """Jinja expression for a numeric state text; Dutch shows a decimal comma."""
    expr = f"states('{entity}')"
    return f"{expr}.replace('.', ',')" if lang == "nl" else expr


def _invest_format_expr(kind: str, t: TitleLookup) -> str:
    """Jinja expression for the value ``v`` of one investment row (display only)."""
    lang = t("number_locale")
    if kind == "eur":
        return _money_expr("v", lang)
    # ``recovered_pct`` is published with two decimals: show it the same way.
    number = _number_expr("v", 2 if kind == "pct2" else 1, lang)
    suffix = " %" if kind in ("pct", "pct2") else f" {t('payback_years')}"
    text = f"({number} ~ '{suffix}')"
    return f"({text} if (v is number and v is not boolean) else v)"


def _investment_card(entity: str, component: str, t: TitleLookup) -> dict[str, Any]:
    """One component: investment, then labelled realised and forecast blocks."""

    def row(label: str, attr: str, kind: str) -> str:
        value = _fill(
            _INVEST_VALUE,
            {
                "E": entity,
                "ATTR": attr,
                "FORMAT": _invest_format_expr(kind, t),
            },
        )
        return f"- {t(label)}: {value}"

    attrs = (
        ["investment_eur"]
        + [a for _l, a, _k in _INVEST_REALISED]
        + [a for _l, a, _k in _INVEST_FORECAST]
    )
    reason_line = _fill(
        _INVEST_REASON_LINE,
        {
            "E": entity,
            "ANY_NONE": " or ".join(
                f"state_attr('{entity}', '{a}') is none" for a in attrs
            ),
            "NO_REASON": t("payback_no_reason"),
            "REASON_MAP": _payback_reason_map(t),
        },
    )

    labels = ", ".join(
        f"'{c}': '{t('payback_incomplete_' + c)}'" for c in _INCOMPLETE_REASON_CODES
    )
    line = (
        t("payback_complete_days")
        .replace("@CD@", "{{ cd }}")
        .replace("@ND@", "{{ state_attr('@E@', 'needed_days') }}")
    )
    days_line = _fill(
        _COMPLETE_DAYS_LINE, {"LINE": line, "LABELS": labels, "E": entity}
    )
    blocks = [
        row("invest_total", "investment_eur", "eur"),
        f"**{t('invest_realised')}**\n"
        + "\n".join(row(lbl, attr, kind) for lbl, attr, kind in _INVEST_REALISED)
        + "\n"
        + days_line,
        f"**{t('invest_forecast')}**\n"
        + "\n".join(row(lbl, attr, kind) for lbl, attr, kind in _INVEST_FORECAST),
        reason_line,
    ]
    return {
        "type": "markdown",
        "title": t(component),
        "content": "\n\n".join(blocks),
    }


#: Six-figure rows (flat attributes of ``net_return_after_wear``) in two fixed
#: sections. Names match ``sensor_provider.SIX_FIGURE_NAMES``. The sections never
#: share a total: realised is metered cash, theoretical compares with a
#: counterfactual scenario.
_SIX_REALISED_FIGURES: tuple[str, ...] = (
    "bill_saving_eur",
    "feed_in_revenue_eur",
    "wear_cost_eur",
    "net_return_eur",
    "battery_loss_eur",
)
_SIX_THEORETICAL_FIGURES: tuple[str, ...] = (
    "solar_benefit_eur",
    "battery_benefit_eur",
    "ems_extra_eur",
)
_SIX_FIGURE_NAMES: tuple[str, ...] = _SIX_REALISED_FIGURES + _SIX_THEORETICAL_FIGURES
#: Column order and header title key of every period. ``today`` is not final.
_SIX_FIGURE_SCOPES: tuple[tuple[str, str], ...] = (
    ("today", "six_period_today"),
    ("yesterday", "six_period_yesterday"),
    ("month", "six_period_month"),
    ("last_month", "six_period_last_month"),
    ("year", "six_period_year"),
    ("last_year", "six_period_last_year"),
    ("lifetime", "six_period_lifetime"),
)


def _money_expr(expr: str, lang: str, *, nbsp: bool = False) -> str:
    """Jinja expression (no statements) that formats ``expr`` as euros.

    A number (not a boolean) becomes ``€ 14,80`` in Dutch (decimal comma, dot as
    thousands separator) and ``€ 14.80`` in English; a negative amount has the
    sign in front of the euro sign (``-€ 3,46``) and a value that rounds to zero
    shows ``€ 0,00``. Anything else (reason text, ``-``, None, a boolean) passes
    through unchanged. Display only. Jinja has no thousands filter, so
    ``str.format`` builds ``1,234.50`` and Dutch swaps the separators through a
    ``_`` placeholder (no amount string contains ``_``). With ``nbsp`` the space
    after the euro sign is a non-breaking space (U+00A0) and the sign is the minus
    sign U+2212 (not a hyphen, which can break), so an amount never wraps between
    sign, ``€`` and number (the six-figure and comparison tables).
    """
    amount = f"'{{:,.2f}}'.format({expr}|abs)"
    if lang == "nl":
        amount += ".replace(',', '_').replace('.', ',').replace('_', '.')"
    minus = "\u2212" if nbsp else "-"
    sign = f"('{minus}' if {expr}|round(2) < 0 else '')"
    space = "\u00a0" if nbsp else " "
    money = f"({sign} ~ '€{space}' ~ {amount})"
    return f"({money} if ({expr} is number and {expr} is not boolean) else {expr})"


#: Short cell for a missing value (en dash); the legend names the reason.
_DASH = "\u2013"
#: Periods whose regime can differ from today's: their period line names it.
_SIX_REGIME_SCOPES: frozenset[str] = frozenset({"last_month", "last_year", "lifetime"})
#: Regime ids published in ``<scope>_regime`` (see ``sensor_provider``).
_SIX_REGIME_IDS: tuple[str, ...] = ("netting_2026", "post_netting_2027")


def _six_cell_templates(lang: str) -> tuple[str, str, str]:
    """The (period, today, days) cell templates for one language.

    One cell: the attribute (a real 0 or 0.0 included), else an en dash. Only None
    falls back, so no ``default(.., true)``. A number is shown as euros on one
    line (``_money_expr`` with a non-breaking space). A today value is followed by
    a short marker (``@NF@``). The cause of a missing value is not in the cell:
    the legend under the table (``_six_legend``) explains it from the
    ``_reason_code`` attributes. The regime of a period (``_SIX_REGIME_SCOPES``)
    is not in the cell: it sits in the period line (``_six_head``). The days
    cell (own column, not for today) is ``<n> of <m> days`` (``@DAYS@``) when the
    figure covers fewer days than the period (``<scope>_<figure>_days_used`` below
    ``<scope>_days_total``); full coverage or a missing count leaves it empty.
    """
    money = _money_expr("v", lang, nbsp=True)
    value = (
        "{% set v = state_attr('@E@', '@SCOPE@_@FIGURE@') %}"
        f"{{{{ {money} if v is not none else '{_DASH}' }}}}"
    )
    days = (
        "{% set du = state_attr('@E@', '@SCOPE@_@FIGURE@_days_used') %}"
        "{% set dt = state_attr('@E@', '@SCOPE@_days_total') %}"
        "{{ ('@DAYS@'.replace('{n}', du|string).replace('{m}', dt|string)) "
        "if (du is number and dt is number and du < dt) else '' }}"
    )
    today = (
        "{% set v = state_attr('@E@', 'today_@FIGURE@') %}"
        f"{{{{ ({money} ~ ' @NF@') if v is not none else '{_DASH}' }}}}"
    )
    return value, today, days


_RESERVE_STATUS_TEMPLATE = """\
**@LABEL_LEVEL@:** {{ state_attr('@E@', 'level') | default('-', true) }}

**@LABEL_REASON@:** {{ state_attr('@E@', 'reason_code') | default('-', true) }}

**@LABEL_GUARD@:** {{ state_attr('@E@', 'reserve_guard') | default('-', true) }}

**@LABEL_MODE@:** {{ state_attr('@E@', 'dispatch_mode') | default('-', true) }}"""

_SOC = (
    "{% if r['soc_pct'] is number %}"
    ", @SOC@ {{ r['soc_pct'] | round(0) | int }} %"
    "{% endif %}"
)
# Best rejected alternative and its benefit (#4529), read from the row keys the
# plan series publishes (#4501): the alternative with its euro benefit, or "not
# calculated" with the translated ``benefit_reason`` (an unknown code is shown
# after the generic text, like the decision card). Display only.
_REASON_TEXT = (
    "{{ reason_texts[code] if code in reason_texts else "
    "('@REASON_OTHER@' ~ (' (' ~ code ~ ')' if code else '')) }}"
)
_ALT_ROW = (
    "{% if r['best_alternative_benefit_eur'] is number %}"
    " | {{ r['best_alternative'] or '-' }}: "
    "{{ '%.2f' | format(r['best_alternative_benefit_eur']) }} EUR"
    "{% else %}{% set code = r['benefit_reason'] or '' %}"
    " | @NOT_CALC@ (" + _REASON_TEXT + "){% endif %}"
)
# The same for a collapsed run: the summed benefit, or "not calculated" with the
# reason of the first row without a benefit (never a partial sum).
_ALT_RUN = (
    "{% if ns.bnone %}{% set code = ns.breason or '' %}"
    " | @NOT_CALC@ (" + _REASON_TEXT + ")"
    "{% else %} | {{ ns.balt or '-' }}: {{ '%.2f' | format(ns.bsum) }} EUR"
    "{% endif %}"
)
_RUN_START_ALT = (
    "{% set ns.balt = r['best_alternative'] %}"
    "{% set ns.bsum = r['best_alternative_benefit_eur'] "
    "if r['best_alternative_benefit_eur'] is number else 0 %}"
    "{% set ns.bnone = r['best_alternative_benefit_eur'] is not number %}"
    "{% set ns.breason = r['benefit_reason'] %}"
)
_RUN_NEXT_ALT = (
    "{% if r['best_alternative'] != ns.balt %}{% set ns.balt = '' %}{% endif %}"
    "{% if r['best_alternative_benefit_eur'] is number %}"
    "{% set ns.bsum = ns.bsum + r['best_alternative_benefit_eur'] %}"
    "{% elif not ns.bnone %}{% set ns.bnone = true %}"
    "{% set ns.breason = r['benefit_reason'] %}{% endif %}"
)
_ROW = (
    "- {{ as_timestamp(r['start']) | timestamp_custom('%H:%M') }} @TEXT@"
    + _SOC
    + _ALT_ROW
)
# The kWh estimate of one quarter; the only place the formula is written.
_KWH = "(r['battery_kw'] | abs) * h"
_IN_FUTURE = "as_timestamp(r['start']) >= as_timestamp(now())"
# A run of consecutive ``self_consume`` quarters with negative battery power
# (the battery covers the house load) is one line, written when the run ends.
_RUN_LINE = (
    "{% if ns.run %}{% set ns.n = ns.n + 1 %}"
    "- {{ ns.start | timestamp_custom('%H:%M') }}"
    "\u2013{{ ns.end | timestamp_custom('%H:%M') }} @SELF_CONSUME@, "
    "\u2248 {{ '%.2f' | format(ns.kwh) }} kWh"
    + _SOC.replace("r['soc_pct']", "ns.soc")
    + _ALT_RUN
    + "\n{% set ns.run = false %}{% endif %}"
)
# The quarter that covers now (start <= now < start + step) as one line, so the
# action of this quarter is never confused with a later planned one. Rendered
# only when the plan series entity resolved; "-" when no row covers now.
_NOW_LINE = (
    "\n{% set nh = (state_attr('@P@', '@STEP@') | float(15)) / 60 %}"
    "{% set nw = namespace(row=none) %}"
    "{% for r in state_attr('@P@', '@QUARTERS@') | default([], true) %}"
    "{% if nw.row is none and as_timestamp(r['start']) <= as_timestamp(now()) "
    "and as_timestamp(now()) < as_timestamp(r['start']) + nh * 3600 %}"
    "{% set nw.row = r %}{% endif %}{% endfor %}"
    "**@LABEL_NOW@:** "
    "{% if nw.row is none %}-"
    "{% else %}{% set a = nw.row['action'] %}"
    "{% set kw = (nw.row['battery_kw'] | abs) "
    "if nw.row['battery_kw'] is number else 0 %}"
    "{% if a == 'charge' and nw.row['import_kw'] is number "
    "and nw.row['import_kw'] > 0 %}@GRID@"
    "{% elif a == 'charge' %}@PV@"
    "{% elif a == 'discharge' %}@DISCHARGE@"
    "{% elif a == 'export' %}@EXPORT@"
    "{% elif a == 'self_consume' and kw > 0 %}@SELF_CONSUME@"
    "{% else %}@HOLD@{% endif %}"
    "{% if kw > 0 and a != 'hold' %}, {{ '%.1f' | format(kw) }} kW{% endif %}"
    "{% endif %}\n"
)
_UPCOMING_TEMPLATE = (
    "{% set h = (state_attr('@E@', '@STEP@') | float(15)) / 60 %}\n"
    "{% set ns = namespace(n=0, run=false, start=0, end=0, kwh=0, soc=none, "
    "balt='', bsum=0, bnone=false, breason='') %}"
    "{% set reason_texts = {@REASON_TEXTS@} %}\n"
    "{% for r in state_attr('@E@', '@QUARTERS@') | default([], true) %}\n"
    "{% set sc = " + _IN_FUTURE + " and r['action'] == 'self_consume' "
    "and r['battery_kw'] is number and r['battery_kw'] < 0 %}"
    "{% if sc and ns.run %}"
    "{% set ns.end = as_timestamp(r['start']) + h * 3600 %}"
    "{% set ns.kwh = ns.kwh + " + _KWH + " %}"
    "{% set ns.soc = r['soc_pct'] %}" + _RUN_NEXT_ALT + "\n"
    "{% elif sc and ns.n < @MAX@ %}"
    "{% set ns.run = true %}"
    "{% set ns.start = as_timestamp(r['start']) %}"
    "{% set ns.end = ns.start + h * 3600 %}"
    "{% set ns.kwh = " + _KWH + " %}"
    "{% set ns.soc = r['soc_pct'] %}" + _RUN_START_ALT + "\n"
    "{% else %}" + _RUN_LINE + "{% if ns.n < @MAX@ and " + _IN_FUTURE + " %}\n"
    "{% set kwh = " + _KWH + " %}\n"
    "{% if r['action'] == 'charge' and r['import_kw'] > 0 %}"
    "{% set ns.n = ns.n + 1 %}"
    + _ROW.replace(
        "@TEXT@",
        "@GRID@, "
        "{{ '%.2f' | format(kwh) }} kWh, {{ '%.3f' | format(r['import_price']) }} "
        "EUR/kWh",
    )
    + "\n"
    "{% elif r['action'] == 'charge' %}"
    "{% set ns.n = ns.n + 1 %}"
    + _ROW.replace(
        "@TEXT@",
        "@PV@, "
        "{{ '%.2f' | format(kwh) }} kWh, {{ '%.3f' | format(r['import_price']) }} "
        "EUR/kWh",
    )
    + "\n"
    "{% elif r['action'] == 'discharge' %}"
    "{% set ns.n = ns.n + 1 %}"
    + _ROW.replace(
        "@TEXT@",
        "@DISCHARGE@, "
        "{{ '%.2f' | format(kwh) }} kWh, {{ '%.3f' | format(r['export_price']) }} "
        "EUR/kWh",
    )
    + "\n"
    "{% elif r['action'] == 'export' %}"
    "{% set ns.n = ns.n + 1 %}"
    + _ROW.replace(
        "@TEXT@",
        "@EXPORT@, "
        "{{ '%.2f' | format(kwh) }} kWh, {{ '%.3f' | format(r['export_price']) }} "
        "EUR/kWh",
    )
    + "\n"
    "{% endif %}\n{% endif %}{% endif %}\n{% endfor %}\n"
    + _RUN_LINE
    + "{% if ns.n == 0 %}@NONE@{% endif %}\n"
    "@READBACK@"
    "{% set reserve = state_attr('@E@', '@RESERVE@') %}"
    "{% if reserve is number %}\n\n**@LABEL_RESERVE@:** "
    "{{ reserve | round(0) | int }} %{% endif %}"
)

#: Inverter reserve read-back line of the upcoming-actions card (#5062): only a
#: number is shown; a missing or stale read-back hides the line. Never reads
#: ``dispatch_soc``.
_READBACK_LINE = (
    "{% set rb = state_attr('@X@', 'reserve_readback_pct') %}"
    "{% if rb is number %}\n\n**@LABEL_READBACK@:** "
    "{{ rb | round(0) | int }} %{% endif %}"
)


def _fill(template: str, values: dict[str, str]) -> str:
    for name, value in values.items():
        template = template.replace(f"@{name}@", value)
    return template


#: Fixed legend reason codes (closed set of ``finance_cells``) and the title key
#: of their legend sentence. ``missing_input:<field>`` has its own line.
_SIX_LEGEND_CODES: tuple[str, ...] = (
    "not_sealed_yet",
    "no_sealed_day",
    "no_value",
    "unmapped",
)
_MISSING_INPUT_PREFIX = "missing_input:"
#: Alias of a missing-input field name that is not a figure name.
_SIX_FIELD_ALIASES: dict[str, str] = {"export_revenue_eur": "feed_in_revenue_eur"}


def _six_legend(
    entity: str,
    t: TitleLookup,
    figures: tuple[str, ...],
    scopes: tuple[str, ...] | None = None,
) -> str:
    """One Jinja block: one legend line per distinct reason code of the table.

    The codes of all cells are collected in one namespace (the loop is unrolled
    here), so a code that occurs in several cells gives one line and a code that
    does not occur gives none. ``scopes`` defaults to the six-figure periods.
    """
    if scopes is None:
        scopes = tuple(scope for scope, _key in _SIX_FIGURE_SCOPES)
    parts = ["{% set ns = namespace(codes=[]) %}"]
    for figure in figures:
        for scope in scopes:
            parts.append(
                f"{{% set c = state_attr('{entity}', "
                f"'{scope}_{figure}_reason_code') %}}"
                "{% if c and c not in ns.codes %}"
                "{% set ns.codes = ns.codes + [c] %}{% endif %}"
            )
    labels = {f: t(f"six_{f}") for f in figures}
    for alias, figure in _SIX_FIELD_ALIASES.items():
        if figure in labels:
            labels[alias] = labels[figure]
    names = ", ".join(f"'{k}': '{v}'" for k, v in labels.items())
    prefix_len = len(_MISSING_INPUT_PREFIX)
    parts.append(f"{{% set names = {{{names}}} %}}")
    parts.append("{% for c in ns.codes %}")
    branches = []
    for code in _SIX_LEGEND_CODES:
        branches.append(f"c == '{code}' %}}\n\n_{t(f'six_reason_{code}')}_")
    parts.append(
        "{% if "
        + "{% elif ".join(branches)
        + f"{{% elif c.startswith('{_MISSING_INPUT_PREFIX}') %}}\n\n"
        + "_{{ '"
        + t("six_reason_missing_input")
        + f"'.replace('{{label}}', names.get(c[{prefix_len}:], c[{prefix_len}:])) }}}}_"
        + "{% endif %}{% endfor %}"
    )
    parts.append(_six_gap_lines(entity, t, figures, scopes))
    return "".join(parts)


def _six_gap_lines(
    entity: str, t: TitleLookup, figures: tuple[str, ...], scopes: tuple[str, ...]
) -> str:
    """One plain-language line per figure with left-out days (dd-mm range).

    The range spans the scopes of the table: earliest first day to latest last
    day, read from ``<scope>_<figure>_missing_first`` / ``_missing_last``.
    No field name is shown: the input is named by ``six_gap_input_<figure>``.
    """
    template = t("six_gap_line")
    out = []
    for figure in figures:
        firsts = ", ".join(
            f"state_attr('{entity}', '{s}_{figure}_missing_first')" for s in scopes
        )
        lasts = ", ".join(
            f"state_attr('{entity}', '{s}_{figure}_missing_last')" for s in scopes
        )
        text = (
            template.replace("{input}", t(f"six_gap_input_{figure}"))
            .replace("{first}", "' ~ f[8:10] ~ '-' ~ f[5:7] ~ '")
            .replace("{last}", "' ~ l[8:10] ~ '-' ~ l[5:7] ~ '")
        )
        out.append(
            "{% set f = [" + firsts + "] | select('string') | sort | first "
            "| default('') %}"
            "{% set l = [" + lasts + "] | select('string') | sort | last "
            "| default('') %}"
            "{% if f and l %}\n\n_{{ '" + text + "' }}_{% endif %}"
        )
    return "".join(out)


def _six_head(entity: str, scope: str, title: str, regimes: str = "") -> str:
    """Period line text: the lifetime one names the first data day (``dd-mm-yyyy``).

    A scope of ``_SIX_REGIME_SCOPES`` adds ``(<regime>)`` from ``<scope>_regime``
    (``regimes`` is the Jinja dict body of id to title; an unknown id is shown raw).
    """
    out = ""
    if scope == "lifetime":
        out += f"{{% set fd = state_attr('{entity}', 'lifetime_first_day') | string %}}"
    out += title
    if scope == "lifetime":
        out += (
            "{% if fd | length == 10 %}"
            " ({{ fd[8:10] ~ '-' ~ fd[5:7] ~ '-' ~ fd[0:4] }}){% endif %}"
        )
    if scope in _SIX_REGIME_SCOPES:
        out += (
            f"{{% set rg = state_attr('{entity}', '{scope}_regime') %}}"
            f"{{% set rn = {{{regimes}}} %}}"
            "{% if rg %} ({{ rn.get(rg, rg) }}){% endif %}"
        )
    return out


def _six_section(
    entity: str, t: TitleLookup, heading: str, explain: str, figures: tuple[str, ...]
) -> str:
    """One labelled section: heading, explanation, one table per period.

    Each period has a bold period line (with the regime for the regime periods)
    and a small table with real headers: figure | amount (right-aligned) and,
    except for today, a narrow days column with the coverage note. HA's markdown
    sanitiser strips width styling, so the fixed ratio is the right alignment of
    the amount plus a short label column.
    """
    lines = [f"**{t(heading)}**", f"_{t(explain)}_"]
    cell_templates = _six_cell_templates(t("number_locale"))
    regimes = ", ".join(f"'{r}': '{t(f'six_regime_{r}')}'" for r in _SIX_REGIME_IDS)
    for scope, key in _SIX_FIGURE_SCOPES:
        head = _six_head(entity, scope, t(key), regimes)
        lines.append(f"\n**{head}**\n")
        has_days = scope != "today"
        header = [t("six_col_figure"), t("six_col_amount")]
        if has_days:
            header.append(t("six_col_days"))
        lines.append("| " + " | ".join(header) + " |")
        lines.append("|---|---:|" + ("---|" if has_days else ""))
        template = cell_templates[0] if has_days else cell_templates[1]
        for figure in figures:
            fill = {
                "E": entity,
                "SCOPE": scope,
                "FIGURE": figure,
                "NF": t("six_not_final"),
                "DAYS": t("six_days_of"),
            }
            row = f"| {t(f'six_{figure}')} | {_fill(template, fill)} |"
            if has_days:
                row += f" {_fill(cell_templates[2], fill)} |"
            lines.append(row)
    lines.append(_six_legend(entity, t, figures))
    if "net_return_eur" in figures:
        # The running-day figure is the cash result, not the stored-value total.
        lines.append(f"\n_{t('six_today_definition')}_")
    lines.append(f"\n_{t('six_regime_note')}_")
    return "\n".join(lines)


def _six_figures_card(entity: str, t: TitleLookup) -> dict[str, Any]:
    """One markdown card: realised and theoretical sections, a table per period."""
    sections = [
        _six_section(
            entity,
            t,
            "six_section_realised",
            "six_section_realised_explain",
            _SIX_REALISED_FIGURES,
        ),
        _six_section(
            entity,
            t,
            "six_section_theoretical",
            "six_section_theoretical_explain",
            _SIX_THEORETICAL_FIGURES,
        ),
    ]
    return {
        "type": "markdown",
        "title": t("card_six_figures"),
        "content": "\n\n".join(sections),
    }


#: Missing finance days line (no title, so an empty render shows no text): the
#: ISO dates of ``missing_days`` (no row) and ``unfigured_days`` (row without a
#: figure), merged, de-duplicated and sorted, as dd-mm joined with commas and
#: "and", plus "and N others" when the two totals exceed the listed dates.
_MISSING_DAYS_LINE = (
    "{%- set a = state_attr('@E@', 'missing_days') -%}"
    "{%- set b = state_attr('@E@', 'unfigured_days') -%}"
    "{%- set a = a if a is iterable and a is not string else [] -%}"
    "{%- set b = b if b is iterable and b is not string else [] -%}"
    "{%- set d = (a | list + b | list) | map('string') | unique | sort | list -%}"
    "{%- set n = (state_attr('@E@', 'missing_days_total') | int(0))"
    " + (state_attr('@E@', 'unfigured_days_total') | int(0)) -%}"
    "{%- if d | length > 0 -%}"
    "{%- set ns = namespace(l=[]) -%}"
    "{%- for x in d -%}"
    "{%- set ns.l = ns.l + [x[8:10] ~ '-' ~ x[5:7]] -%}"
    "{%- endfor -%}"
    "{%- set extra = n - (d | length) -%}"
    "{%- if extra > 0 -%}"
    "{%- set s = ns.l | join(', ') ~ ' @AND@ ' ~ extra ~ ' @OTHERS@' -%}"
    "{%- elif ns.l | length > 1 -%}"
    "{%- set s = ns.l[:-1] | join(', ') ~ ' @AND@ ' ~ ns.l[-1] -%}"
    "{%- else -%}{%- set s = ns.l[0] -%}"
    "{%- endif -%}"
    "@LINE@"
    "{%- endif -%}"
)


def _missing_days_card(entity: str, t: TitleLookup) -> dict[str, Any]:
    """Conditional markdown line naming the days without a finance row.

    The card is hidden while both ``missing_days_total`` and
    ``unfigured_days_total`` are 0; the template also renders empty for empty or
    missing lists.
    """
    content = _fill(
        _MISSING_DAYS_LINE,
        {
            "E": entity,
            "AND": t("missing_days_and"),
            "OTHERS": t("missing_days_others"),
            "LINE": t("savings_missing_days").replace("{dates}", "{{ s }}"),
        },
    )
    return {
        "type": "conditional",
        "conditions": [
            {
                "condition": "or",
                "conditions": [
                    {
                        "condition": "numeric_state",
                        "entity": entity,
                        "attribute": attribute,
                        "above": 0,
                    }
                    for attribute in ("missing_days_total", "unfigured_days_total")
                ],
            }
        ],
        "card": {"type": "markdown", "content": content},
    }


#: Comparison rows: this period against the previous one, in the same realised /
#: theoretical sections as the six-figure card (the wear cost is not compared).
_CMP_REALISED_FIGURES: tuple[str, ...] = (
    "net_return_eur",
    "feed_in_revenue_eur",
    "battery_loss_eur",
)
_CMP_THEORETICAL_FIGURES: tuple[str, ...] = _SIX_THEORETICAL_FIGURES
#: Current scope, previous scope and the two header title keys.
_CMP_PERIODS: tuple[tuple[str, str, str, str], ...] = (
    ("month", "last_month", "six_period_month", "six_period_last_month"),
    ("year", "last_year", "six_period_year", "six_period_last_year"),
)


def _cmp_row(lang: str) -> str:
    """One comparison row template for ``lang``, single line, four cells
    (label, current period, previous period, difference).

    Numbers only: a missing value shows an en dash; the difference is a dash
    when either side is missing (the legend under the table names the reason of
    either side from the ``_reason_code`` attributes). Amounts are one-line
    euros (``_money_expr`` with a non-breaking space and U+2212 minus); the
    difference is signed (``+€ 4,80``, a U+2212 minus before ``€ 1,20``, ``€ 0,00``
    when it rounds to zero). No bar: wide cells overflowed the card on a phone. No
    ``default(.., true)``: a real 0 shows.
    """
    cur = _money_expr("c", lang, nbsp=True)
    prev = _money_expr("p", lang, nbsp=True)
    diff = _money_expr("d", lang, nbsp=True)
    return (
        "{% set c = state_attr('@E@', '@CUR@_@FIGURE@') %}"
        "{% set p = state_attr('@E@', '@PREV@_@FIGURE@') %}"
        "{% set cn = c is number and c is not boolean %}"
        "{% set pn = p is number and p is not boolean %}"
        "{% set d = (c - p) if (cn and pn) else 0 %}"
        f"| @LABEL@ | {{{{ {cur} if cn else '{_DASH}' }}}} | "
        f"{{{{ {prev} if pn else '{_DASH}' }}}} | "
        f"{{{{ (('+' if d | round(2) > 0 else '') ~ {diff}) "
        f"if (cn and pn) else '{_DASH}' }}}} |"
    )


def _comparison_table(
    entity: str,
    t: TitleLookup,
    periods: tuple[str, str, str, str],
    figures: tuple[str, ...],
) -> str:
    cur, prev, cur_key, prev_key = periods
    head = " | ".join(
        [t("six_col_figure"), t(cur_key), t(prev_key), t("cmp_difference")]
    )
    lines = [f"| {head} |", "|---|---:|---:|---:|"]
    row = _cmp_row(t("number_locale"))
    lines.extend(
        _fill(
            row,
            {
                "E": entity,
                "CUR": cur,
                "PREV": prev,
                "FIGURE": figure,
                "LABEL": t(f"six_{figure}"),
            },
        )
        for figure in figures
    )
    lines.append(_six_legend(entity, t, figures, (cur, prev)))
    return "\n".join(lines)


def _comparison_card(entity: str, t: TitleLookup) -> dict[str, Any]:
    """One markdown card: month and year against their previous period."""
    blocks = []
    for periods in _CMP_PERIODS:
        blocks.append(f"**{t(periods[2])} / {t(periods[3])}**")
        for heading, figures in (
            ("six_section_realised", _CMP_REALISED_FIGURES),
            ("six_section_theoretical", _CMP_THEORETICAL_FIGURES),
        ):
            blocks.append(f"_{t(heading)}_")
            blocks.append(_comparison_table(entity, t, periods, figures))
    return {
        "type": "markdown",
        "title": t("card_comparison"),
        "content": "\n\n".join(blocks),
    }


def _expected_ev_cards(
    e: Callable[[str], str | None], t: TitleLookup, ev_expected: bool
) -> list[dict[str, Any]]:
    """Reason card of the expected-EV day sensors (unknown on purpose, #4535)."""
    rows = [
        _fill(
            _EV_ROW,
            {
                "LABEL": t(label),
                "E": entity,
                "NO_REASON": t("expected_ev_no_reason"),
                "YEARS": "kWh"
                + _fill(
                    _EV_SOURCE_SUFFIX,
                    {
                        "E": entity,
                        "PLAN": t("expected_ev_source_plan"),
                        "USER_SET": t("expected_ev_source_user_set"),
                        "HISTORY": t("expected_ev_source_history"),
                    },
                ),
            },
        )
        for key, label in (
            (const.SENSOR_EXPECTED_EV_TODAY, "expected_ev_today"),
            (const.SENSOR_EXPECTED_EV_TOMORROW, "expected_ev_tomorrow"),
        )
        if ev_expected and (entity := e(key)) is not None
    ]
    if not rows:
        return []
    return [
        {
            "type": "markdown",
            "title": t("card_expected_ev"),
            "content": "\n\n".join(rows),
        }
    ]


def _ev_plan_status_card(
    e: Callable[[str], str | None], t: TitleLookup
) -> dict[str, Any] | None:
    """Rows of the EV plan sensors: the value, else why there is none."""
    rows = [
        _fill(
            _EV_ROW,
            {
                "LABEL": t(label),
                "E": entity,
                "NO_REASON": t("expected_ev_no_reason"),
                "YEARS": unit,
            },
        )
        for key, label, unit in (
            (const.SENSOR_EV_CHARGE_PLAN, "ev_row_charge_plan", ""),
            (const.SENSOR_EV_EXPECTED_SOC_AT_DEPARTURE, "ev_row_soc", "%"),
            (const.SENSOR_EV_EXPECTED_COST, "ev_row_cost", "EUR"),
            (const.SENSOR_EXPECTED_EV, "ev_row_need", "kWh"),
        )
        if (entity := e(key)) is not None
    ]
    if not rows:
        return None
    return {
        "type": "markdown",
        "title": t("card_ev_plan_status"),
        "content": "\n\n".join(rows),
    }


_ENERGY_QUANTITIES = ("pv", "house", "charge", "discharge", "import", "export")
_ENERGY_PERIODS = ("rest_of_today", "tomorrow", "horizon")


def _energy_cell(expr: str) -> str:
    """One table cell: the number rounded to one decimal, else a dash."""
    return (
        "{% set v = " + expr + " %}"
        "{% if v is number %}{{ v | round(1) }}{% else %}-{% endif %}"
    )


def _energy_expectation_card(totals: str, cost: str, t: TitleLookup) -> dict[str, Any]:
    """Markdown table: quantity x period, plus the horizon bounds as footer.

    Reads ``plan_totals`` (and the horizon fields) of ``totals`` and the
    ``tomorrow_eur`` / ``horizon_eur`` attributes of ``cost``. An unavailable
    sensor gives ``None`` from ``state_attr``, so every cell shows a dash.
    """
    head = "| | " + " | ".join(t(f"energy_col_{p}") for p in _ENERGY_PERIODS) + " |"
    lines = [
        "{% set pt = state_attr('" + totals + "', 'plan_totals') %}",
        head,
        "|---|---:|---:|---:|",
    ]
    for q in _ENERGY_QUANTITIES:
        cells = [
            _energy_cell(f"pt['{p}']['{q}'] if pt else none") for p in _ENERGY_PERIODS
        ]
        lines.append(f"| {t(f'energy_row_{q}')} | " + " | ".join(cells) + " |")
    today = "states('" + cost + "') | float(none)"
    cost_exprs = (
        today,
        "state_attr('" + cost + "', 'tomorrow_eur')",
        "state_attr('" + cost + "', 'horizon_eur')",
    )
    lines.append(
        f"| {t('energy_row_cost')} | "
        + " | ".join(_energy_cell(x) for x in cost_exprs)
        + " |"
    )
    footer = []
    for label, attr in (
        ("energy_horizon_start", "horizon_start"),
        ("energy_horizon_end", "horizon_end"),
        ("energy_prices_estimated_from", "prices_estimated_from"),
    ):
        footer.append(
            f"**{t(label)}:** "
            f"{{{{ state_attr('{totals}', '{attr}') | default('-', true) }}}}"
        )
    return {
        "type": "markdown",
        "title": t("card_energy_expectation"),
        "content": "\n".join(lines) + "\n\n" + " \u00b7 ".join(footer),
    }


def _energy_cards(
    e: Callable[[str], str | None], t: TitleLookup
) -> list[dict[str, Any]]:
    totals = e(const.SENSOR_EXPECTED_NET_IMPORT)
    cost = e(const.SENSOR_EXPECTED_ENERGY_COST)
    if totals is None or cost is None:
        return []
    return [_energy_expectation_card(totals, cost, t)]


def _plan_cards(
    e: Callable[[str], str | None], t: TitleLookup, has_battery: bool
) -> list[dict[str, Any] | None]:
    """The cards of the plan view; each one only when its entity resolved."""
    explanation = e(const.SENSOR_NG_DECISION_EXPLANATION)
    plan = e(const.SENSOR_LP_PLAN_SERIES)
    reason = e(const.SENSOR_NG_DECISION_REASON)
    reason_line = (
        f"\n**{t('plan_label_decision_reason')}:** {{{{ states('{reason}') }}}}"
        if reason is not None
        else ""
    )
    now_line = ""
    if plan is not None:
        now_line = _fill(
            _NOW_LINE,
            {
                "P": plan,
                "STEP": PLAN_STEP_MINUTES_ATTR,
                "QUARTERS": PLAN_QUARTERS_ATTR,
                "LABEL_NOW": t("plan_label_now"),
                "GRID": t("plan_action_charge_grid"),
                "PV": t("plan_action_charge_pv"),
                "DISCHARGE": t("plan_action_discharge"),
                "EXPORT": t("plan_action_export"),
                "SELF_CONSUME": t("plan_action_self_consume"),
                "HOLD": t("plan_action_hold"),
            },
        )
    decision = None
    if explanation is not None:
        decision = {
            "type": "markdown",
            "title": t("card_plan_decision"),
            "content": _fill(
                _DECISION_TEMPLATE,
                {
                    "E": explanation,
                    "NOW": now_line,
                    "LABEL_ACTION": t("plan_label_action"),
                    "FULL_ATTR": t("decision_full_attr"),
                    "ACTION_TEXTS": ", ".join(
                        f"'{a}': '{t('decision_action_' + a)}'"
                        for a in DECISION_ACTIONS
                    ),
                    "REASON_TEXTS": ", ".join(
                        f"'{c}': '{t('decision_reason_' + c)}'"
                        for c in DECISION_REASON_CODES
                    ),
                    "REASON_OTHER": t("decision_reason_other"),
                    "EXECUTED_PREFIX": t("decision_executed_prefix"),
                    "PLANNED_LINE": t("decision_planned_line"),
                    "EXECUTED_REASONS": ", ".join(
                        f"'{c}': '{t('decision_not_executable_reason_' + c)}'"
                        for c in DECISION_NOT_EXECUTABLE_CODES
                    ),
                    "VALUES": _value_map(t),
                    "NOT_CALC": t("decision_not_calculated"),
                    "LABEL_ALT": t("plan_label_alternative"),
                    "LABEL_BENEFIT": t("plan_label_benefit"),
                    "LABEL_MODE": t("plan_label_recovery_mode"),
                    "LABEL_LEVEL": t("plan_label_reserve_level"),
                    "LABEL_SOURCE": t("plan_label_level_source"),
                    "REASON": reason_line,
                },
            ),
        }
    upcoming = None
    if plan is not None:
        upcoming = {
            "type": "markdown",
            "title": t("card_plan_upcoming"),
            "content": _fill(
                _UPCOMING_TEMPLATE,
                {
                    "E": plan,
                    "STEP": PLAN_STEP_MINUTES_ATTR,
                    "QUARTERS": PLAN_QUARTERS_ATTR,
                    "MAX": str(UPCOMING_ACTIONS),
                    "GRID": t("plan_action_charge_grid"),
                    "PV": t("plan_action_charge_pv"),
                    "DISCHARGE": t("plan_action_discharge"),
                    "EXPORT": t("plan_action_export"),
                    "SELF_CONSUME": t("plan_action_self_consume"),
                    "NONE": t("plan_no_actions"),
                    "REASON_TEXTS": ", ".join(
                        f"'{c}': '{t('decision_reason_' + c)}'"
                        for c in DECISION_REASON_CODES
                    ),
                    "REASON_OTHER": t("decision_reason_other"),
                    "NOT_CALC": t("decision_not_calculated"),
                    "SOC": t("plan_label_soc_expected"),
                    "RESERVE": PLAN_RESERVE_ATTR,
                    "LABEL_RESERVE": t("plan_label_reserve_floor"),
                    "READBACK": (
                        ""
                        if explanation is None
                        else _fill(
                            _READBACK_LINE,
                            {
                                "X": explanation,
                                "LABEL_READBACK": t("plan_label_reserve_readback"),
                            },
                        )
                    ),
                },
            ),
        }
    plan_vs_executed = None
    if plan is not None:
        plan_vs_executed = {
            "type": "markdown",
            "title": t("card_plan_vs_executed"),
            "content": _fill(
                _PLAN_VS_EXECUTED_TEMPLATE,
                {
                    "E": plan,
                    "ATTR": PLAN_VS_EXECUTED_ATTR,
                    "ROWS": str(PLAN_VS_EXECUTED_ROWS),
                    "QUARTER": t("plan_vs_executed_quarter"),
                    "PLANNED": t("plan_vs_executed_planned"),
                    "EXECUTED": t("plan_vs_executed_executed"),
                    "NONE": t("plan_vs_executed_none"),
                },
            ),
        }
    blocked = None
    if reason is not None:
        blocked = {
            "type": "conditional",
            "conditions": [
                {
                    "condition": "state",
                    "entity": reason,
                    "state": BLOCKED_UNCONFIRMED_TARIFFS,
                }
            ],
            "card": {
                "type": "markdown",
                "title": t("card_plan_blocked"),
                "content": t("plan_blocked_warning"),
            },
        }
    prices = _entities(
        [
            found
            for found in (
                e(const.SENSOR_IMPORT_PRICE),
                e(const.SENSOR_EXPORT_PRICE),
                e(const.SENSOR_BATTERY_PLANNED_POWER) if has_battery else None,
            )
            if found is not None
        ],
        t("card_plan_prices"),
    )
    return [
        decision,
        upcoming,
        plan_vs_executed,
        blocked,
        _fallback_card(explanation, t),
        prices,
    ]


#: Maps a sensor key to the registry entity id, or ``None`` when absent.
Resolver = Callable[[str], str | None]


def resolve_entity_id(
    registry_entries: Iterable[Any], entry_id: str, key: str
) -> str | None:
    """Return the registry entity id for ``key`` of config entry ``entry_id``.

    ``registry_entries`` are the entity registry entries of the entry (from
    ``er.async_entries_for_config_entry``). The unique id of an integration
    entity is ``<entry_id>_<key>``; nothing is derived from names.
    """
    unique_id = f"{entry_id}_{key}"
    for entry in registry_entries:
        if entry.unique_id == unique_id:
            return entry.entity_id
    return None


def registry_resolver(registry_entries: Iterable[Any], entry_id: str) -> Resolver:
    """Return a :data:`Resolver` over a fixed snapshot of registry entries."""
    by_unique_id = {entry.unique_id: entry.entity_id for entry in registry_entries}

    def resolve(key: str) -> str | None:
        return by_unique_id.get(f"{entry_id}_{key}")

    return resolve


def _fallback_card(explanation: str | None, t: TitleLookup) -> dict[str, Any] | None:
    """The safe-fallback card: details if tariffs are unconfirmed, else a status."""
    if explanation is None:
        return None
    content = _fill(
        "{% if state_attr('@E@', 'tariffs_confirmed') == false %}"
        "@TEXT@\n\n**@L_STATUS@:** {{ state_attr('@E@', 'tariff_status') }}\n\n"
        "**@L_REASONS@:** {{ state_attr('@E@', 'gate_reasons') | join(', ') }}\n\n"
        "**@L_BEHAVIOUR@:** {{ state_attr('@E@', 'safe_behaviour') }}"
        "{% else %}@INACTIVE@{% endif %}",
        {
            "E": explanation,
            "INACTIVE": t("fallback_inactive_text"),
            "TEXT": t("fallback_active_text"),
            "L_STATUS": t("fallback_label_status"),
            "L_REASONS": t("fallback_label_reasons"),
            "L_BEHAVIOUR": t("fallback_label_behaviour"),
        },
    )
    return {"type": "markdown", "title": t("card_fallback_active"), "content": content}


def _price_source_card(
    e: Callable[[str], str | None], t: TitleLookup
) -> dict[str, Any] | None:
    """A note shown only while the horizon holds forecast quarters (#1422)."""
    price = e(const.SENSOR_IMPORT_PRICE)
    if price is None:
        return None
    note = t("card_price_source_note")
    return {
        "type": "markdown",
        "content": (
            f"{{% if state_attr('{price}', 'forecast_quarters') | int(0) > 0 %}}"
            f"{note}{{% endif %}}"
        ),
    }


def _source_notes(entity: str | None, t: TitleLookup) -> list[dict[str, Any] | None]:
    """Plain-language notes shown while ``entity`` is unknown or unavailable.

    One conditional card per state (HA ANDs the conditions of one card). With
    no registry entity there is nothing to watch, so no note is built.
    """
    if entity is None:
        return []
    return [
        {
            "type": "conditional",
            "conditions": [{"condition": "state", "entity": entity, "state": state}],
            "card": {"type": "markdown", "content": t("note_source_unavailable")},
        }
        for state in ("unknown", "unavailable")
    ]


def _entities(ids: list[str], title: str) -> dict[str, Any] | None:
    return {"type": "entities", "title": title, "entities": ids} if ids else None


def _device_card(device: DeviceView, t: TitleLookup) -> dict[str, Any] | None:
    """One entities card per device: its own name, function and entity ids.

    The ids are the literal ones from the discovery snapshot, used as given.
    """
    if not device.entity_ids:
        return None
    key = _FUNCTION_TITLES.get(device.function)
    certain = device.confidence == "certain" or device.confidence == "likely"
    label = t(key) if key is not None and certain else t("device_function_unknown")
    return {
        "type": "entities",
        "title": device.name,
        "entities": [
            {"type": "section", "label": label},
            *device.entity_ids,
        ],
    }


def _devices_view(
    devices: tuple[DeviceView, ...], t: TitleLookup
) -> dict[str, Any] | None:
    """The devices view: one section per area (by name, no area last)."""
    by_area: dict[str | None, list[DeviceView]] = {}
    for device in devices:
        area = (device.area or "").strip() or None
        by_area.setdefault(area, []).append(device)
    order = sorted((a for a in by_area if a is not None), key=lambda a: (a.lower(), a))
    if None in by_area:
        order.append(None)
    sections = []
    for area in order:
        members = sorted(by_area[area], key=lambda d: (d.name.lower(), d.name))
        cards = [c for c in (_device_card(d, t) for d in members) if c is not None]
        if not cards:
            continue
        heading = t("devices_no_area") if area is None else area
        sections.append(
            _section([{"type": "markdown", "content": f"## {heading}"}, *cards])
        )
    if not sections:
        return None
    return {
        "type": "sections",
        "title": t("view_devices"),
        "path": "devices",
        "icon": "mdi:devices",
        "sections": sections,
    }


def _gauge(entity: str | None, name: str, maximum: int) -> dict[str, Any] | None:
    if entity is None:
        return None
    return {
        "type": "gauge",
        "entity": entity,
        "name": name,
        "min": 0,
        "max": maximum,
    }


def _eur_line(
    entity: str,
    attr: str,
    label: str,
    t: TitleLookup,
    minutes_entity: str | None = None,
    stored: str | None = None,
    stored_entity: str | None = None,
) -> str:
    """One ``label: € x,xx (voorlopig)`` line for an open period.

    A value of exactly 0 while ``incomplete_minutes`` (read from
    ``minutes_entity``, default ``entity``) is above 0 is not a measurement yet:
    it shows a dash and a short reason. A missing attribute shows a dash. With
    ``stored`` the line is the sum of ``attr`` and the stored value ``stored``
    of ``stored_entity`` (a dash when either is missing).
    """
    money = _money_expr("v", t("number_locale"))
    marker = t("six_not_final")
    reason = f"{_DASH} {t('net_return_no_figures')}"
    minutes = minutes_entity or entity
    ok = "v is number and v is not boolean"
    head = f"{{% set v = state_attr('{entity}', '{attr}') %}}"
    if stored is not None:
        head += f"{{% set s = state_attr('{stored_entity}', '{stored}') %}}"
        head += (
            f"{{% set v = (v + s) if ({ok} and s is number and s is not boolean)"
            " else none %}"
        )
    return (
        f"{head}"
        f"{{% set m = state_attr('{minutes}', 'incomplete_minutes') %}}"
        f"{label}: {{{{ ('{reason}' if (v == 0 and m is number and m > 0)"
        f" else {money} ~ ' {marker}') if ({ok})"
        f" else '{_DASH}' }}}}"
    )


#: The figure a top card shares with the six-figure table: read as
#: ``<scope>_net_return_eur`` from the ``net_return_after_wear`` attributes.
_NET_RETURN_SHARED_FIGURE = "net_return_eur"


def _net_return_card(
    entity: str | None,
    t: TitleLookup,
    title_key: str,
    cash_key: str,
    stored_key: str,
    total_key: str,
    sentence_key: str | None = None,
    *,
    six_entity: str | None = None,
    scope: str = "today",
) -> dict[str, Any] | None:
    """Markdown card: cash result, stored value and total of an open period.

    One source per figure: the cash result is the six-figure ``net_return_eur``
    of the same scope (``<scope>_net_return_eur`` of ``six_entity``), so the
    card and the six-figure table show the same number. The stored value
    (``soc_revaluation_eur`` of the period sensor) is a different definition,
    a theoretical value and not cash, so it stays its own labelled line; the
    total is the sum of those two lines. Without ``six_entity`` the cash and
    total lines are left out.
    """
    if entity is None:
        return None
    parts = [f"**{t(title_key)}**"]
    cash_attr = f"{scope}_{_NET_RETURN_SHARED_FIGURE}"
    if six_entity is not None:
        parts.append(
            _eur_line(six_entity, cash_attr, t(cash_key), t, minutes_entity=entity)
        )
    parts.append(_eur_line(entity, "soc_revaluation_eur", t(stored_key), t))
    if six_entity is not None:
        parts.append(
            _eur_line(
                six_entity,
                cash_attr,
                t(total_key),
                t,
                minutes_entity=entity,
                stored="soc_revaluation_eur",
                stored_entity=entity,
            )
        )
    if sentence_key is not None:
        parts.append(t(sentence_key))
    return {"type": "markdown", "content": "\n\n".join(parts)}


def _net_return_today_card(
    entity: str | None, t: TitleLookup, six_entity: str | None = None
) -> dict[str, Any] | None:
    """Net return of the open day, with the cost sentence."""
    return _net_return_card(
        entity,
        t,
        "card_net_return_today",
        "net_return_today_cash",
        "net_return_today_stored",
        "net_return_today_total",
        "net_return_today_sentence",
        six_entity=six_entity,
        scope="today",
    )


def _net_return_year_card(
    entity: str | None, t: TitleLookup, six_entity: str | None = None
) -> dict[str, Any] | None:
    """Net return of the open year: a markdown card, not a truncating tile.

    The cash result reads the six-figure ``year_net_return_eur`` (euro notation,
    full title), so the card and the six-figure table share one source.
    """
    return _net_return_card(
        entity,
        t,
        "card_net_return_year",
        "net_return_year_cash",
        "net_return_year_stored",
        "net_return_year_total",
        "net_return_year_sentence",
        six_entity=six_entity,
        scope="year",
    )


def _net_return_month_card(
    entity: str | None, t: TitleLookup, six_entity: str | None = None
) -> dict[str, Any] | None:
    """Net return of the open month (no cost sentence: it says 'today')."""
    return _net_return_card(
        entity,
        t,
        "card_net_return_month",
        "net_return_month_cash",
        "net_return_month_stored",
        "net_return_month_total",
        six_entity=six_entity,
        scope="month",
    )


def _history(ids: list[str], title: str, hours: int = 24) -> dict[str, Any] | None:
    if not ids:
        return None
    return {
        "type": "history-graph",
        "title": title,
        "hours_to_show": hours,
        "entities": ids,
    }


def _section(cards: list[dict[str, Any]]) -> dict[str, Any]:
    return {"type": "grid", "cards": cards}


_BOILER_PLAN_TEMPLATE = (
    "{% set rows = state_attr('@E@', 'plan_rows') | default([], true) %}\n"
    "{% for day in ['today', 'tomorrow'] %}"
    "**{{ '@TODAY@' if day == 'today' else '@TOMORROW@' }}**\n"
    "{% set ns = namespace(n=0) %}"
    "{% for r in rows if r['day'] == day %}{% set ns.n = ns.n + 1 %}"
    "- {{ r['start'] }}\u2013{{ r['end'] }}, "
    "{% if r['from_c'] is number and r['to_c'] is number %}"
    "{{ '%.0f' | format(r['from_c']) }}\u2192{{ '%.0f' | format(r['to_c']) }} \u00b0C, "
    "{% endif %}"
    "{{ '%.2f' | format(r['kwh']) }} kWh, "
    "{{ '%.3f' | format(r['price_eur_kwh']) }} EUR/kWh, "
    "{{ '@SUN@' if r['reason'] == 'sun' else "
    "('@LEGIONELLA@' if r['reason'] == 'legionella' else '@CHEAP@') }}\n"
    "{% endfor %}"
    "{% if ns.n == 0 %}- @NONE@\n{% endif %}\n"
    "{% endfor %}"
    "{% set actual = state_attr('@E@', 'actual_kwh_today') %}"
    "{% set planned = states('@E@') %}"
    "@LABEL_PLANNED@: "
    "{{ planned if planned not in ['unknown', 'unavailable'] else '-' }} kWh"
    "{% if actual is number %}, @LABEL_ACTUAL@: {{ '%.2f' | format(actual) }} kWh"
    "{% endif %}"
)


def _boiler_cards(
    profile: InstallationProfile, e: Callable[[str], str | None], t: TitleLookup
) -> list[dict[str, Any] | None]:
    """The boiler card (#3238): temperature and next run, plus the plan when on.

    One flag per entity: the next-run sensor needs ``has_boiler``, the plan
    sensor ``has_boiler_plan`` and the temperature a configured entity.
    """
    ids = [
        found
        for found in (
            profile.boiler_temperature_entity or None,
            e(const.SENSOR_BOILER_LEGIONELLA_NEXT),
        )
        if found is not None
    ]
    cards: list[dict[str, Any] | None] = [_entities(ids, t("card_boiler"))]
    plan = e(const.SENSOR_EXPECTED_BOILER) if profile.has_boiler_plan else None
    if plan is not None:
        cards.append(
            {
                "type": "markdown",
                "title": t("card_boiler_plan"),
                "content": _fill(
                    _BOILER_PLAN_TEMPLATE,
                    {
                        "E": plan,
                        "TODAY": t("boiler_day_today"),
                        "TOMORROW": t("boiler_day_tomorrow"),
                        "SUN": t("boiler_reason_sun"),
                        "LEGIONELLA": t("boiler_reason_legionella"),
                        "CHEAP": t("boiler_reason_cheap_hour"),
                        "NONE": t("boiler_no_heating"),
                        "LABEL_PLANNED": t("boiler_label_planned"),
                        "LABEL_ACTUAL": t("boiler_label_actual"),
                    },
                ),
            }
        )
    return cards


def build_dashboard(
    profile: InstallationProfile,
    resolve: Resolver | None = None,
    language: str | None = "en",
    titles: TitleLookup | None = None,
) -> dict[str, Any]:
    """Return the Lovelace config for ``profile`` (absent equipment: no view).

    Every entity id comes from ``resolve`` (see :func:`registry_resolver`). A key
    that does not resolve is skipped, a card left without entities is dropped,
    and a view left without cards is dropped. Without a resolver nothing
    resolves, so the result has no views.

    Every title comes from :data:`~.titles.TITLES` for ``language`` (``nl`` or
    ``en``; anything else is English). ``titles`` replaces the lookup (tests).
    """
    t: TitleLookup = titles or title_lookup(language)
    resolver: Resolver = resolve or (lambda _key: None)

    def e(key: str) -> str | None:
        found = resolver(key)
        if found is None:
            _LOGGER.debug("Dashboard: no registry entity for key %s, skipped", key)
        return found

    def keys(*names: str) -> list[str]:
        return [found for found in map(e, names) if found is not None]

    views: list[tuple[str, str, str, list[dict[str, Any] | None]]] = []

    # Plan and decisions.
    views.append(
        (
            "plan",
            t("view_plan"),
            "mdi:calendar-clock",
            _plan_cards(e, t, profile.has_battery),
        )
    )

    # Energy flows.
    flows = [const.SENSOR_HOUSE_LOAD_POWER, const.SENSOR_GRID_POWER]
    if profile.has_pv:
        flows.append(const.SENSOR_SOLAR_POWER)
    if profile.has_battery:
        flows.append(const.SENSOR_BATTERY_POWER)
    # Measured values only: forecasts live in the expectations view.
    cards = [_history(keys(*flows), t("card_power_flows"))]
    if profile.has_battery:
        cards.append(_gauge(e(const.SENSOR_BATTERY_SOC), t("card_battery"), 100))
    cards += _source_notes(e(const.SENSOR_GRID_POWER), t)
    views.append(("flows", t("view_flows"), "mdi:transmission-tower", cards))

    # Expectations today and tomorrow.
    # Per day: house (without EV), EV (only with an EV) and the total.
    # The EV day sensors exist only with EV planning (#2125).
    ev_expected = profile.has_ev and profile.ev_planning
    expected = [const.SENSOR_EXPECTED_BASE_TODAY]
    if ev_expected:
        expected.append(const.SENSOR_EXPECTED_EV_TODAY)
    expected.append(const.SENSOR_EXPECTED_LOAD_TODAY)
    # The airco sensors exist with an airco role; without one the resolver
    # finds no entity and ``keys`` leaves them out.
    expected.append(const.SENSOR_EXPECTED_AIRCO_TODAY)
    expected.append(const.SENSOR_EXPECTED_BASE_TOMORROW)
    if ev_expected:
        expected.append(const.SENSOR_EXPECTED_EV_TOMORROW)
    expected.append(const.SENSOR_EXPECTED_AIRCO_TOMORROW)
    expected += [
        const.SENSOR_EXPECTED_LOAD_TOMORROW,
        const.SENSOR_EXPECTED_BASE,
        const.SENSOR_EXPECTED_NET_IMPORT,
        const.SENSOR_EXPECTED_NET_EXPORT,
        const.SENSOR_EXPECTED_ENERGY_COST,
    ]
    if profile.has_pv:
        expected.append(const.SENSOR_EXPECTED_PV)
    views.append(
        (
            "expectations",
            t("view_expectations"),
            "mdi:calendar-today",
            [
                _entities(keys(*expected), t("card_expected_today_tomorrow")),
                *_expected_ev_cards(e, t, ev_expected),
                *_energy_cards(e, t),
            ],
        )
    )

    if profile.has_pv:
        views.append(
            (
                "solar",
                t("view_solar"),
                "mdi:solar-power",
                [
                    _history(
                        keys(const.SENSOR_SOLAR_POWER),
                        t("card_solar_production"),
                    ),
                    _entities(keys(const.SENSOR_EXPECTED_PV), t("card_solar_forecast")),
                    *_source_notes(e(const.SENSOR_SOLAR_POWER), t),
                ],
            )
        )

    if profile.has_battery:
        views.append(
            (
                "battery",
                t("view_battery"),
                "mdi:battery-charging",
                [
                    _entities(
                        keys(
                            const.SENSOR_NEXT_PLANNED_ACTION,
                            const.SENSOR_ECONOMIC_ACTION,
                            const.SENSOR_BATTERY_PLANNED_POWER,
                            const.SENSOR_BATTERY_USABLE_ENERGY,
                            const.SENSOR_MINIMUM_SOC_FORECAST,
                        ),
                        t("card_battery_plan"),
                    ),
                    _history(
                        keys(const.SENSOR_BATTERY_SOC),
                        t("card_battery_soc_measured"),
                    ),
                    _history(
                        keys(const.SENSOR_BATTERY_PLANNED_POWER),
                        t("card_battery_power_planned"),
                    ),
                    *_source_notes(e(const.SENSOR_BATTERY_SOC), t),
                ],
            )
        )

    if profile.has_ev and profile.ev_planning:
        views.append(
            (
                "ev",
                t("view_ev"),
                "mdi:ev-station",
                [
                    _entities(
                        keys(const.SENSOR_EV_STATUS, const.SENSOR_EV_CONNECTION_STATUS),
                        t("card_ev_status"),
                    ),
                    _entities(
                        keys(
                            const.SENSOR_EV_CHARGE_PLAN,
                            const.SENSOR_EV_EXPECTED_SOC_AT_DEPARTURE,
                            const.SENSOR_EV_DECISION_REASON,
                            const.SENSOR_EXPECTED_EV,
                        ),
                        t("card_ev_charge_plan"),
                    ),
                    _entities(
                        keys(const.SENSOR_EV_EXPECTED_COST),
                        t("card_ev_expected_cost"),
                    ),
                    _ev_plan_status_card(e, t),
                    *_source_notes(e(const.SENSOR_EV_CHARGE_PLAN), t),
                ],
            )
        )

    thermal = []
    if profile.has_heating_cooling:
        thermal.append(const.SENSOR_EXPECTED_HEATING_COOLING)
    if profile.has_boiler_plan:
        thermal.append(const.SENSOR_EXPECTED_BOILER)
    thermal_cards: list[dict[str, Any] | None] = []
    if thermal:
        thermal_cards.append(_entities(keys(*thermal), t("card_expected_demand")))
    if profile.has_boiler:
        thermal_cards.extend(_boiler_cards(profile, e, t))
    if thermal_cards:
        views.append(("thermal", t("view_thermal"), "mdi:thermometer", thermal_cards))

    views.append(
        (
            "prices",
            t("view_prices"),
            "mdi:currency-eur",
            [
                _entities(
                    keys(
                        const.SENSOR_IMPORT_PRICE,
                        const.SENSOR_EXPORT_PRICE,
                        *(
                            (const.SENSOR_NG_START_ADVICE_TIME,)
                            if profile.has_start_advice
                            else ()
                        ),
                    ),
                    t(
                        "card_prices_start_advice"
                        if profile.has_start_advice
                        else "card_prices"
                    ),
                ),
                _price_source_card(e, t),
                _history(
                    keys(const.SENSOR_IMPORT_PRICE, const.SENSOR_EXPORT_PRICE),
                    t("card_prices"),
                ),
            ],
        )
    )

    six_entity = e(const.SENSOR_NET_RETURN_AFTER_WEAR)
    financial = [
        _net_return_today_card(e(const.SENSOR_NG_NET_RETURN_TODAY), t, six_entity),
        _net_return_month_card(e(const.SENSOR_NG_NET_RETURN_MONTH), t, six_entity),
        _net_return_year_card(e(const.SENSOR_NG_NET_RETURN_YEAR), t, six_entity),
    ]
    payback_rows = []
    for key, label, flag in _PAYBACK_ROWS:
        if not (flag is None or getattr(profile, flag)):
            continue
        if (entity := e(key)) is None:
            continue
        payback_rows.append(
            _fill(
                _PAYBACK_ROW,
                {
                    "LABEL": t(label),
                    "E": entity,
                    "NO_REASON": t("payback_no_reason"),
                    "REASON_MAP": _payback_reason_map(t),
                    "YEARS": t("payback_years"),
                    "VALUE": _decimal_state_expr(entity, t("number_locale")),
                },
            )
        )
        if key == const.SENSOR_PAYBACK_BOILER:
            payback_rows.append(
                _fill(
                    _PAYBACK_CONTROL_ROW,
                    {
                        "LABEL": t("payback_control"),
                        "E": entity,
                        "ACTIVE": t("payback_control_active"),
                        "SHADOW": t("payback_control_shadow"),
                        "NOT_EXECUTED": t("payback_control_not_executed"),
                    },
                )
            )
    if payback_rows:
        financial.append(
            {
                "type": "markdown",
                "title": t("card_payback"),
                "content": "\n\n".join(payback_rows),
            }
        )
    financial.extend(
        _investment_card(entity, label, t)
        for key, label, flag in _INVESTMENT_CARDS
        if getattr(profile, flag) and (entity := e(key)) is not None
    )
    if six_entity is not None:
        financial.append(_six_figures_card(six_entity, t))
        financial.append(_missing_days_card(six_entity, t))
        financial.append(_comparison_card(six_entity, t))
    if profile.has_battery:
        financial.append(_savings_basis_card(e, t))
        if (wear_card := _battery_wear_card(e, t)) is not None:
            financial.append(wear_card)
    views.append(("financial", t("view_financial"), "mdi:cash", financial))

    safety = []
    if profile.has_battery:
        explanation = e(const.SENSOR_NG_DECISION_EXPLANATION)
        reserve_state = e(const.SENSOR_EMERGENCY_RESERVE_PERCENT)
        if explanation is not None:
            floor = _fill(
                _FLOOR_TEMPLATE,
                {
                    "E": explanation,
                    "LABEL_LEVEL": t("plan_label_reserve_level"),
                    "LABEL_RULE": t("plan_label_reserve_rule"),
                    "UNAVAILABLE": t("reserve_floor_unavailable"),
                    "LABEL_READBACK": t("plan_label_reserve_readback"),
                    "LABEL_WRITE_FLOOR": t("plan_label_write_floor"),
                    "EMERGENCY": (
                        ""
                        if reserve_state is None
                        else _fill(
                            _FLOOR_EMERGENCY_LINE,
                            {
                                "R": reserve_state,
                                "LABEL_EMERGENCY": t("plan_label_reserve_emergency"),
                            },
                        )
                    ),
                    "VALUES": _value_map(t),
                },
            )
            safety.append(
                {"type": "markdown", "title": t("card_reserve_floor"), "content": floor}
            )
            if reserve_state is not None:
                safety.append(
                    {
                        "type": "markdown",
                        "title": t("card_recovery"),
                        "content": _fill(
                            _RECOVERY_TEMPLATE,
                            {
                                "E": explanation,
                                "R": reserve_state,
                                "LABEL_MODE": t("plan_label_recovery_mode"),
                                "LABEL_LEVEL": t("plan_label_reserve_level"),
                                "LABEL_SOURCE": t("plan_label_level_source"),
                                "VALUES": _value_map(t),
                                "OFF": t("recovery_reserve_off"),
                                "ARMED": t("recovery_reserve_armed"),
                                "RAISED": t("recovery_reserve_raised"),
                            },
                        ),
                    }
                )
        safety.append(
            _entities(
                keys(
                    const.SENSOR_EMERGENCY_RESERVE_PERCENT,
                    const.SENSOR_EMERGENCY_RESERVE_KWH,
                    const.SENSOR_EMERGENCY_RESERVE_REASON,
                ),
                t("card_emergency_reserve"),
            )
        )
        reason_entity = e(const.SENSOR_EMERGENCY_RESERVE_REASON)
        if reason_entity is not None:
            # Level, reason code and the reserve guard come from the
            # reason sensor's attributes (no extra entities).
            safety.append(
                {
                    "type": "markdown",
                    "title": t("card_reserve_status"),
                    "content": _fill(
                        _RESERVE_STATUS_TEMPLATE,
                        {
                            "E": reason_entity,
                            "LABEL_LEVEL": t("reserve_row_level"),
                            "LABEL_REASON": t("reserve_row_reason"),
                            "LABEL_GUARD": t("reserve_row_guard"),
                            "LABEL_MODE": t("reserve_row_dispatch_mode"),
                        },
                    ),
                }
            )
    if profile.has_outage_management:
        safety.append(_entities(keys(*_OUTAGE_KEYS), t("card_outage_management")))
    if safety:
        views.append(("reserve", t("view_reserve"), "mdi:shield-home", safety))

    learning = [_entities(keys(const.SENSOR_FORECAST_RELIABILITY), t("card_learning"))]
    reliability = e(const.SENSOR_FORECAST_RELIABILITY)
    if reliability is not None:
        # While the sensor has no value, show the reason it publishes (#2284).
        learning.append(
            {
                "type": "markdown",
                "content": _fill(
                    _PAYBACK_ROW,
                    {
                        "LABEL": t("learning_reliability"),
                        "E": reliability,
                        "NO_REASON": t("learning_no_reason"),
                        "REASON_MAP": "",
                        "YEARS": "%",
                        "VALUE": f"states('{reliability}')",
                    },
                ),
            }
        )
    views.append(("learning", t("view_learning"), "mdi:school", learning))

    status = keys(_SYSTEM_STATUS_KEY, _PROBLEM_KEY)
    views.append(
        (
            "status",
            t("view_status"),
            "mdi:heart-pulse",
            [_entities(status, t("card_system_status"))],
        )
    )

    built = []
    for path, title, icon, maybe_cards in views:
        cards = [card for card in maybe_cards if card is not None]
        if not cards:
            _LOGGER.debug("Dashboard: view %s has no resolvable card, dropped", path)
            continue
        built.append(
            {
                "type": "sections",
                "title": title,
                "path": path,
                "icon": icon,
                "sections": [_section([card]) for card in cards],
            }
        )
    devices_view = _devices_view(profile.devices, t)
    if devices_view is not None:
        # After the reserve view, before learning: no existing path moves.
        at = next(
            (i for i, v in enumerate(built) if v["path"] == "learning"), len(built)
        )
        built.insert(at, devices_view)
    return {"title": t("dashboard"), "views": built}


def config_hash(config: dict[str, Any]) -> str:
    """Return the sha256 of the canonical JSON of ``config``."""
    canonical = json.dumps(
        config, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
