"""Diagnostics of the Philips AirPurifier integration, without private details."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST, CONF_NAME
from homeassistant.core import HomeAssistant

from .config_entry_data import PhilipsConfigEntry
from .const import CONF_DEVICE_ID, CONF_STATUS
from .helpers import redact_status

TO_REDACT = {CONF_HOST, CONF_NAME, CONF_DEVICE_ID}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: PhilipsConfigEntry
) -> dict[str, Any]:
    """Return the diagnostics of a device."""
    coordinator = entry.runtime_data.coordinator
    data = {**entry.data}
    status_when_added = data.pop(CONF_STATUS)
    return {
        "entry": {
            "version": f"{entry.version}.{entry.minor_version}",
            "data": async_redact_data(data, TO_REDACT),
        },
        "connection": coordinator.connection_info,
        "status": redact_status(coordinator.status),
        "status_when_added": redact_status(status_when_added),
    }
