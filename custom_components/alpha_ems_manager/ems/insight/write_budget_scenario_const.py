"""Fixed what-if daily budget of the write-budget shadow scenario (D-0607).

Kept apart from ``write_budget_shadow`` so that module stays free of numeric
module constants. Deliberately independent of the live
``FINANCIAL_MAX_WRITES_PER_DAY``: it must not follow later changes of it.
"""

from __future__ import annotations

from typing import Final

SCENARIO_DAILY_BUDGET: Final = 16
