"""Tests for the diagnostics download."""

import json
from unittest.mock import AsyncMock

from custom_components.philips_airpurifier_local.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.philips_airpurifier_local.helpers import REDACTED
from homeassistant.core import HomeAssistant

from .conftest import LiveClient, make_entry
from .const import DEVICE_ID, HOST, MAC, STATUS_AC2889


async def test_diagnostics_are_useful_and_private(
    hass: HomeAssistant, mock_connect: AsyncMock
) -> None:
    """The download has the status, but nothing that identifies the device or its owner."""
    mock_connect.return_value = LiveClient({**STATUS_AC2889, "pm25": 17})
    entry = make_entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await async_get_config_entry_diagnostics(hass, entry)

    assert result["entry"]["version"] == "1.2"
    assert result["entry"]["data"]["model"] == "AC2889"
    assert result["entry"]["data"]["host"] == REDACTED
    assert result["connection"] == {
        "available": True,
        "status_known": True,
        "seconds_without_status": 0,
        "new_connections_since_status": 0,
        "failed_attempts": 0,
    }
    assert result["status"]["pm25"] == 17
    assert result["status_when_added"]["pm25"] == STATUS_AC2889["pm25"]

    text = json.dumps(result)
    for private in (HOST, MAC, DEVICE_ID, STATUS_AC2889["ProductId"], STATUS_AC2889["name"]):
        assert private not in text
    assert await hass.config_entries.async_unload(entry.entry_id)
