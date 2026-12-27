"""Philips Air Purifier & Humidifier Binary Sensors."""

from __future__ import annotations

from collections.abc import Callable
import logging

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_DEVICE_CLASS, CONF_ENTITY_CATEGORY
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import Entity

from .config_entry_data import ConfigEntryData, PhilipsConfigEntry
from .const import BINARY_SENSOR_TYPES, FanAttributes
from .entity import PhilipsEntity
from .philips import available_features

_LOGGER = logging.getLogger(__name__)

# the device pushes its status, nothing is polled
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PhilipsConfigEntry,
    async_add_entities: Callable[[list[Entity]], None],
) -> None:
    """Set up platform for binary_sensor."""
    data = entry.runtime_data
    available = available_features(data.device_information.model, "AVAILABLE_BINARY_SENSORS")
    async_add_entities(
        [
            PhilipsBinarySensor(hass, entry, data, kind)
            for kind in BINARY_SENSOR_TYPES
            if kind in data.latest_status and kind in available
        ]
    )


class PhilipsBinarySensor(PhilipsEntity, BinarySensorEntity):
    """Define a Philips AirPurifier binary_sensor."""

    def __init__(
        self,
        hass: HomeAssistant,
        config: ConfigEntry,
        config_entry_data: ConfigEntryData,
        kind: str,
    ) -> None:
        """Initialize the binary sensor."""

        super().__init__(hass, config, config_entry_data)

        description = BINARY_SENSOR_TYPES[kind]
        self._convert: Callable[..., bool] = description[FanAttributes.VALUE]
        self._attr_device_class = description.get(ATTR_DEVICE_CLASS)
        self._attr_entity_category = description.get(CONF_ENTITY_CATEGORY)
        self._attr_translation_key = description[FanAttributes.LABEL]

        model = config_entry_data.device_information.model
        device_id = config_entry_data.device_information.device_id
        self._attr_unique_id = f"{model}-{device_id}-{kind.lower()}"
        self.kind = kind

    @property
    def is_on(self) -> bool | None:
        """Return the state of the binary sensor."""
        value = self._device_status.get(self.kind)
        if value is None:
            return None
        try:
            return self._convert(value)
        except (TypeError, ValueError, KeyError, ArithmeticError):
            _LOGGER.debug("Unusable value for %s: %r", self.kind, value)
            return None
