"""Tests for quiet discovery of known devices, connection pacing and log levels."""

import asyncio
import logging
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.philips_airpurifier_local.config_flow import async_fetch_status
from custom_components.philips_airpurifier_local.const import DOMAIN
from custom_components.philips_airpurifier_local.coordinator import Coordinator
from homeassistant.config_entries import SOURCE_DHCP, SOURCE_IGNORE, SOURCE_USER
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo

from .conftest import DOMAIN_MODULE, make_client, make_entry
from .const import DEVICE_ID, HOST, STATUS_AC2889

OLD_HOST = "192.0.2.10"
MAC = "68:79:c4:aa:bb:cc"
DHCP_INFO = DhcpServiceInfo(ip=HOST, hostname="mxchip-abc", macaddress="6879c4aabbcc")

pytestmark = pytest.mark.usefixtures("mock_setup_entry")


def _register_device(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Register the device with its MAC address, as the integration does."""
    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        connections={(dr.CONNECTION_NETWORK_MAC, MAC)},
        identifiers={(DOMAIN, DEVICE_ID)},
    )


def _own_warnings(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """Return warnings and errors logged by this integration."""
    return [
        record
        for record in caplog.records
        if record.name.startswith(DOMAIN_MODULE) and record.levelno >= logging.WARNING
    ]


# --- DHCP discovery of known devices -----------------------------------------


async def test_dhcp_known_host_does_not_connect(
    hass: HomeAssistant, mock_flow_client: AsyncMock
) -> None:
    """A configured device found again by DHCP is recognised without connecting."""
    make_entry(hass)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=DHCP_INFO
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    mock_flow_client.assert_not_awaited()


async def test_dhcp_known_mac_updates_host(
    hass: HomeAssistant, mock_flow_client: AsyncMock
) -> None:
    """A configured device with a new IP address is updated without connecting."""
    entry = make_entry(hass, {CONF_HOST: OLD_HOST})
    _register_device(hass, entry)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=DHCP_INFO
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_HOST] == HOST
    mock_flow_client.assert_not_awaited()


async def test_dhcp_ignored_device_stays_ignored(
    hass: HomeAssistant, mock_flow_client: AsyncMock
) -> None:
    """A device the user ignored is not offered again."""
    make_entry(hass, {CONF_HOST: OLD_HOST}, source=SOURCE_IGNORE)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=DHCP_INFO
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


# --- manual setup of known devices -------------------------------------------


async def test_user_flow_same_host_does_not_connect(
    hass: HomeAssistant, mock_flow_client: AsyncMock
) -> None:
    """Adding a device again at its configured address aborts without connecting."""
    make_entry(hass)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}, data={CONF_HOST: HOST}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    mock_flow_client.assert_not_awaited()


async def test_user_flow_can_add_an_ignored_device(
    hass: HomeAssistant, mock_flow_client: AsyncMock
) -> None:
    """A device that was ignored after discovery can still be added by hand."""
    make_entry(hass, {CONF_HOST: OLD_HOST}, source=SOURCE_IGNORE)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}, data={CONF_HOST: HOST}
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY


# --- one connection at a time --------------------------------------------------


async def test_setup_connections_are_serialized(
    hass: HomeAssistant, mock_flow_client: AsyncMock
) -> None:
    """Two setup connections to the same device never run at the same time."""
    client = mock_flow_client.client
    active = 0
    max_active = 0

    async def _create(host: str) -> Any:
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.01)
        active -= 1
        return client

    mock_flow_client.side_effect = _create

    statuses = await asyncio.gather(async_fetch_status(hass, HOST), async_fetch_status(hass, HOST))

    assert max_active == 1
    assert all(status["DeviceId"] == DEVICE_ID for status in statuses)


# --- log levels ----------------------------------------------------------------


async def test_setup_timeout_not_logged_as_warning(
    hass: HomeAssistant, mock_flow_client: AsyncMock, caplog: pytest.LogCaptureFixture
) -> None:
    """A timeout during setup is shown in the form, not as a warning in the log."""
    caplog.set_level(logging.DEBUG, logger=DOMAIN_MODULE)
    mock_flow_client.side_effect = TimeoutError

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}, data={CONF_HOST: HOST}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_HOST: "timeout"}
    assert not _own_warnings(caplog)


async def test_lost_connection_logged_once(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """A lost connection is one info line, never a warning; so is the recovery."""
    caplog.set_level(logging.DEBUG, logger=DOMAIN_MODULE)
    coordinator = Coordinator(hass, make_entry(hass), make_client(), HOST, dict(STATUS_AC2889))

    with patch(
        f"{DOMAIN_MODULE}.coordinator.CoAPClient.create",
        new=AsyncMock(side_effect=OSError("unreachable")),
    ):
        for _ in range(3):
            await coordinator.check_connection()
            await coordinator._check_task

    assert not _own_warnings(caplog)
    lost = [record for record in caplog.records if "Lost connection" in record.getMessage()]
    assert [record.levelno for record in lost] == [logging.INFO]

    client = make_client()

    async def _one_status() -> Any:
        yield dict(STATUS_AC2889)

    client.observe_status = _one_status
    coordinator.client = client
    caplog.clear()
    await coordinator._async_observe_status()

    assert any(
        record.levelno == logging.INFO and "restored" in record.getMessage()
        for record in caplog.records
    )
    await coordinator.shutdown()
