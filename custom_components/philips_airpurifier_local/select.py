"""Philips Air Purifier & Humidifier Selects."""

from __future__ import annotations

from collections.abc import Callable

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ENTITY_CATEGORY
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import Entity

from .config_entry_data import ConfigEntryData, PhilipsConfigEntry
from .const import OPTIONS, SELECT_TYPES, FanAttributes
from .entity import PhilipsEntity
from .philips import available_features

# the coordinator sends one command at a time to each device
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PhilipsConfigEntry,
    async_add_entities: Callable[[list[Entity]], None],
) -> None:
    """Set up the select platform."""
    data = entry.runtime_data
    available = available_features(data.device_information.model, "AVAILABLE_SELECTS")
    async_add_entities(
        [PhilipsSelect(hass, entry, data, kind) for kind in SELECT_TYPES if kind in available]
    )


class PhilipsSelect(PhilipsEntity, SelectEntity):
    """Define a Philips AirPurifier select."""

    def __init__(
        self,
        hass: HomeAssistant,
        config: ConfigEntry,
        config_entry_data: ConfigEntryData,
        kind: str,
    ) -> None:
        """Initialize the select."""

        super().__init__(hass, config, config_entry_data)

        description = SELECT_TYPES[kind]
        self._attr_translation_key = description[FanAttributes.LABEL]
        self._attr_entity_category = description.get(CONF_ENTITY_CATEGORY)

        # device value -> option
        self._option_map = description[OPTIONS]
        self._attr_options = [str(option) for option in self._option_map.values()]

        model = config_entry_data.device_information.model
        device_id = config_entry_data.device_information.device_id
        self._attr_unique_id = f"{model}-{device_id}-{kind.lower()}"
        self.kind = kind.partition("#")[0]

    @property
    def current_option(self) -> str | None:
        """Return the currently selected option."""
        value = self._device_status.get(self.kind)
        try:
            option = self._option_map.get(value)
        except TypeError:  # unhashable value from the device
            return None
        return None if option is None else str(option)

    async def async_select_option(self, option: str) -> None:
        """Select an option; Home Assistant only passes on one from the list."""
        value = next(key for key, name in self._option_map.items() if name == option)
        await self._async_send({self.kind: value})
