"""Philips Air Purifier & Humidifier Heater."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, ClassVar

from homeassistant.components.climate import ClimateEntity
from homeassistant.components.climate.const import (
    ATTR_HVAC_MODE,
    SWING_OFF,
    SWING_ON,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_TEMPERATURE, MAJOR_VERSION, MINOR_VERSION, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import Entity

from .config_entry_data import ConfigEntryData, PhilipsConfigEntry
from .const import HEATER_TYPES, SWITCH_OFF, SWITCH_ON, FanAttributes, PresetMode
from .helpers import safe_float
from .philips import PhilipsGenericControlBase, available_features, available_patterns

# the coordinator sends one command at a time to each device
PARALLEL_UPDATES = 0

# Home Assistant 2026.11 renamed the climate temperature properties to native_*
# (the old names stop working in 2027.11). Use the names this version expects.
NATIVE_TEMPERATURE = (MAJOR_VERSION, MINOR_VERSION) >= (2026, 11)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PhilipsConfigEntry,
    async_add_entities: Callable[[list[Entity]], None],
) -> None:
    """Set up the climate platform."""
    data = entry.runtime_data
    model = data.device_information.model
    available = available_features(model, "AVAILABLE_HEATERS")
    async_add_entities(
        [
            PhilipsHeater(
                hass,
                entry,
                data,
                kind,
                available_patterns(model, "AVAILABLE_PRESET_MODES"),
                available_patterns(model, "KEY_OSCILLATION"),
                available_patterns(model, "KEY_HEATING_ACTION"),
            )
            for kind in HEATER_TYPES
            if kind in available
        ]
    )


class PhilipsHeater(PhilipsGenericControlBase, ClimateEntity):
    """Define a Philips AirPurifier heater."""

    if NATIVE_TEMPERATURE:
        _attr_native_temperature_unit: str = UnitOfTemperature.CELSIUS
    else:
        _attr_temperature_unit: str = UnitOfTemperature.CELSIUS
    _attr_hvac_modes: ClassVar[list[HVACMode]] = [
        HVACMode.OFF,
        HVACMode.HEAT,
        HVACMode.AUTO,
        HVACMode.FAN_ONLY,
    ]
    _attr_target_temperature_step: float | None = 1.0

    def __init__(
        self,
        hass: HomeAssistant,
        config: ConfigEntry,
        config_entry_data: ConfigEntryData,
        heater: str,
        available_preset_modes: dict[str, dict[str, Any]],
        available_oscillation: dict[str, dict[str, Any]],
        available_heating_actions: dict[str, dict[str, Any]],
    ) -> None:
        """Initialize the heater."""

        super().__init__(hass, config, config_entry_data)

        self._description: dict[str, Any] = HEATER_TYPES[heater]

        model = config_entry_data.device_information.model
        device_id = config_entry_data.device_information.device_id
        self._attr_unique_id = f"{model}-{device_id}-{heater.lower()}"

        # preset modes in the climate entity are used for HVAC, so we use fan modes
        self._heater_preset_modes: dict[str, dict[str, Any]] = available_preset_modes
        self._attr_preset_modes = list(available_preset_modes)
        # the automatic mode has another name on some models
        self._auto_preset = (
            PresetMode.AUTO_PLUS
            if PresetMode.AUTO_PLUS in available_preset_modes
            else PresetMode.AUTO
        )

        self._power_key = self._description[FanAttributes.POWER]
        self._temperature_target_key = heater.partition("#")[0]

        self._current_temperature_key = self._description[FanAttributes.TEMPERATURE]

        self._attr_min_temp = self._description[FanAttributes.MIN_TEMPERATURE]
        self._attr_max_temp = self._description[FanAttributes.MAX_TEMPERATURE]

        self._attr_supported_features = (
            ClimateEntityFeature.TARGET_TEMPERATURE
            | ClimateEntityFeature.PRESET_MODE
            | ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.TURN_OFF
        )

        # optional features: safe defaults when the model has them not
        self._oscillation_key: str | None = None
        self._oscillation_modes: dict[str, Any] = {}
        self._heating_action_key: str | None = None
        self._heating_action_map: dict[Any, HVACAction] = {}

        # some devices can oscillate
        if available_oscillation:
            self._oscillation_key = next(iter(available_oscillation.keys()))
            self._oscillation_modes = available_oscillation[self._oscillation_key]
            self._attr_supported_features |= ClimateEntityFeature.SWING_MODE
            self._attr_swing_modes = [SWING_ON, SWING_OFF]

        # some devices report heating action
        if available_heating_actions:
            self._heating_action_key = next(iter(available_heating_actions.keys()))
            self._heating_action_map = available_heating_actions[self._heating_action_key]

    def _get_target_temperature(self) -> float | None:
        """Return the target temperature in °C."""
        return safe_float(self._device_status.get(self._temperature_target_key))

    def _get_current_temperature(self) -> float | None:
        """Return the measured temperature in °C (follows the device updates)."""
        return safe_float(self._device_status.get(self._current_temperature_key))

    if NATIVE_TEMPERATURE:
        native_target_temperature = property(_get_target_temperature)
        native_current_temperature = property(_get_current_temperature)
    else:
        target_temperature = property(_get_target_temperature)
        current_temperature = property(_get_current_temperature)

    @property
    def hvac_action(self) -> HVACAction | None:
        """Return the current HVAC action."""
        if self.is_on is None:
            return None
        if not self.is_on:
            return HVACAction.OFF

        if self._heating_action_key is None:
            return HVACAction.HEATING
        value = self._device_status.get(self._heating_action_key)
        if isinstance(value, str | int | float | bool) and value in self._heating_action_map:
            return self._heating_action_map[value]
        return HVACAction.HEATING

    @property
    def hvac_mode(self) -> HVACMode | None:
        """Return the current HVAC mode."""
        if self.is_on is None:
            return None
        if not self.is_on:
            return HVACMode.OFF
        if self.preset_mode == self._auto_preset:
            return HVACMode.AUTO
        if self.preset_mode == PresetMode.VENTILATION:
            return HVACMode.FAN_ONLY
        return HVACMode.HEAT

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Set the HVAC mode of the heater."""
        if hvac_mode == HVACMode.OFF:
            await self.async_turn_off()
        elif hvac_mode == HVACMode.AUTO:
            await self.async_set_preset_mode(self._auto_preset)
        elif hvac_mode == HVACMode.FAN_ONLY:
            await self.async_set_preset_mode(PresetMode.VENTILATION)
        else:
            await self.async_set_preset_mode(PresetMode.LOW)

    @property
    def preset_mode(self) -> str | None:
        """Return the current fan mode."""

        for fan_mode, status_pattern in self._heater_preset_modes.items():
            for k, v in status_pattern.items():
                status = self._device_status.get(k)
                if status != v:
                    break
            else:
                return fan_mode

        # no mode found
        return None

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        """Set the fan mode of the heater; Home Assistant only passes on one from the list."""
        await self._async_send(self._heater_preset_modes[preset_mode])

    @property
    def swing_mode(self) -> str | None:
        """Return the current swing mode."""
        value = self._device_status.get(self._oscillation_key)
        if value is None:
            return None
        return SWING_OFF if value == self._oscillation_modes[SWITCH_OFF] else SWING_ON

    async def async_set_swing_mode(self, swing_mode: str) -> None:
        """Set the swing mode of the heater (only offered by heaters that can oscillate)."""
        value = self._oscillation_modes[SWITCH_ON if swing_mode == SWING_ON else SWITCH_OFF]
        await self._async_send({self._oscillation_key: value})

    @property
    def is_on(self) -> bool | None:
        """Return the device state."""
        value = self._device_status.get(self._power_key)
        return None if value is None else value != self._description[FanAttributes.OFF]

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn on the device."""
        await self._async_send({self._power_key: self._description[FanAttributes.ON]})

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn off the device."""
        await self._async_send({self._power_key: self._description[FanAttributes.OFF]})

    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Select target temperature; Home Assistant checks the range."""
        if (hvac_mode := kwargs.get(ATTR_HVAC_MODE)) is not None:
            await self.async_set_hvac_mode(hvac_mode)
        target = max(self._attr_min_temp, min(int(kwargs[ATTR_TEMPERATURE]), self._attr_max_temp))
        await self._async_send({self._temperature_target_key: target})
