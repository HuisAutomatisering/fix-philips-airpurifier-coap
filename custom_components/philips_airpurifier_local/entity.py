"""Base entity for the Philips AirPurifier integration."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.entity import Entity

from .config_entry_data import ConfigEntryData
from .const import DOMAIN, MANUFACTURER, PhilipsApi
from .custom_icons import PAP_ENTITY_ICONS
from .helpers import extract_model


class PhilipsEntity(Entity):
    """Class to represent a generic Philips entity."""

    _attr_has_entity_name = True

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        config_entry_data: ConfigEntryData,
    ) -> None:
        """Initialize the PhilipsEntity."""

        super().__init__()

        self.hass = hass
        self.config_entry = entry
        self.config_entry_data = config_entry_data
        self.coordinator = self.config_entry_data.coordinator

        name = self.config_entry_data.device_information.name
        model = extract_model(self._device_status)

        device_id = self.config_entry_data.device_information.device_id
        self._attr_device_info = DeviceInfo(
            name=name,
            manufacturer=MANUFACTURER,
            model=model,
            sw_version=str(self._device_status.get(PhilipsApi.WIFI_VERSION) or "") or None,
            serial_number=device_id,
            identifiers={(DOMAIN, device_id)},
            connections={(CONNECTION_NETWORK_MAC, self.config_entry_data.device_information.mac)}
            if self.config_entry_data.device_information.mac is not None
            else set(),
        )

    @property
    def should_poll(self) -> bool:
        """No need to poll. Coordinator notifies entity of updates."""
        return False

    @property
    def available(self) -> bool:
        """Return if the device is available."""
        return self.coordinator.available

    @property
    def icon(self) -> str | None:
        """Return an explicit icon, or the Philips (pap:) icon for the current state."""
        if (icon := super().icon) is not None:
            return icon
        return self._pap_icon()

    def _pap_icon(self) -> str | None:
        """Return the Philips icon for this entity and its state, if there is one.

        Returns None when no Philips icon is defined, so the MDI icon from
        icons.json is used instead.
        """
        platform = getattr(self, "platform", None)
        if platform is None or self.translation_key is None:
            return None
        icons = PAP_ENTITY_ICONS.get(platform.domain, {}).get(self.translation_key)
        if not icons:
            return None
        return icons.get("state", {}).get(str(self.state), icons.get("default"))

    @property
    def _device_status(self) -> dict[str, Any]:
        """Return the status of the device."""
        return self.coordinator.status

    async def async_added_to_hass(self) -> None:
        """Register with hass that routine got added."""

        remove_callback = self.coordinator.async_add_listener(self._handle_coordinator_update)

        self.async_on_remove(remove_callback)

    async def _async_send(self, values: dict[str, Any]) -> None:
        """Send values to the device and show the result right away.

        The coordinator raises an error when the device does not confirm the
        command; the entity then keeps its old state.
        """
        await self.coordinator.async_set_control_values(values)
        self._device_status.update(values)
        self._handle_coordinator_update()

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.config_entry_data.latest_status = self._device_status
        self.async_write_ha_state()
