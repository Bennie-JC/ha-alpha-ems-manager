"""Size and shape guards of ``check_output`` (lesson 705447b7).

Each reject case has an isolated payload and a mutation check. Every case trips
exactly ONE limit, so disabling that limit alone must make its case pass
(lesson 651af48a). Synthetic payloads only."""

import re

import pytest
from twin import private_run
from twin.private_run import check_output

NEVER = re.compile(r"(?!)")  # matches nothing

CASES = {
    "list": [0.5] * 14,
    "dict_keys": {f"key_{i}": 0.5 for i in range(41)},
    "leaves": [[[0.5] * 13 for _ in range(13)] for _ in range(13)],
    "index_numeric": {str(i): 0.5 for i in range(13)},
    "index_h": {f"h{i}": 0.5 for i in range(24)},
    "epoch_s": {"value": 1_700_000_000},
    "epoch_ms": {"value": 1_700_000_000_000},
    "date_int": {"value": 20250110},
    "date_str": {"value": "20250110"},
}
LESSON_SHAPES = {
    "hourly_profile": [0.0] * 24,
    "24x24": [[0.0] * 24] * 24,
    "numeric_96": {str(i): 0.0 for i in range(96)},
    "q_96": {f"q{i}": 0.0 for i in range(96)},
}
OFFENDING = {
    "list": "0.5",
    "epoch_s": "1700000000",
    "epoch_ms": "1700000000000",
    "date_int": "20250110",
    "date_str": "20250110",
}

# (attribute, disabled value, dedicated case)
MUTATIONS = [
    ("MAX_LIST", 10**9, "list"),
    ("MAX_DICT_KEYS", 10**9, "dict_keys"),
    ("MAX_LEAVES", 10**9, "leaves"),
    ("MAX_INDEX_KEYS", 10**9, "index_numeric"),
    ("MAX_INDEX_KEYS", 10**9, "index_h"),
    ("EPOCH_RANGES", private_run.EPOCH_RANGES[1:], "epoch_s"),
    ("EPOCH_RANGES", private_run.EPOCH_RANGES[:1], "epoch_ms"),
    ("DATE_INT_RANGE", (0, 0), "date_int"),
    ("DATE_COMPACT", NEVER, "date_str"),
]


@pytest.mark.parametrize("name", list(CASES))
def test_reject_case(name):
    with pytest.raises(ValueError, match="refusing to write") as exc:
        check_output(CASES[name])
    if name in OFFENDING:
        assert OFFENDING[name] not in str(exc.value)


@pytest.mark.parametrize("name", list(LESSON_SHAPES))
def test_reject_lesson_shapes(name):
    with pytest.raises(ValueError, match="refusing to write"):
        check_output(LESSON_SHAPES[name])


@pytest.mark.parametrize(
    ("attr", "disabled", "case"),
    MUTATIONS,
    ids=[f"{a}-{c}" for a, _, c in MUTATIONS],
)
def test_each_limit_guards_its_own_case(monkeypatch, attr, disabled, case):
    with pytest.raises(ValueError, match="refusing to write"):
        check_output(CASES[case])
    monkeypatch.setattr(private_run, attr, disabled)
    check_output(CASES[case])  # no other limit rescues it


def test_max_list_stays_below_a_full_hourly_profile():
    assert 12 <= private_run.MAX_LIST < 24


def test_legitimate_shapes_pass():
    check_output({str(m): 0.5 for m in range(1, 13)})  # exactly 12 index-like keys
    check_output([{"bins": [0.5] * 7, "blocks": [0.5] * 4} for _ in range(12)])
    check_output({"count": 3_000_000_000_000_000})


def test_epoch_ok_key_is_exempt(monkeypatch):
    monkeypatch.setattr(private_run, "EPOCH_OK_KEYS", frozenset({"value"}))
    check_output({"value": 20250110})
    check_output({"value": 1_700_000_000})
