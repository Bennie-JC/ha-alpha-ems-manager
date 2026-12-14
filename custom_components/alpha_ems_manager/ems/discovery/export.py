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


#: Confidence -> the score shown next to a role (the wizard uses the same map).
CONFIDENCE_SCORE: dict[str, float] = {"certain": 1.0, "likely": 0.7, "uncertain": 0.3}

#: Source kinds that mean the value was read back from earlier observation.
_LEARNED_KINDS = frozenset({"history", "learned"})


def evidence_origin(found: dict[str, Any]) -> str:
    """Return ``found``, ``learned`` or ``unconfirmed`` for one discovered field."""
    kind = str((found.get("source") or {}).get("kind") or "")
    if kind == "unconfirmed" or found.get("needs_confirmation"):
        return "unconfirmed"
    if kind in _LEARNED_KINDS:
        return "learned"
    return "found"


def is_asked(confidence: str, safety_critical: bool) -> bool:
    """True when the wizard must ask about a role.

    ``certain`` is never asked. ``likely`` is asked only for a safety-critical
    role; ``uncertain`` is always asked.
    """
    if confidence == "certain":
        return False
    if confidence == "likely":
        return bool(safety_critical)
    return True


def _role_evidence(
    section: str, name: str, found: dict[str, Any], placeholder: _Placeholders
) -> dict[str, Any]:
    confidence = found.get("confidence")
    safety = bool(found.get("safety_critical"))
    source = found.get("source") or {}
    return {
        "section": section,
        "field": name,
        "origin": evidence_origin(found),
        # Dots would read as an entity id (``domain.object``) in a shared dump.
        "source_kind": str(source.get("kind") or "").replace(".", "_") or None,
        "source_ref": placeholder(source.get("ref")),
        "confidence": confidence,
        "score": CONFIDENCE_SCORE.get(str(confidence), 0.0),
        "safety_critical": safety,
        "asked_in_wizard": is_asked(str(confidence), safety),
    }


def _evidence(data: dict[str, Any], placeholder: _Placeholders) -> list[dict[str, Any]]:
    """Per-role evidence in the profile's deterministic traversal order."""
    rows: list[dict[str, Any]] = []
    for section, value in data.items():
        if section == "schema_version" or value is None:
            continue
        items = value if isinstance(value, list) else [value]
        for index, item in enumerate(items):
            for name, found in item.items():
                if isinstance(found, dict) and found.get("value") is not None:
                    row = _role_evidence(section, name, found, placeholder)
                    row["index"] = index
                    rows.append(row)
    return rows


def redacted_profile(
    profile: InstallationProfile, *, with_evidence: bool = False
) -> dict[str, Any]:
    """Redacted, JSON-serialisable view of ``profile`` safe to share publicly.

    With ``with_evidence`` an ``evidence`` list is added: per role the origin
    (found, learned or unconfirmed), source kind, score and whether the wizard
    asks about it. References share the ``entity_N`` numbering of the sections.
    """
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
    out: dict[str, Any] = {
        "schema_version": data.get("schema_version"),
        "counts": counts,
        "sections": sections,
        "pending_confirmations": list(profile.confirmations_needed()),
    }
    if with_evidence:
        out["evidence"] = _evidence(data, placeholder)
    return out
