"""The bounded, privacy-safe summary of the integration's own log."""

from __future__ import annotations

import json
import logging
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import (
    async_setup_entry,
    async_unload_entry,
)
from custom_components.alpha_ems_manager.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.alpha_ems_manager.log_capture import (
    PACKAGE_LOGGER,
    LogSummaryHandler,
    attach_handler,
    detach_handler,
    log_summary,
    sanitise_message,
)

PKG = logging.getLogger(PACKAGE_LOGGER)


def _handlers() -> list[logging.Handler]:
    return [h for h in PKG.handlers if isinstance(h, LogSummaryHandler)]


@pytest.fixture
def handler():
    detach_handler()
    h = attach_handler()
    yield h
    detach_handler()


@pytest.fixture(autouse=True)
def _no_leak():
    yield
    detach_handler()


def test_counts_warning_and_error_separately(handler) -> None:
    PKG.info("info")
    PKG.debug("debug")
    PKG.warning("w1")
    PKG.warning("w2")
    PKG.error("e1")
    assert (handler.warnings, handler.errors) == (2, 1)


def test_only_last_five_kept_oldest_dropped(handler) -> None:
    for i in range(8):
        PKG.warning("message %d", i)
    msgs = [m["message"] for m in handler.last]
    assert msgs == [f"message {i}" for i in range(3, 8)]
    assert handler.last[0]["level"] == "WARNING"


def test_other_loggers_not_counted(handler) -> None:
    logging.getLogger("custom_components.other").error("x")
    logging.getLogger("homeassistant.core").warning("y")
    assert (handler.warnings, handler.errors) == (0, 0)


def test_sub_logger_records_counted(handler) -> None:
    logging.getLogger(f"{PACKAGE_LOGGER}.coordinator").error("boom")
    assert handler.errors == 1


def test_masking_and_no_traceback(handler) -> None:
    token = "A1b2C3d4E5f6G7h8I9j0K1l2M3n4"
    try:
        raise ValueError("secret-trace-text")
    except ValueError:
        PKG.error(
            "call https://example.invalid/x?k=1 by bob@example.invalid on "
            "sensor.house_load with %s",
            token,
            exc_info=True,
        )
    message = handler.last[-1]["message"]
    for leaked in ("example.invalid", "bob", "sensor.house_load", token):
        assert leaked not in message
    assert "Traceback" not in message
    assert "secret-trace-text" not in message


def test_message_capped_at_200_characters(handler) -> None:
    PKG.warning("word " * 100)
    assert len(handler.last[-1]["message"]) <= 200


def test_cut_inside_a_token_leaves_no_long_run() -> None:
    token = "Zq7Xw3Vn9Bm2Lk5Jh8Gf1Dc4Sa6PtX"
    assert len(token) == 30
    text = "a" * 189 + " " + token + " tail"
    assert text.index(token) == 190
    out = sanitise_message(text)
    assert len(out) <= 200
    for start in range(len(token) - 7):
        assert token[start : start + 8] not in out


def test_handler_never_raises(handler) -> None:
    class Bad:
        def __str__(self) -> str:
            raise RuntimeError("nope")

    record = logging.LogRecord(PACKAGE_LOGGER, logging.WARNING, "f", 1, "%s", (), None)
    record.args = (Bad(),)
    handler.emit(record)
    PKG.warning("fine")
    assert handler.warnings >= 1


def test_summary_without_handler_is_zero() -> None:
    assert log_summary() == {"errors": 0, "warnings": 0, "since": None, "last": []}


def test_caplog_still_captures(handler, caplog) -> None:
    with caplog.at_level(logging.WARNING, logger=PACKAGE_LOGGER):
        PKG.warning("visible")
    assert "visible" in caplog.text
    assert PKG.propagate is True


async def test_setup_twice_leaves_one_handler(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    mock_config_entry.add_to_hass(hass)
    detach_handler()
    with patch(
        "custom_components.alpha_ems_manager.SourceConfig.from_entry",
        side_effect=RuntimeError("stop after attach"),
    ):
        for _ in range(2):
            with pytest.raises(RuntimeError):
                await async_setup_entry(hass, mock_config_entry)
    assert len(_handlers()) == 1


async def test_unload_last_entry_detaches(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    assert len(_handlers()) == 1
    assert await async_unload_entry(hass, setup_integration)
    assert _handlers() == []


async def test_unload_one_of_two_keeps_handler(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    other = MockConfigEntry(domain=setup_integration.domain)
    with patch.object(
        hass.config_entries, "async_loaded_entries", return_value=[other]
    ):
        assert await async_unload_entry(hass, setup_integration)
    assert len(_handlers()) == 1


async def test_diagnostics_has_log_summary(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    PKG.warning("diag warning")
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    summary = payload["log_summary"]
    assert set(summary) == {"errors", "warnings", "since", "last"}
    assert summary["warnings"] >= 1
    json.dumps(summary)
