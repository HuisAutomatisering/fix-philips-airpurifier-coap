"""Tests for the robustness, pacing and privacy measures."""

import asyncio
from collections.abc import AsyncGenerator
import logging
import time
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.philips_airpurifier_local import ListingView, coordinator as coord_module
from custom_components.philips_airpurifier_local.climate import NATIVE_TEMPERATURE, PhilipsHeater
from custom_components.philips_airpurifier_local.const import DOMAIN
from custom_components.philips_airpurifier_local.coordinator import Coordinator
from custom_components.philips_airpurifier_local.helpers import (
    REDACTED,
    clamp_max_age,
    coap_host,
    redact_status,
)
from custom_components.philips_airpurifier_local.philips import PhilipsGenericControlBase
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError

from .conftest import DOMAIN_MODULE, make_client, make_entry
from .const import DEVICE_ID, HOST, STATUS_AC2889

# --- helpers ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [(0, 15), (-5, 15), (60, 60), (99999, 600), (None, 60), ("abc", 60), ("120", 120)],
)
def test_clamp_max_age(value: Any, expected: int) -> None:
    """The device-announced Max-Age is kept within sane bounds."""
    assert clamp_max_age(value) == expected


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("192.0.2.50", "192.0.2.50"),
        ("fe80::1", "[fe80::1]"),
        ("purifier.local", "purifier.local"),
    ],
)
def test_coap_host(host: str, expected: str) -> None:
    """IPv6 addresses are wrapped in brackets for the coap:// URI."""
    assert coap_host(host) == expected


def test_redact_status() -> None:
    """Identifiers and names are removed from logged status data."""
    redacted = redact_status(STATUS_AC2889)
    assert redacted["DeviceId"] == REDACTED
    assert redacted["ProductId"] == REDACTED
    assert redacted["name"] == REDACTED
    assert redacted["pm25"] == STATUS_AC2889["pm25"]
    assert redact_status("not a dict") == "not a dict"


def test_device_ids_not_recorded() -> None:
    """Device and product id attributes are excluded from the recorder."""
    assert {"device_id", "product_id"} <= PhilipsGenericControlBase._unrecorded_attributes


def test_heater_temperature_api_matches_ha_version() -> None:
    """The heater uses native_* temperature properties from HA 2026.11, the old names before."""
    own = vars(PhilipsHeater).keys()
    native = {"native_target_temperature", "native_current_temperature"}
    legacy = {"target_temperature", "current_temperature"}
    if NATIVE_TEMPERATURE:
        assert native <= own
        assert not legacy & own
    else:
        assert legacy <= own
        assert not native & own


def test_icon_list_requires_auth() -> None:
    """The icon list endpoint is only available to logged-in users."""
    assert ListingView.requires_auth is True


# --- coordinator: watchdog and backoff --------------------------------------


async def test_first_refresh_clamps_max_age(hass: HomeAssistant) -> None:
    """A Max-Age of 0 must not turn the watchdog into a reconnect loop."""
    client = make_client()
    client.get_status = AsyncMock(return_value=(dict(STATUS_AC2889), 0))
    coordinator = Coordinator(hass, make_entry(hass), client, HOST, None)

    await coordinator.async_first_refresh()

    assert coordinator._timeout == 15
    assert coordinator._timer._timeout == 45
    await coordinator.shutdown()


async def test_reconnect_backoff_and_reset(hass: HomeAssistant) -> None:
    """Failed reconnects back off up to the maximum; fresh data resets the interval."""
    coordinator = Coordinator(hass, make_entry(hass), make_client(), HOST, dict(STATUS_AC2889))
    coordinator._timeout = 15  # watchdog 45 s

    delays = []
    with patch(
        f"{DOMAIN_MODULE}.coordinator.CoAPClient.create",
        new=AsyncMock(side_effect=OSError("unreachable")),
    ):
        for _ in range(4):
            await coordinator.check_connection()
            await coordinator._check_task
            delays.append(coordinator._timer._timeout)

    assert delays == [30, 60, 120, 240]

    # the device answers again: back to the normal watchdog interval
    client = make_client()

    async def _one_status() -> AsyncGenerator[Any]:
        yield ["not", "a", "dict"]  # ignored
        yield dict(STATUS_AC2889)

    client.observe_status = _one_status
    coordinator.client = client
    await coordinator._async_observe_status()

    assert coordinator._failures == 0
    assert coordinator._timer._timeout == 45
    await coordinator.shutdown()


