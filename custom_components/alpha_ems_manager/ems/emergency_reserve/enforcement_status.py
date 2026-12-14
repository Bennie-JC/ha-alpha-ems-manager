"""Status of the reserve floor enforcement: retry, block reason, repair notice.

Pure: no Home Assistant import, no write. The coordinator feeds it the result of
one own-mode enforcement attempt and keeps the returned status. The enforcement
itself writes the volatile dispatch hold only; the backoff below bounds how often
it is tried again, so a failing device is never hammered and the persistent
discharge cutoff is never written.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

ENFORCEMENT_OK = "ok"
ENFORCEMENT_RETRYING = "retrying"
ENFORCEMENT_FAILED = "failed"

BLOCK_COMMAND_FAILED = "command_failed"
BLOCK_READBACK_MISMATCH = "readback_mismatch"
BLOCK_ENTITY_UNAVAILABLE = "entity_unavailable"

#: Failed attempts after which the status is ``failed`` and the notice is raised.
MAX_ATTEMPTS = 3
#: Wait before the next attempt, doubled per failed attempt and capped.
BACKOFF_BASE = timedelta(seconds=60)
BACKOFF_CAP = timedelta(minutes=15)

#: Plain words for the repair text; raw codes never reach it.
REASON_WORDS = {
    BLOCK_COMMAND_FAILED: "the inverter did not accept the command",
    BLOCK_READBACK_MISMATCH: "the inverter did not confirm the value",
    BLOCK_ENTITY_UNAVAILABLE: "an inverter entity is unavailable",
}


@dataclass(frozen=True)
class ReserveEnforcementStatus:
    """State of the reserve floor enforcement."""

    state: str = ENFORCEMENT_OK
    block_reason: str | None = None
    attempts: int = 0


def next_status(
    previous: ReserveEnforcementStatus, succeeded: bool, reason: str | None
) -> ReserveEnforcementStatus:
    """Return the status after one attempted enforcement.

    Success clears the reason and the attempts. A failure counts one attempt:
    below :data:`MAX_ATTEMPTS` the state is ``retrying``, from there on ``failed``
    (and it stays so, one slow attempt at a time, until one succeeds).
    """
    if succeeded:
        return ReserveEnforcementStatus()
    attempts = previous.attempts + 1
    return ReserveEnforcementStatus(
        state=ENFORCEMENT_FAILED if attempts >= MAX_ATTEMPTS else ENFORCEMENT_RETRYING,
        block_reason=reason or BLOCK_COMMAND_FAILED,
        attempts=attempts,
    )


def backoff_for(status: ReserveEnforcementStatus) -> timedelta:
    """Wait required after the last failed attempt of ``status``."""
    if status.attempts <= 0:
        return timedelta(0)
    return min(BACKOFF_BASE * (2 ** (status.attempts - 1)), BACKOFF_CAP)


def attempt_due(
    status: ReserveEnforcementStatus, last_attempt: datetime | None, now: datetime
) -> bool:
    """Whether the backoff since the last failed attempt has passed."""
    if status.state == ENFORCEMENT_OK or last_attempt is None:
        return True
    return now - last_attempt >= backoff_for(status)
