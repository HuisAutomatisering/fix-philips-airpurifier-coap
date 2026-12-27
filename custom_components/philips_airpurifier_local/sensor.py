"""Philips Air Purifier & Humidifier Sensors."""

from __future__ import annotations

from collections.abc import Callable
import logging
from typing import Any, cast

from homeassistant.components.sensor import (
    ATTR_STATE_CLASS,
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_DEVICE_CLASS,
    CONF_ENTITY_CATEGORY,
    PERCENTAGE,
    EntityCategory,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.typing import StateType

from .config_entry_data import ConfigEntryData, PhilipsConfigEntry
from .const import ENABLED_DEFAULT, FILTER_TYPES, SENSOR_TYPES, FanAttributes
from .entity import PhilipsEntity
from .helpers import safe_int
from .philips import available_features

_LOGGER = logging.getLogger(__name__)

# the device pushes its status, nothing is polled
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PhilipsConfigEntry,
    async_add_entities: Callable[[list[Entity]], None],
) -> None:
    """Set up platform for sensor."""
    data = entry.runtime_data
    model = data.device_information.model
    no_sensors = available_features(model, "UNAVAILABLE_SENSORS")
    no_filters = available_features(model, "UNAVAILABLE_FILTERS")

    entities: list[Entity] = [
        PhilipsSensor(hass, entry, data, kind)
        for kind in SENSOR_TYPES
        if kind in data.latest_status and kind not in no_sensors
    ]
    entities += [
        PhilipsFilterSensor(hass, entry, data, kind)
        for kind in FILTER_TYPES
        if kind in data.latest_status and kind not in no_filters
    ]
    async_add_entities(entities)


class PhilipsSensorBase(PhilipsEntity, SensorEntity):
    """Base for the sensors, with an icon that can depend on the level."""

    _icon_map: dict[int, str] | None = None

    @property
    def icon(self) -> str | None:
        """Return the icon for the current level, if this sensor has Philips icons for it."""
        if self._icon_map is None:
            return super().icon

        value = safe_int(self.native_value)
        icon = next(iter(self._icon_map.values()))
        for level_value, level_icon in self._icon_map.items():
            if value is not None and value >= level_value:
                icon = level_icon
        return icon


class PhilipsSensor(PhilipsSensorBase):
    """Define a Philips AirPurifier sensor."""

    def __init__(
        self,
        hass: HomeAssistant,
        config: ConfigEntry,
        config_entry_data: ConfigEntryData,
        kind: str,
    ) -> None:
        """Initialize the sensor."""

        super().__init__(hass, config, config_entry_data)

        self._description = SENSOR_TYPES[kind]
        self._icon_map = self._description.get(FanAttributes.ICON_MAP)
        self._attr_state_class = self._description.get(ATTR_STATE_CLASS)
        self._attr_device_class = self._description.get(ATTR_DEVICE_CLASS)
        self._attr_entity_category = self._description.get(CONF_ENTITY_CATEGORY)
        self._attr_entity_registry_enabled_default = self._description.get(ENABLED_DEFAULT, True)
        self._attr_translation_key = self._description[FanAttributes.LABEL]
        self._attr_native_unit_of_measurement = self._description.get(FanAttributes.UNIT)

        model = config_entry_data.device_information.model
        device_id = config_entry_data.device_information.device_id
        self._attr_unique_id = f"{model}-{device_id}-{kind.lower()}"
        self.kind = kind

    @property
    def native_value(self) -> StateType:
        """Return the native value of the sensor."""
        value = self._device_status.get(self.kind)
        if value is None:
            return None
        convert = self._description.get(FanAttributes.VALUE)
        if convert:
            try:
                value = convert(value, self._device_status)
            except (TypeError, ValueError, KeyError, IndexError, ArithmeticError):
                _LOGGER.debug("Unusable value for %s: %r", self.kind, value)
                return None
        if isinstance(value, dict | list | tuple | set):
            return None
        return cast(StateType, value)


class PhilipsFilterSensor(PhilipsSensorBase):
    """Define a Philips AirPurifier filter sensor."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self,
        hass: HomeAssistant,
        config: ConfigEntry,
        config_entry_data: ConfigEntryData,
        kind: str,
    ) -> None:
        """Initialize the filter sensor."""

        super().__init__(hass, config, config_entry_data)

        description = FILTER_TYPES[kind]
        self._icon_map = description[FanAttributes.ICON_MAP]
        self._value_key = kind
        self._total_key = description[FanAttributes.TOTAL]
        self._type_key = description[FanAttributes.TYPE]
        self._attr_translation_key = description[FanAttributes.LABEL]

        # with a total the sensor shows what is left in percent, otherwise in hours
        self._has_total = self._total_key in self._device_status
        if self._has_total:
            self._attr_native_unit_of_measurement = PERCENTAGE
        else:
            self._attr_native_unit_of_measurement = UnitOfTime.HOURS
            self._attr_device_class = SensorDeviceClass.DURATION

        model = config_entry_data.device_information.model
        device_id = config_entry_data.device_information.device_id
        self._attr_unique_id = f"{model}-{device_id}-{description[FanAttributes.LABEL]}"

    @property
    def native_value(self) -> StateType:
        """Return the native value of the filter sensor."""
        value = safe_int(self._device_status.get(self._value_key))
        if not self._has_total or value is None:
            return value

        total = safe_int(self._device_status.get(self._total_key))
        if not total:
            return None
        try:
            return round(100.0 * value / total)
        except OverflowError:
            return None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the extra state attributes of the filter sensor."""
        attributes: dict[str, Any] = {}
        if self._type_key in self._device_status:
            attributes[FanAttributes.TYPE] = self._device_status[self._type_key]
        if self._has_total:
            remaining = safe_int(self._device_status.get(self._value_key))
            attributes[FanAttributes.TOTAL] = safe_int(self._device_status.get(self._total_key))
            attributes[FanAttributes.TIME_REMAINING] = None if remaining is None else str(remaining)
        return attributes
