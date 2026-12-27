"""Philips Air Purifier & Humidifier Switches."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ENTITY_CATEGORY
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import Entity

from .config_entry_data import ConfigEntryData, PhilipsConfigEntry
from .const import SWITCH_OFF, SWITCH_ON, SWITCH_TYPES, FanAttributes
from .entity import PhilipsEntity
from .philips import available_features

# the coordinator sends one command at a time to each device
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PhilipsConfigEntry,
    async_add_entities: Callable[[list[Entity]], None],
) -> None:
    """Set up platform for switch."""
    data = entry.runtime_data
    available = available_features(data.device_information.model, "AVAILABLE_SWITCHES")
    async_add_entities(
        [PhilipsSwitch(hass, entry, data, kind) for kind in SWITCH_TYPES if kind in available]
    )


class PhilipsSwitch(PhilipsEntity, SwitchEntity):
    """Define a Philips AirPurifier switch."""

    def __init__(
        self,
        hass: HomeAssistant,
        config: ConfigEntry,
        config_entry_data: ConfigEntryData,
        kind: str,
    ) -> None:
        """Initialize the switch."""

        super().__init__(hass, config, config_entry_data)

        description = SWITCH_TYPES[kind]
        self._on = description[SWITCH_ON]
        self._off = description[SWITCH_OFF]
        self._attr_translation_key = description[FanAttributes.LABEL]
        self._attr_entity_category = description.get(CONF_ENTITY_CATEGORY)

        model = config_entry_data.device_information.model
        device_id = config_entry_data.device_information.device_id
        self._attr_unique_id = f"{model}-{device_id}-{kind.lower()}"
        self.kind = kind

    @property
    def is_on(self) -> bool | None:
        """Return if switch is on."""
        value = self._device_status.get(self.kind)
        return None if value is None else value != self._off

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Switch the switch on."""
        await self._async_send({self.kind: self._on})

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Switch the switch off."""
        await self._async_send({self.kind: self._off})
