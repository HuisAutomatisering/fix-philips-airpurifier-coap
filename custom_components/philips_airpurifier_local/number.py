"""Philips Air Purifier & Humidifier Numbers."""

from __future__ import annotations

from collections.abc import Callable

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_DEVICE_CLASS, CONF_ENTITY_CATEGORY
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import Entity

from .config_entry_data import ConfigEntryData, PhilipsConfigEntry
from .const import NUMBER_TYPES, FanAttributes
from .entity import PhilipsEntity
from .helpers import safe_float
from .philips import available_features

# the coordinator sends one command at a time to each device
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PhilipsConfigEntry,
    async_add_entities: Callable[[list[Entity]], None],
) -> None:
    """Set up the number platform."""
    data = entry.runtime_data
    available = available_features(data.device_information.model, "AVAILABLE_NUMBERS")
    async_add_entities(
        [PhilipsNumber(hass, entry, data, kind) for kind in NUMBER_TYPES if kind in available]
    )


class PhilipsNumber(PhilipsEntity, NumberEntity):
    """Define a Philips AirPurifier number."""

    _attr_mode = NumberMode.SLIDER

    def __init__(
        self,
        hass: HomeAssistant,
        config: ConfigEntry,
        config_entry_data: ConfigEntryData,
        kind: str,
    ) -> None:
        """Initialize the number."""

        super().__init__(hass, config, config_entry_data)

        description = NUMBER_TYPES[kind]
        self._attr_device_class = description.get(ATTR_DEVICE_CLASS)
        self._attr_translation_key = description[FanAttributes.LABEL]
        self._attr_entity_category = description.get(CONF_ENTITY_CATEGORY)
        self._attr_native_unit_of_measurement = description[FanAttributes.UNIT]
        self._attr_native_min_value = description[FanAttributes.OFF]
        self._attr_native_max_value = description[FanAttributes.MAX]
        self._attr_native_step = description[FanAttributes.STEP]
        # the lowest value above "off"
        self._min = description[FanAttributes.MIN]

        model = config_entry_data.device_information.model
        device_id = config_entry_data.device_information.device_id
        self._attr_unique_id = f"{model}-{device_id}-{kind.lower()}"
        self.kind = kind

    @property
    def native_value(self) -> float | None:
        """Return the current number."""
        return safe_float(self._device_status.get(self.kind))

    async def async_set_native_value(self, value: float) -> None:
        """Set the number, rounded down to a step the device knows."""
        value = value // self._attr_native_step * self._attr_native_step
        if value > self._attr_native_min_value:
            value = max(value, self._min)
        await self._async_send({self.kind: int(value)})
