"""Pure recovery-mode resolver: active reserve level to recovery mode.

The mode follows the ACTIVE reserve level only (D-0304), through a fixed
table. The source is passed through for display and never takes part in the
choice, so a fallback source resolves to the mode of the reported level.
No Home Assistant imports and no I/O.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from ..emergency_reserve.types import RiskLevel


class RecoveryMode(StrEnum):
    NORMAL = "normal"
    ELEVATED_RISK = "elevated_risk"
    OUTAGE_IMMINENT = "outage_imminent"


@dataclass(frozen=True, slots=True)
class RecoveryModeInfo:
    mode: RecoveryMode
    level: RiskLevel
    source: str | None


RECOVERY_MODE_BY_LEVEL: dict[RiskLevel, RecoveryMode] = {
    RiskLevel.NORMAL: RecoveryMode.NORMAL,
    RiskLevel.WINTER: RecoveryMode.NORMAL,
    RiskLevel.ELEVATED: RecoveryMode.ELEVATED_RISK,
    RiskLevel.STORM: RecoveryMode.ELEVATED_RISK,
    RiskLevel.ANNOUNCED: RecoveryMode.OUTAGE_IMMINENT,
}


def resolve_recovery_mode(
    level: RiskLevel | None, source: str | None
) -> RecoveryModeInfo | None:
    """Return the mode, level and unchanged source, or None without a level."""
    if level is None:
        return None
    return RecoveryModeInfo(
        mode=RECOVERY_MODE_BY_LEVEL[RiskLevel(level)], level=level, source=source
    )
