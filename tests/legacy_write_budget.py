"""Pin the small pre-D-0607 daily write budget for scenarios built around it.

D-0607 raised ``FINANCIAL_MAX_WRITES_PER_DAY`` 4 -> 16 and
``RAISE_MAX_WRITES_PER_DAY`` 6 -> 16. Many scenarios spend the budget with a
handful of writes; they keep their meaning when the budget they were written
for is patched back in. Tests of the shipped values request the
``default_budget`` fixture and are not pinned.
"""

from __future__ import annotations

import sys

from custom_components.alpha_ems_manager import backup_reserve as br

LEGACY_FINANCIAL_MAX = 4
LEGACY_RAISE_MAX = 6


def pin_legacy_budget(monkeypatch, test_module_name: str) -> None:
    """Patch the budget constants everywhere they are bound by name."""
    names = {
        "FINANCIAL_MAX_WRITES_PER_DAY": LEGACY_FINANCIAL_MAX,
        "RAISE_MAX_WRITES_PER_DAY": LEGACY_RAISE_MAX,
    }
    for mod_name in (
        br.__name__,
        "custom_components.alpha_ems_manager.coordinator",
        "custom_components.alpha_ems_manager.diagnostics",
        test_module_name,
    ):
        module = sys.modules.get(mod_name)
        if module is None:
            continue
        for name, value in names.items():
            if hasattr(module, name):
                monkeypatch.setattr(module, name, value)
