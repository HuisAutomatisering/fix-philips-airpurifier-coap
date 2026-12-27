"""Support for Philips AirPurifier with CoAP."""

from __future__ import annotations

import asyncio
import json
import logging
from os import walk
from pathlib import Path

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.const import CONF_HOST, CONF_NAME, EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Event, HomeAssistant
from homeassistant.exceptions import ConfigEntryError, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.http import HomeAssistantView

from .coap_client import CoAPClient
from .config_entry_data import ConfigEntryData, PhilipsConfigEntry
from .const import (
    CONF_DEVICE_ID,
    CONF_MODEL,
    CONF_STATUS,
    DOMAIN,
    ICONLIST_URL,
    ICONS_PATH,
    ICONS_URL,
    LOADER_PATH,
    LOADER_URL,
    PAP,
    PhilipsApi,
)
from .coordinator import Coordinator
from .helpers import coap_host, mac_from_arp_table
from .model import DeviceInformation
from .philips import model_to_class

_LOGGER = logging.getLogger(__name__)


PLATFORMS = [
    "binary_sensor",
    "climate",
    "fan",
    "humidifier",
    "light",
    "number",
    "select",
    "sensor",
    "switch",
]

CONFIG_SCHEMA = cv.empty_config_schema(DOMAIN)

# IP and MAC addresses of the devices this computer talks to, kept by Linux
ARP_TABLE = "/proc/net/arp"


# icons code thanks to Thomas Loven:
# https://github.com/thomasloven/hass-fontawesome/blob/master/custom_components/fontawesome/__init__.py


class ListingView(HomeAssistantView):
    """Provide a json list of the used icons."""

    # only logged-in users may list the icons (the frontend fetches it with auth)
    requires_auth = True

    def __init__(self, url, iconpath, hass) -> None:
        """Initialize the ListingView with a URL and icon path."""
        self.url = url
        self.iconpath = iconpath
        self.hass: HomeAssistant = hass
        self.name = "Icon Listing"

    async def get(self, request, *args):
        """Call executor to avoid blocking I/O call to get list of used icons."""
        return await self.hass.async_add_executor_job(self.get_icons_list, self.iconpath)

    def get_icons_list(self, iconpath):
        """Handle GET request to provide a JSON list of the used icons."""
        icons = []
        for dirpath, _dirnames, filenames in walk(iconpath):
            icons.extend(
                [
                    {"name": (Path(dirpath[len(self.iconpath) :]) / fn[:-4]).as_posix()}
                    for fn in filenames
                    if fn.endswith(".svg")
                ]
            )
        return json.dumps(icons)


async def async_setup(hass: HomeAssistant, config) -> bool:
    """Set up the icons for the Philips AirPurifier integration."""
    _LOGGER.debug("async_setup called")

    await hass.http.async_register_static_paths(
        [StaticPathConfig(LOADER_URL, hass.config.path(LOADER_PATH), True)]
    )
    add_extra_js_url(hass, LOADER_URL)

    iset = PAP
    iconpath = hass.config.path(ICONS_PATH + "/" + iset)
    await hass.http.async_register_static_paths(
        [StaticPathConfig(ICONS_URL + "/" + iset, iconpath, True)]
    )
    hass.http.register_view(ListingView(ICONLIST_URL + "/" + iset, iconpath, hass))

    return True


async def async_get_mac_address_from_host(hass: HomeAssistant, host: str) -> str | None:
    """Return the MAC address of a connected device, or None if it is not known.

    Linux remembers the MAC address of every IPv4 device on the local network it
    talks to, so call this after connecting. Nothing is sent to the device.
    """
    try:
        # a plain IP address is returned as it is, a host name is looked up
        addresses = {str(info[4][0]) for info in await hass.loop.getaddrinfo(host, None)}
        table = await hass.async_add_executor_job(Path(ARP_TABLE).read_text)
    except (OSError, UnicodeError) as ex:
        _LOGGER.debug("Cannot look up the MAC address of host %s: %s", host, ex)
        return None
    return mac_from_arp_table(table, addresses)


