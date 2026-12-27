"""Philips Air Purifier & Humidifier."""

from __future__ import annotations

from collections.abc import Callable

from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import Entity

from .config_entry_data import PhilipsConfigEntry
from .philips import model_to_class

# the coordinator sends one command at a time to each device
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PhilipsConfigEntry,
    async_add_entities: Callable[[list[Entity]], None],
) -> None:
    """Set up the fan platform."""
    data = entry.runtime_data
    fan = model_to_class[data.device_information.model](hass, entry, data)

    # some humidifiers don't need a fan entity
    if fan.CREATE_FAN:
        async_add_entities([fan])
