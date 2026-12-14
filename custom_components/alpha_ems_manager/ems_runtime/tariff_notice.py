"""Repair issue while the tariffs are unconfirmed (notification only).

Raised when the runner's tariff assessment is unconfirmed and deleted when it is
confirmed again. It creates and deletes one Home Assistant repair issue and
writes nothing to the device; the issue registry is not a write site of
``tests/test_ems_write_sites.py``. The text names the missing items only, never
an amount. Other notices of the price chain (for example both price sources
down) add their own issue id and state key; they share nothing but this pattern.

The issue is fixable (with the supplier confirmation flow of ``repairs.py``)
only when every reason is a supplier-profile reason. It stays ONE global issue:
its state lives in ``hass.data``, not per config entry. With several entries the
issue ``data`` holds the entry id of the most recent sync that raised or changed
it, and the flow acts on that entry only.
"""

from __future__ import annotations

from typing import Any

from homeassistant.helpers import issue_registry as ir

from ..const import DOMAIN
from ..ems.tariffs.assessment import TariffAssessment

ISSUE_ID = "tariffs_unconfirmed"
# Translation key of the fixable variant (a fixable issue carries a fix flow and
# no plain description in the translations).
FIXABLE_TRANSLATION_KEY = "tariffs_unconfirmed_supplier"
NOTICE_ISSUE_ID = "tariffs_unconfirmed_notice"
_LAST_KEY = f"{DOMAIN}_tariffs_unconfirmed_issue_state"
_LAST_NOTICE_KEY = f"{DOMAIN}_tariffs_unconfirmed_notice_state"

#: Reason code -> item name per language (names only, no amounts).
_NAMES: dict[str, dict[str, str]] = {
    "missing_energy_tax": {"en": "energy tax", "nl": "energiebelasting"},
    "missing_vat": {"en": "VAT", "nl": "btw"},
    "no_tariff_options": {
        "en": "tariff settings",
        "nl": "tariefinstellingen",
    },
    "import_equals_export": {
        "en": "separate import and export price",
        "nl": "aparte inkoop- en terugleverprijs",
    },
}
_SUPPLIER = {"en": "supplier terms", "nl": "leveranciersvoorwaarden"}
_NO_ASSESSMENT = {"en": "tariff assessment", "nl": "tariefbeoordeling"}
_SUPPLIER_REASON = "unconfirmed_supplier_profile"
_PREFIX = "unconfirmed_supplier_profile:"


def is_supplier_reason(code: str) -> bool:
    """Whether ``code`` is exactly the bare or kind-suffixed supplier reason."""
    return code == _SUPPLIER_REASON or code.startswith(_PREFIX)


def missing_items(reasons: tuple[str, ...], language: str = "en") -> str:
    """The missing items by name, comma-joined; unknown codes show as terms."""
    lang = "nl" if language.lower().startswith("nl") else "en"
    names: list[str] = []
    for code in reasons:
        if code.startswith(_PREFIX):
            kind = code[len(_PREFIX) :].replace("_", " ")
            name = f"{_SUPPLIER[lang]} ({kind})"
        else:
            name = _NAMES.get(code, {}).get(lang) or code.replace("_", " ")
        if name not in names:
            names.append(name)
    return ", ".join(names) if names else _NO_ASSESSMENT[lang]


def sync_tariff_issue(coord: Any, assessment: TariffAssessment | None) -> None:
    """Raise or delete ``tariffs_unconfirmed``; only acts when the state changes.

    ``None`` (no assessment yet) counts as unconfirmed, like in the selector.
    """
    hass = getattr(coord, "hass", None)
    if hass is None:
        return
    _sync_notice(hass, assessment)
    unconfirmed = assessment is None or not assessment.confirmed
    reasons = () if assessment is None else assessment.reasons
    entry_id = getattr(getattr(coord, "entry", None), "entry_id", None)
    fixable = (
        unconfirmed
        and bool(reasons)
        and bool(entry_id)
        and all(is_supplier_reason(r) for r in reasons)
    )
    if not fixable:
        entry_id = None
    state = (True, reasons, fixable, entry_id) if unconfirmed else (False, ())
    if hass.data.get(_LAST_KEY) == state:
        return
    hass.data[_LAST_KEY] = state
    if unconfirmed:
        language = getattr(getattr(hass, "config", None), "language", "en") or "en"
        ir.async_create_issue(
            hass,
            DOMAIN,
            ISSUE_ID,
            is_fixable=fixable,
            data=(
                {"entry_id": entry_id, "missing": missing_items(reasons, language)}
                if fixable
                else None
            ),
            severity=ir.IssueSeverity.WARNING,
            translation_key=FIXABLE_TRANSLATION_KEY if fixable else ISSUE_ID,
            translation_placeholders={"missing": missing_items(reasons, language)},
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, ISSUE_ID)


def _sync_notice(hass: Any, assessment: TariffAssessment | None) -> None:
    """Raise or delete the non-blocking notice for unconfirmed fixed amounts."""
    notices = () if assessment is None else assessment.notices
    previous = hass.data.get(_LAST_NOTICE_KEY, ())
    if previous == notices:
        return
    hass.data[_LAST_NOTICE_KEY] = notices
    if notices:
        language = getattr(getattr(hass, "config", None), "language", "en") or "en"
        ir.async_create_issue(
            hass,
            DOMAIN,
            NOTICE_ISSUE_ID,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=NOTICE_ISSUE_ID,
            translation_placeholders={"missing": missing_items(notices, language)},
        )
    elif previous:
        ir.async_delete_issue(hass, DOMAIN, NOTICE_ISSUE_ID)