async def _async_complete_device_info(hass: HomeAssistant, entry: PhilipsConfigEntry) -> None:
    """Update what is only known once the device answers: its MAC address and version."""
    coordinator = entry.runtime_data.coordinator
    device = entry.runtime_data.device_information
    await coordinator.first_status.wait()

    mac = device.mac or await async_get_mac_address_from_host(hass, device.host)
    version = coordinator.status.get(PhilipsApi.WIFI_VERSION)
    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, device.device_id)},
        connections={(dr.CONNECTION_NETWORK_MAC, mac)} if mac else set(),
        sw_version=str(version) if version else None,
    )


async def async_migrate_entry(hass: HomeAssistant, entry: PhilipsConfigEntry) -> bool:
    """Migrate an old config entry."""
    if entry.version > 1:
        # made by a newer, incompatible version
        return False

    if entry.minor_version < 2:
        # the address used to be an option; now it is changed with Reconfigure
        data = {**entry.data}
        options = {**entry.options}
        if host := options.pop(CONF_HOST, None):
            data[CONF_HOST] = host
        hass.config_entries.async_update_entry(entry, data=data, options=options, minor_version=2)

    return True


async def async_setup_entry(hass: HomeAssistant, entry: PhilipsConfigEntry) -> bool:
    """Set up the Philips AirPurifier integration."""

    host = entry.data[CONF_HOST]
    model = entry.data[CONF_MODEL]
    status = entry.data.get(CONF_STATUS)

    _LOGGER.debug("async_setup_entry called for host %s", host)

    if model not in model_to_class:
        raise ConfigEntryError(
            translation_domain=DOMAIN,
            translation_key="model_unsupported",
            translation_placeholders={"model": model},
        )

    client: CoAPClient | None = None
    connect_error: Exception | None = None
    try:
        client = await asyncio.wait_for(CoAPClient.create(coap_host(host)), timeout=25)
        _LOGGER.debug("got a valid client for host %s", host)

    except Exception as ex:
        _LOGGER.debug("Failed to connect to host %s: %s", host, ex)
        if status is None:
            # an old entry without a stored status: unknown which entities it needs
            raise ConfigEntryNotReady(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"host": host},
            ) from ex
        connect_error = ex

    coordinator = Coordinator(hass, entry, client, coap_host(host), status)
    if connect_error is not None:
        # an unplugged purifier is unavailable, not a failed setup: keep trying
        coordinator.connection_lost(str(connect_error) or type(connect_error).__name__)

    if status is None:
        _LOGGER.debug("No status data stored for model %s, fetching it", model)
        try:
            await coordinator.async_first_refresh()
        except ConfigEntryNotReady:
            # release the client and the reconnect timer before Home Assistant retries
            await coordinator.shutdown()
            raise
        status = coordinator.status
        hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_STATUS: status})

    # store the runtime data on the config entry
    entry.runtime_data = ConfigEntryData(
        device_information=DeviceInformation(
            host=host,
            mac=await async_get_mac_address_from_host(hass, host),
            model=model,
            name=entry.data[CONF_NAME],
            device_id=entry.data[CONF_DEVICE_ID],
        ),
        coordinator=coordinator,
        latest_status=status,
    )

    # Home Assistant does not unload config entries when it stops, so close the
    # connection on the stop event too; the listener is removed again on unload
    async def _async_close_on_stop(_event: Event) -> None:
        await coordinator.shutdown()

    entry.async_on_unload(hass.bus.async_listen(EVENT_HOMEASSISTANT_STOP, _async_close_on_stop))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    entry.async_create_background_task(
        hass, _async_complete_device_info(hass, entry), f"{DOMAIN} device info"
    )

    return True


async def async_unload_entry(hass: HomeAssistant, entry: PhilipsConfigEntry) -> bool:
    """Unload a config entry."""

    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        await entry.runtime_data.coordinator.shutdown()

    return unload_ok
