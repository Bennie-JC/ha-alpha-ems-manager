"""Repair issues for failed health checks.

Notification only: it creates and deletes Home Assistant repair issues and writes
nothing to the device. The issue registry is not a write site of
``tests/test_ems_write_sites.py``, so the safety checklist does not change.

One issue per failed check (``health_<group>_<check>``). A check that reports
several failures (one per sensor, say) still gets one issue: the worst severity
wins and the values of the results that share its ``fix_key`` are joined into
the placeholders. Raw codes and error text never reach the issue.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from homeassistant.helpers import issue_registry as ir

from ..const import DOMAIN
from ..ems.health.types import SEVERITY_OK, SEVERITY_PROBLEM, CheckResult

_TRACKED_KEY = f"{DOMAIN}_health_issue_ids"

#: Params that are plain words or numbers a person can read; every other param
#: (reason codes, provision names, check ids) is left out of the issue.
_PLACEHOLDERS = ("role", "unit", "entity", "terms", "residual_kwh", "duration_s")


def health_issue_id(group: str, check_id: str) -> str:
    """Issue id of one check."""
    return f"health_{group}_{check_id}"


def health_translation_key(fix_key: str) -> str:
    """Translation key of a fix key (``health.x`` becomes ``health_x``)."""
    return fix_key.replace(".", "_")


def _placeholders(results: list[CheckResult]) -> dict[str, str]:
    out: dict[str, str] = {}
    for name in _PLACEHOLDERS:
        values: list[str] = []
        for r in results:
            if name in r.params:
                text = str(r.params[name])
                if text not in values:
                    values.append(text)
        if values:
            out[name] = ", ".join(values)
    return out


def _sweep_registry(hass: Any, keep: Iterable[str]) -> None:
    """Delete stored ``health_*`` issues that are not in ``keep``.

    Home Assistant stores a non-persistent issue as an inactive stub and reloads
    it after a restart; only ``async_delete_issue`` removes it. The in-memory
    tracking is empty after a restart, so without this sweep such a stub stays.
    """
    keep = set(keep)
    for domain, issue_id in list(ir.async_get(hass).issues):
        if domain == DOMAIN and issue_id.startswith("health_") and issue_id not in keep:
            ir.async_delete_issue(hass, DOMAIN, issue_id)


def sync_health_issues(
    hass: Any, entry_id: str, results: Iterable[CheckResult]
) -> None:
    """Make the repair issues match ``results``.

    A check with a failing result owns one issue; a check that only reports ok
    results loses its issue, and so does a check that no longer reports at all.
    """
    by_issue: dict[str, list[CheckResult]] = {}
    for r in results:
        if r.severity != SEVERITY_OK:
            by_issue.setdefault(health_issue_id(r.group, r.check_id), []).append(r)
    tracked: dict[str, set[str]] = hass.data.setdefault(_TRACKED_KEY, {})
    if entry_id not in tracked:
        # First sync of this entry in this process (cold start or reload): drop
        # stale registry entries. Issue ids carry no entry id, so this is
        # integration-wide; another entry recreates its own at its next sync.
        _sweep_registry(hass, by_issue.keys())
    previous = tracked.get(entry_id, set())
    for issue_id in previous - by_issue.keys():
        ir.async_delete_issue(hass, DOMAIN, issue_id)
    for issue_id, failed in by_issue.items():
        worst = max(failed, key=lambda r: r.severity == SEVERITY_PROBLEM)
        same = [r for r in failed if r.fix_key == worst.fix_key]
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=(
                ir.IssueSeverity.ERROR
                if worst.severity == SEVERITY_PROBLEM
                else ir.IssueSeverity.WARNING
            ),
            translation_key=health_translation_key(worst.fix_key),
            translation_placeholders=_placeholders(same),
        )
    tracked[entry_id] = set(by_issue)


def clear_health_issues(hass: Any, entry_id: str) -> None:
    """Delete every health issue of the entry and forget them (entry unload)."""
    for issue_id in hass.data.get(_TRACKED_KEY, {}).pop(entry_id, set()):
        ir.async_delete_issue(hass, DOMAIN, issue_id)
