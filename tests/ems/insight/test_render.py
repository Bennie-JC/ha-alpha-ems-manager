import json
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.insight.explain import (
    REASON_KEYS,
    Action,
    Explanation,
)
from custom_components.alpha_ems_manager.ems.insight.render import render_reason

TR = Path(__file__).parents[3] / "custom_components/alpha_ems_manager/translations"


def _block(lang):
    data = json.loads((TR / f"{lang}.json").read_text(encoding="utf-8"))
    return data["entity"]["sensor"]["ng_decision_reason"]["state"]


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_translations_cover_exactly_reason_keys(lang):
    state = _block(lang)
    assert set(state) == set(REASON_KEYS)
    assert all(isinstance(v, str) and v.strip() for v in state.values())


def test_render_includes_text_and_params():
    e = Explanation(
        Action.CHARGE,
        "charge_cheap_vs_future",
        (("price", 0.1234), ("value", 0.456)),
        (),
    )
    out = render_reason(e, _block("en"))
    assert out.startswith(_block("en")["charge_cheap_vs_future"])
    assert out.endswith("(price 0.123, value 0.456)")


def test_render_unknown_key_and_no_params():
    e = Explanation(Action.HOLD, "nope", (), ())
    assert render_reason(e, _block("nl")) == "nope"
