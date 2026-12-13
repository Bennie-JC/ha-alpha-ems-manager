"""Redacted export of an ``InstallationProfile`` for the diagnostics download.

The repository is public and diagnostics are posted in issues, so the export
never carries entity ids, device names, serials, firmware strings or any
discovered value. It is built from allow-listed keys only: per field the
confidence, the source kind, the confirmation flags and whether a value is
present, plus category counts and the pending confirmations.

Identifiers (``ref``, ``*_entity`` values and source refs) become stable
placeholders ``entity_1``, ``entity_2``, ... numbered in the order of the
profile's deterministic ``to_dict()`` traversal, so the same profile always
gives the same output. Nothing is hashed and nothing is random.
"""

from __future__ import annotations

from typing import Any

from .profile import InstallationProfile

#: Keys copied from a discovered field (``Discovered.to_dict()`` keys).
_FIELD_FLAGS = ("confidence", "needs_confirmation", "safety_critical")


class _Placeholders:
    """Hand out ``entity_N`` per distinct identifier, in first-seen order."""

    def __init__(self) -> None:
        self._seen: dict[str, str] = {}

    def __call__(self, identifier: Any) -> str | None:
        if not isinstance(identifier, str) or not identifier:
            return None
        if identifier not in self._seen:
            self._seen[identifier] = f"entity_{len(self._seen) + 1}"
        return self._seen[identifier]


def _is_identifier_field(name: str) -> bool:
    return name == "ref" or name.endswith("_entity")


def _redact_field(name: str, found: dict[str, Any], placeholder: _Placeholders):
    """One discovered field: flags and source kind, never the value itself."""
    out: dict[str, Any] = {"has_value": found.get("value") is not None}
    for key in _FIELD_FLAGS:
        out[key] = found.get(key)
    source = found.get("source") or {}
    out["source"] = {"kind": source.get("kind"), "ref": placeholder(source.get("ref"))}
    if _is_identifier_field(name):
        out["value"] = placeholder(found.get("value"))
    return out


def _redact_item(item: dict[str, Any], placeholder: _Placeholders) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, value in item.items():
        if name == "ref":
            out[name] = placeholder(value)
        elif isinstance(value, dict):
            out[name] = _redact_field(name, value, placeholder)
        elif value is None:
            out[name] = None
    return out


def redacted_profile(profile: InstallationProfile) -> dict[str, Any]:
    """Redacted, JSON-serialisable view of ``profile`` safe to share publicly."""
    placeholder = _Placeholders()
    data = profile.to_dict()
    sections: dict[str, Any] = {}
    counts: dict[str, int] = {}
    for section, value in data.items():
        if section == "schema_version":
            continue
        if value is None:
            counts[section] = 0
            sections[section] = []
            continue
        items = value if isinstance(value, list) else [value]
        counts[section] = len(items)
        sections[section] = [_redact_item(item, placeholder) for item in items]
    return {
        "schema_version": data.get("schema_version"),
        "counts": counts,
        "sections": sections,
        "pending_confirmations": list(profile.confirmations_needed()),
    }
