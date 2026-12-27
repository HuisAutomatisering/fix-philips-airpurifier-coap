"""Philips Air Purifier & Humidifier Lights."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_EFFECT,
    EFFECT_OFF,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ENTITY_CATEGORY
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import Entity

from .config_entry_data import ConfigEntryData, PhilipsConfigEntry
from .const import (
    DIMMABLE,
    LIGHT_TYPES,
    SWITCH_AUTO,
    SWITCH_MEDIUM,
    SWITCH_OFF,
    SWITCH_ON,
    FanAttributes,
)
from .entity import PhilipsEntity
from .helpers import safe_int
from .philips import available_features

# the coordinator sends one command at a time to each device
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PhilipsConfigEntry,
    async_add_entities: Callable[[list[Entity]], None],
) -> None:
    """Set up the light platform."""
    data = entry.runtime_data
    available = available_features(data.device_information.model, "AVAILABLE_LIGHTS")
    async_add_entities(
        [PhilipsLight(hass, entry, data, kind) for kind in LIGHT_TYPES if kind in available]
    )


class PhilipsLight(PhilipsEntity, LightEntity):
    """Define a Philips AirPurifier light."""

    def __init__(
        self,
        hass: HomeAssistant,
        config: ConfigEntry,
        config_entry_data: ConfigEntryData,
        kind: str,
    ) -> None:
        """Initialize the light."""

        super().__init__(hass, config, config_entry_data)

        description = LIGHT_TYPES[kind]
        self._on = description[SWITCH_ON]
        self._off = description[SWITCH_OFF]
        self._dimmable = description.get(DIMMABLE, False)
        # special device values, only for some dimmable lights
        self._medium: int | None = description.get(SWITCH_MEDIUM)
        self._auto: int | None = description.get(SWITCH_AUTO)
        self._attr_translation_key = description[FanAttributes.LABEL]
        self._attr_entity_category = description.get(CONF_ENTITY_CATEGORY)

        if self._dimmable:
            self._attr_color_mode = ColorMode.BRIGHTNESS
            self._attr_supported_color_modes = {ColorMode.BRIGHTNESS}
        else:
            self._attr_color_mode = ColorMode.ONOFF
            self._attr_supported_color_modes = {ColorMode.ONOFF}
        if self._auto is not None:
            self._attr_effect_list = [SWITCH_AUTO]
            self._attr_supported_features = LightEntityFeature.EFFECT

        model = config_entry_data.device_information.model
        device_id = config_entry_data.device_information.device_id
        self._attr_unique_id = f"{model}-{device_id}-{kind.lower()}"
        self.kind = kind.partition("#")[0]

    @property
    def _value(self) -> int | None:
        """Return the value of the light as reported by the device."""
        return safe_int(self._device_status.get(self.kind))

    @property
    def is_on(self) -> bool | None:
        """Return if the light is on."""
        value = self._value
        return None if value is None else value != int(self._off)

    @property
    def effect(self) -> str | None:
        """Return "auto" while the device chooses the brightness itself."""
        if self._auto is None:
            return None
        return SWITCH_AUTO if self._value == self._auto else EFFECT_OFF

    @property
    def brightness(self) -> int | None:
        """Return the brightness of the light."""
        value = self._value
        if not self._dimmable or value is None or value == self._auto:
            return None
        if value == self._medium:
            return 128
        try:
            return min(255, max(0, round(255 * value / self._on)))
        except OverflowError:
            return None

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the light on."""
        value = self._on
        if kwargs.get(ATTR_EFFECT) == SWITCH_AUTO:
            value = self._auto
        elif self._dimmable and ATTR_BRIGHTNESS in kwargs:
            if self._medium is None:
                value = round(self._on * kwargs[ATTR_BRIGHTNESS] / 255)
            elif kwargs[ATTR_BRIGHTNESS] < 255:
                value = self._medium
        await self._async_send({self.kind: value})

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the light off."""
        await self._async_send({self.kind: self._off})