async def test_shutdown_is_idempotent_and_tolerant(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """Closing twice closes once; a broken connection never makes shutdown fail."""
    caplog.set_level(logging.DEBUG, logger=DOMAIN_MODULE)
    client = make_client()
    client.shutdown = AsyncMock(side_effect=OSError("already gone"))
    coordinator = Coordinator(hass, make_entry(hass), client, HOST, dict(STATUS_AC2889))

    await coordinator.shutdown()
    await coordinator.shutdown()

    client.shutdown.assert_awaited_once()
    assert coordinator.closed
    assert "already gone" in caplog.text

    # the watchdog firing after the close does not start a new connection
    with patch(f"{DOMAIN_MODULE}.coordinator.CoAPClient.create", new=AsyncMock()) as create:
        await coordinator.check_connection()
    create.assert_not_awaited()
    assert coordinator._check_task is None


async def test_shutdown_does_not_hang_on_silent_device(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A connection that never finishes closing cannot hold up a stop."""
    monkeypatch.setattr(coord_module, "SHUTDOWN_TIMEOUT", 0.05)
    client = make_client()

    async def _hang() -> None:
        await asyncio.Event().wait()

    client.shutdown = _hang
    coordinator = Coordinator(hass, make_entry(hass), client, HOST, dict(STATUS_AC2889))

    async with asyncio.timeout(2):
        await coordinator.shutdown()
    assert coordinator.closed


async def test_first_refresh_needs_a_status(hass: HomeAssistant) -> None:
    """An answer that is not a status lets Home Assistant retry the setup."""
    client = make_client()
    client.get_status = AsyncMock(return_value=("nonsense", 60))
    coordinator = Coordinator(hass, make_entry(hass), client, HOST, None)

    with pytest.raises(ConfigEntryNotReady) as error:
        await coordinator.async_first_refresh()
    assert error.value.translation_key == "cannot_connect"
    await coordinator.shutdown()


async def test_new_reconnect_replaces_the_old_one(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """A reconnect that is still busy is cancelled; a broken old connection does no harm."""
    caplog.set_level(logging.DEBUG, logger=DOMAIN_MODULE)
    client = make_client()
    client.shutdown = AsyncMock(side_effect=OSError("already gone"))
    coordinator = Coordinator(hass, make_entry(hass), client, HOST, dict(STATUS_AC2889))

    async def _hang(host: str) -> None:
        await asyncio.Event().wait()

    with patch(f"{DOMAIN_MODULE}.coordinator.CoAPClient.create", new=_hang):
        await coordinator.check_connection()
        await asyncio.sleep(0)
        first = coordinator._check_task
        assert first is not None
        await coordinator.check_connection()
        with pytest.raises(asyncio.CancelledError):
            await first
        assert "already gone" in caplog.text
        await coordinator.shutdown()


async def test_shutdown_while_the_watchdog_fires(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """Closing the connection from within the watchdog callback is fine."""
    caplog.set_level(logging.DEBUG, logger=DOMAIN_MODULE)
    coordinator = Coordinator(hass, make_entry(hass), make_client(), HOST, dict(STATUS_AC2889))
    done = asyncio.Event()

    async def _close() -> None:
        await coordinator.shutdown()
        done.set()

    coordinator._timer._callback = _close
    coordinator._timer.setTimeout(0)
    async with asyncio.timeout(5):
        await done.wait()
    assert coordinator.closed
    assert "was firing during shutdown" in caplog.text


# --- coordinator: command pacing --------------------------------------------


async def test_commands_one_at_a_time_and_paced(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Commands never overlap and keep a minimum pause between them."""
    monkeypatch.setattr(coord_module, "COMMAND_MIN_INTERVAL", 0.05)
    client = make_client()
    active = 0
    max_active = 0
    starts: list[float] = []

    async def _send(data: dict[str, Any]) -> bool:
        nonlocal active, max_active
        starts.append(time.monotonic())
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.01)
        active -= 1
        return True

    client.set_control_values = _send
    coordinator = Coordinator(hass, make_entry(hass), client, HOST, dict(STATUS_AC2889))

    await asyncio.gather(
        *(coordinator.async_set_control_value("pwr", str(i % 2)) for i in range(3))
    )

    assert len(starts) == 3
    assert max_active == 1
    assert all(b - a >= 0.04 for a, b in zip(starts, starts[1:], strict=False))
    await coordinator.shutdown()


@pytest.mark.parametrize(
    ("result", "key"),
    [
        (TimeoutError(), "command_timeout"),
        (OSError("boom"), "command_failed"),
        ([False], "command_refused"),
    ],
)
async def test_command_errors_reach_the_user(hass: HomeAssistant, result: Any, key: str) -> None:
    """A command that is not confirmed raises a translated error with the device name."""
    client = make_client()
    client.set_control_values = AsyncMock(side_effect=result)
    coordinator = Coordinator(hass, make_entry(hass), client, HOST, dict(STATUS_AC2889))

    with pytest.raises(HomeAssistantError) as error:
        await coordinator.async_set_control_value("pwr", "1")

    assert error.value.translation_domain == DOMAIN
    assert error.value.translation_key == key
    assert error.value.translation_placeholders["name"] == "AC2889/10 Bedroom"
    await coordinator.shutdown()


async def test_command_does_not_hang(hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch) -> None:
    """A device that does not answer gives a clear error instead of hanging."""
    monkeypatch.setattr(coord_module, "COMMAND_TIMEOUT", 0.05)
    client = make_client()

    async def _hang(data: dict[str, Any]) -> bool:
        await asyncio.Event().wait()
        return True

    client.set_control_values = _hang
    coordinator = Coordinator(hass, make_entry(hass), client, HOST, dict(STATUS_AC2889))

    with pytest.raises(HomeAssistantError) as error:
        await coordinator.async_set_control_value("pwr", "1")
    assert error.value.translation_key == "command_timeout"
    assert coordinator._timer._timeout == 1  # check the connection now
    await coordinator.shutdown()


async def test_command_without_connection(hass: HomeAssistant) -> None:
    """A command before the first connection raises an error too."""
    coordinator = Coordinator(hass, make_entry(hass), None, HOST, dict(STATUS_AC2889))
    with pytest.raises(HomeAssistantError) as error:
        await coordinator.async_set_control_value("pwr", "1")
    assert error.value.translation_key == "command_failed"
    await coordinator.shutdown()


# --- privacy -----------------------------------------------------------------


@pytest.mark.usefixtures("mock_setup_entry")
async def test_debug_log_has_no_device_id(
    hass: HomeAssistant, mock_flow_client: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    """The config flow does not write the device id to the debug log."""
    caplog.set_level(logging.DEBUG, logger=DOMAIN_MODULE)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}, data={CONF_HOST: HOST}
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    own_records = [r for r in caplog.records if r.name.startswith(DOMAIN_MODULE)]
    assert own_records
    assert not any(DEVICE_ID in record.getMessage() for record in own_records)
