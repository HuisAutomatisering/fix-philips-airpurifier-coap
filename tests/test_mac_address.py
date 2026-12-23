"""Tests for MAC address handling."""

from pathlib import Path
from unittest.mock import AsyncMock

import pytest

import custom_components.philips_airpurifier_local as integration
from custom_components.philips_airpurifier_local.helpers import (
    mac_from_arp_table,
    normalize_connection_mac,
)
from homeassistant.core import HomeAssistant


def test_all_zero_mac_is_ignored() -> None:
    """All-zero MAC addresses must not be used for device registry connections."""

    assert normalize_connection_mac("00:00:00:00:00:00") is None


def test_broadcast_mac_is_ignored() -> None:
    """Broadcast MAC addresses must not be used for device registry connections."""

    assert normalize_connection_mac("ff:ff:ff:ff:ff:ff") is None


def test_normal_mac_is_accepted() -> None:
    """A normal unicast MAC must remain valid."""

    assert normalize_connection_mac("6A:96:FB:2B:9B:CF") == "6a:96:fb:2b:9b:cf"


def test_missing_mac_is_ignored() -> None:
    """Missing MAC values must not create a device registry connection."""

    assert normalize_connection_mac(None) is None


ARP_TABLE = """\
IP address       HW type     Flags       HW address            Mask     Device
192.168.1.5      0x1         0x2         aa:aa:aa:aa:aa:aa     *        end0
192.168.1.50     0x1         0x0         00:00:00:00:00:00     *        wlan0
192.168.1.50     0x1         0x2         68:79:C4:01:02:03     *        end0
192.168.1.51     0x1         0x0         00:00:00:00:00:00     *        end0
"""


def test_mac_from_arp_table() -> None:
    """The MAC address belongs to exactly the given address and is really known."""
    assert mac_from_arp_table(ARP_TABLE, {"192.168.1.50"}) == "68:79:c4:01:02:03"
    assert mac_from_arp_table(ARP_TABLE, {"192.168.1.51"}) is None
    assert mac_from_arp_table(ARP_TABLE, {"192.168.1.52"}) is None
    assert mac_from_arp_table(ARP_TABLE, {"fe80::1"}) is None
    assert mac_from_arp_table("", {"192.168.1.50"}) is None


async def test_mac_address_of_host(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The MAC address is found by IP address and by host name, without failing on errors."""
    table = tmp_path / "arp"
    table.write_text(ARP_TABLE)
    monkeypatch.setattr(integration, "ARP_TABLE", str(table))
    lookup = AsyncMock(return_value=[(2, 1, 6, "", ("192.168.1.50", 0))])
    monkeypatch.setattr(hass.loop, "getaddrinfo", lookup)

    for host in ("192.168.1.50", "purifier"):
        mac = await integration.async_get_mac_address_from_host(hass, host)
        assert mac == "68:79:c4:01:02:03"

    # not Linux, or the table is not readable
    monkeypatch.setattr(integration, "ARP_TABLE", str(tmp_path / "missing"))
    assert await integration.async_get_mac_address_from_host(hass, "192.168.1.50") is None

    # unknown host name
    lookup.side_effect = OSError("Name or service not known")
    assert await integration.async_get_mac_address_from_host(hass, "purifier") is None
