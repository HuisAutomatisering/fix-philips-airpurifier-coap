"""Config flow for the Philips AirPurifier integration."""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import AbortFlow
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo

from .coap_client import CoAPClient
from .const import CONF_DEVICE_ID, CONF_MODEL, CONF_STATUS, DOMAIN, PhilipsApi
from .helpers import MAX_HOST_LENGTH, coap_host, extract_model, extract_name, redact_status
from .philips import model_to_class

_LOGGER = logging.getLogger(__name__)

# seconds to wait for the CoAP handshake; the client limits the time for the status
CONNECT_TIMEOUT = 30
# hass.data key for the per-host connection locks of the config flows
CONNECT_LOCKS = f"{DOMAIN}_connect_locks"


class CannotConnect(HomeAssistantError):
    """Error to indicate that the device could not be reached."""


def host_valid(host: str) -> bool:
    """Return True if hostname or IP address is valid."""
    if not host or len(host) > MAX_HOST_LENGTH:
        return False
    try:
        if ipaddress.ip_address(host).version in [4, 6]:
            return True
    except ValueError:
        pass
    disallowed = re.compile(r"[^a-zA-Z\d\-]")
    return all(x and not disallowed.search(x) for x in host.split("."))


def _connect_lock(hass: HomeAssistant, host: str) -> asyncio.Lock:
    """Return the lock that allows only one setup connection per device at a time."""
    locks: dict[str, asyncio.Lock] = hass.data.setdefault(CONNECT_LOCKS, {})
    return locks.setdefault(host, asyncio.Lock())


async def async_fetch_status(hass: HomeAssistant, host: str) -> dict[str, Any]:
    """Connect to the device and return its current status.

    Only one connection per device at a time: Philips devices get confused by
    parallel sessions (for example DHCP discovery and a manual setup).
    Problems are logged at debug level only, the user sees them in the form.

    Raises TimeoutError when the device does not answer in time and
    CannotConnect for any other connection problem.
    """
    async with _connect_lock(hass, host):
        client: CoAPClient | None = None
        try:
            async with asyncio.timeout(CONNECT_TIMEOUT):
                client = await CoAPClient.create(coap_host(host))
                _LOGGER.debug("got a valid client for host %s", host)

            status, _ = await client.get_status()
            _LOGGER.debug("got status for host %s: %s", host, redact_status(status))

        except TimeoutError:
            _LOGGER.debug("Timeout, host %s doesn't answer (yet)", host)
            raise
        except Exception as ex:  # aiocoap raises many different error types
            _LOGGER.debug("Failed to connect to host %s: %s", host, ex)
            raise CannotConnect(str(ex)) from ex
        finally:
            if client is not None:
                try:
                    await client.shutdown()
                # closing a half-open client must not hide the real result; logged, not raised
                except Exception as ex:  # noqa: BLE001
                    _LOGGER.debug("Error while closing client for host %s: %s", host, ex)

    if not isinstance(status, dict):
        _LOGGER.debug("Unexpected status format from host %s", host)
        raise CannotConnect("unexpected status format")
    return status


def resolve_model(status: dict[str, Any]) -> str | None:
    """Return the supported model key for a device status, or None if unsupported."""
    model = extract_model(status)
    wifi_version = str(status.get(PhilipsApi.WIFI_VERSION) or "")
    model_long = f"{model} {wifi_version.split('@')[0]}"
    model_family = model[:6]

    for candidate in (model, model_long, model_family):
        if candidate and candidate in model_to_class:
            _LOGGER.debug("Model %s supported", candidate)
            return candidate

    _LOGGER.warning("Model %s of family %s not supported", model, model_family)
    return None


class PhilipsAirPurifierConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle config flow for Philips AirPurifier."""

    VERSION = 1
    MINOR_VERSION = 2

    def __init__(self) -> None:
        """Initialize."""
        self._title = ""
        self._data: dict[str, Any] = {}

    async def async_step_dhcp(self, discovery_info: DhcpServiceInfo) -> ConfigFlowResult:
        """Handle a device found by DHCP discovery."""
        _LOGGER.debug("async_step_dhcp: device found at %s", discovery_info.ip)

        host = discovery_info.ip

        # A configured device is recognised without connecting to it: DHCP renewals
        # would otherwise open a second session next to the running integration.
        mac = dr.format_mac(discovery_info.macaddress)
        registry = dr.async_get(self.hass)
        for entry in self._async_current_entries():
            devices = dr.async_entries_for_config_entry(registry, entry.entry_id)
            if any((dr.CONNECTION_NETWORK_MAC, mac) in device.connections for device in devices):
                await self.async_set_unique_id(entry.unique_id)
                self._abort_if_unique_id_configured(updates={CONF_HOST: host})
        self._async_abort_entries_match({CONF_HOST: host})

        try:
            status = await async_fetch_status(self.hass, host)
        except TimeoutError:
            return self.async_abort(reason="timeout")
        except CannotConnect:
            return self.async_abort(reason="cannot_connect")

        await self._async_identify(host, status)
        self.context["title_placeholders"] = {CONF_NAME: self._title}
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm the dhcp discovered device."""
        if user_input is not None:
            return self.async_create_entry(title=self._title, data=self._data)

        self._set_confirm_only()
        return self.async_show_form(
            step_id="confirm",
            description_placeholders={
                "model": self._data[CONF_MODEL],
                "name": self._data[CONF_NAME],
            },
        )

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Handle a device added manually by the user."""
        errors: dict[str, str] = {}
        host = ""

        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            # already configured at this address: no need to disturb the device
            self._async_abort_entries_match({CONF_HOST: host})
            status = await self._async_try_host(host, errors)
            if status is not None:
                await self._async_identify(host, status)
                return self.async_create_entry(title=self._title, data=self._data)

        return self._show_host_form("user", host, errors)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the address of a configured device."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        host = entry.data[CONF_HOST]

        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            if host == entry.data[CONF_HOST]:
                # nothing to test: a second connection would disturb the running one
                return self.async_update_reload_and_abort(entry)
            status = await self._async_try_host(host, errors)
            if status is not None:
                if status.get(PhilipsApi.DEVICE_ID) == entry.data[CONF_DEVICE_ID]:
                    return self.async_update_reload_and_abort(entry, data_updates={CONF_HOST: host})
                _LOGGER.debug("Device at %s is not the configured device", host)
                errors[CONF_HOST] = "different_device"

        return self._show_host_form("reconfigure", host, errors)

    def _show_host_form(self, step_id: str, host: str, errors: dict[str, str]) -> ConfigFlowResult:
        """Ask for the address of the device."""
        return self.async_show_form(
            step_id=step_id,
            data_schema=vol.Schema({vol.Required(CONF_HOST, default=host): cv.string}),
            errors=errors,
        )

    async def _async_try_host(self, host: str, errors: dict[str, str]) -> dict[str, Any] | None:
        """Return the status of the device at an address, or add the problem to errors."""
        if not host_valid(host):
            errors[CONF_HOST] = "host"
            return None
        try:
            return await async_fetch_status(self.hass, host)
        except TimeoutError:
            errors[CONF_HOST] = "timeout"
        except CannotConnect:
            errors[CONF_HOST] = "connect"
        return None

    async def _async_identify(self, host: str, status: dict[str, Any]) -> None:
        """Store what is needed for a new entry, or abort for a known or unsupported device."""
        device_id = status.get(PhilipsApi.DEVICE_ID)
        if not device_id or not isinstance(device_id, str):
            raise AbortFlow("model_unsupported")

        # a known device at a new address: update the address, the entry reloads by itself
        await self.async_set_unique_id(device_id)
        self._abort_if_unique_id_configured(updates={CONF_HOST: host})

        model = resolve_model(status)
        if model is None:
            raise AbortFlow("model_unsupported")

        name = extract_name(status)
        self._title = f"{extract_model(status)} {name}"
        self._data = {
            CONF_HOST: host,
            CONF_MODEL: model,
            CONF_NAME: name,
            CONF_DEVICE_ID: device_id,
            CONF_STATUS: status,
        }
