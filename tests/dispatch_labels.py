"""Synthetic dispatch-mode select options and the labels resolved from them."""

from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_MODE_LABELS,
    GATED_DISPATCH_MODE_LABELS,
    resolve_mode_labels,
)

_KNOWN = {**GATED_DISPATCH_MODE_LABELS, **DISPATCH_MODE_LABELS}

#: The standard eight numbered options the select offers.
STANDARD_OPTIONS: tuple[str, ...] = tuple(
    _KNOWN.get(n, f"Mode {n} ({n})") for n in range(1, 9)
)

#: What the send boundary resolves from those options.
STANDARD_MODE_LABELS = resolve_mode_labels(STANDARD_OPTIONS)
