"""Philips Air Purifier & Humidifier Humidifier."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.components.humidifier import HumidifierDeviceClass, HumidifierEntity
from homeassistant.components.humidifier.const import HumidifierAction, HumidifierEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity import Entity

from .config_entry_data import ConfigEntryData, PhilipsConfigEntry
from .const import DOMAIN, HUMIDIFIER_TYPES, FanAttributes, FanFunction
from .helpers import safe_int
from .philips import PhilipsGenericControlBase, available_features, available_patterns

# the coordinator sends one command at a time to each device
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PhilipsConfigEntry,
    async_add_entities: Callable[[list[Entity]], None],
) -> None:
    """Set up the humidifier platform."""
    data = entry.runtime_data
    model = data.device_information.model
    available = available_features(model, "AVAILABLE_HUMIDIFIERS")
    presets = available_patterns(model, "AVAILABLE_PRESET_MODES")
    async_add_entities(
        [
            PhilipsHumidifier(hass, entry, data, kind, presets)
            for kind in HUMIDIFIER_TYPES
            if kind in available
        ]
    )


class PhilipsHumidifier(PhilipsGenericControlBase, HumidifierEntity):
    """Define a Philips AirPurifier humidifier."""

    _attr_device_class = HumidifierDeviceClass.HUMIDIFIER

    def __init__(
        self,
        hass: HomeAssistant,
        config: ConfigEntry,
        config_entry_data: ConfigEntryData,
        humidifier: str,
        available_preset_modes: dict[str, dict[str, Any]],
    ) -> None:
        """Initialize the humidifier."""

        super().__init__(hass, config, config_entry_data)

        self._description = HUMIDIFIER_TYPES[humidifier]

        model = config_entry_data.device_information.model
        device_id = config_entry_data.device_information.device_id
        self._attr_unique_id = f"{model}-{device_id}-{humidifier.lower()}"

        self._available_preset_modes = available_preset_modes

        self._power_key = self._description[FanAttributes.POWER]
        self._function_key = self._description[FanAttributes.FUNCTION]
        self._humidity_target_key = humidifier.partition("#")[0]
        self._switch = self._description[FanAttributes.SWITCH]

        self._attr_min_humidity = self._description[FanAttributes.MIN_HUMIDITY]
        self._attr_max_humidity = self._description[FanAttributes.MAX_HUMIDITY]

        # 2-in-1 devices have a switch to select humidification vs purification
        if self._switch:
            self._attr_supported_features = HumidifierEntityFeature.MODES
            self._attr_available_modes = [
                FanFunction.PURIFICATION,
                FanFunction.PURIFICATION_HUMIDIFICATION,
            ]

        # pure humidification devices are identified by the function being the power and have the fan modes as modes
        elif self._function_key == self._power_key:
            self._attr_supported_features = HumidifierEntityFeature.MODES
            self._attr_available_modes = list(self._available_preset_modes)

    @property
    def action(self) -> str | None:
        """Return the current action."""
        function_status = self._device_status.get(self._function_key)
        if function_status is None:
            return None

        if function_status == self._description[FanAttributes.HUMIDIFYING]:
            return HumidifierAction.HUMIDIFYING

        return HumidifierAction.IDLE

    @property
    def current_humidity(self) -> int | None:
        """Return the current humidity."""
        return safe_int(self._device_status.get(self._description[FanAttributes.HUMIDITY]))

    @property
    def target_humidity(self) -> int | None:
        """Return the target humidity."""
        return safe_int(self._device_status.get(self._humidity_target_key))

    @property
    def mode(self) -> str | None:
        """Return the current mode."""

        #  first we treat 2-in-1 devices
        if self._switch:
            function_status = self._device_status.get(self._function_key)
            if function_status is None:
                return None
            if function_status == self._description[FanAttributes.HUMIDIFYING]:
                return FanFunction.PURIFICATION_HUMIDIFICATION
            return FanFunction.PURIFICATION

        # then we treat pure humidification devices
        if self._function_key == self._power_key:
            for preset_mode, status_pattern in self._available_preset_modes.items():
                for k, v in status_pattern.items():
                    status = self._device_status.get(k)
                    if status != v:
                        break
                else:
                    return preset_mode

        # no mode found
        return None

    async def async_set_mode(self, mode: str) -> None:
        """Set the mode of the humidifier."""
        # unlike for fans, Home Assistant does not check the mode itself
        if mode not in self._attr_available_modes:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_mode",
                translation_placeholders={
                    "mode": mode,
                    "modes": ", ".join(self._attr_available_modes),
                },
            )

        if self._switch:
            # first we treat the 2-in-1 devices
            humidify = mode == FanFunction.PURIFICATION_HUMIDIFICATION
            values = {
                self._power_key: self._description[FanAttributes.ON],
                self._function_key: self._description[
                    FanAttributes.HUMIDIFYING if humidify else FanAttributes.IDLE
                ],
            }
        else:
            # then we treat pure humidification devices
            values = self._available_preset_modes[mode]
        await self._async_send(values)

    @property
    def is_on(self) -> bool | None:
        """Return the device state independent of the humidifier function."""
        value = self._device_status.get(self._power_key)
        return None if value is None else value != self._description[FanAttributes.OFF]

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn on the device."""
        await self._async_send({self._power_key: self._description[FanAttributes.ON]})

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn off the device."""
        await self._async_send({self._power_key: self._description[FanAttributes.OFF]})

    async def async_set_humidity(self, humidity: int) -> None:
        """Select target humidity."""
        step = self._description[FanAttributes.STEP]

        # if the plus/minus button is pressed, the target humidity is increased/decreased by 1
        # but we use the step to increase/decrease the humidity
        current_target = self.target_humidity
        if current_target is not None and abs(humidity - current_target) == 1:
            humidity = current_target + (humidity - current_target) * step

        # now let's make sure we're on the steps and inside the boundaries
        target = round(humidity / step) * step
        target = max(self._attr_min_humidity, min(target, self._attr_max_humidity))
        await self._async_send({self._humidity_target_key: target})
