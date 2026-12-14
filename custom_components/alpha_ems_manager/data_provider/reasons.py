"""Reason codes for readings that carry no value. Constants only."""

from __future__ import annotations

REASON_NO_FLOWS_YET = "no_flows_yet"
REASON_NOT_CONFIGURED = "not_configured"
REASON_NO_DEFERRABLE_DEVICE = "no_deferrable_device"
REASON_LEARNING_IN_PROGRESS = "learning_in_progress"
REASON_PLAN_NOT_AVAILABLE = "plan_not_available"
REASON_NOT_PLANNED = "not_planned"
REASON_LEARNED_REJECTED = "learned_rejected"
REASON_FIRST_DAY_IN_PROGRESS = "first_day_in_progress"
# Same values as const.ROI_UNAVAILABLE_NO_INVESTMENT and
# ROI_PAYBACK_UNAVAILABLE_NO_BENEFIT (pinned by test_returns.py); pure insight may not
# import const.
REASON_NO_INVESTMENT = "no_investment_configured"
REASON_NO_REALISED_BENEFIT = "no_realised_benefit"

REASON_CODES = frozenset(
    {
        REASON_NO_FLOWS_YET,
        REASON_NOT_CONFIGURED,
        REASON_NO_DEFERRABLE_DEVICE,
        REASON_LEARNING_IN_PROGRESS,
        REASON_PLAN_NOT_AVAILABLE,
        REASON_NOT_PLANNED,
        REASON_LEARNED_REJECTED,
        REASON_FIRST_DAY_IN_PROGRESS,
        REASON_NO_INVESTMENT,
        REASON_NO_REALISED_BENEFIT,
    }
)
