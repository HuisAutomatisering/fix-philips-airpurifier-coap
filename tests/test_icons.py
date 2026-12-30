"""Tests for the Philips icons: serving them, and an icon for every entity."""

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.philips_airpurifier_local import ListingView, async_setup
from custom_components.philips_airpurifier_local.const import ICON, LOADER_URL, PresetMode
from custom_components.philips_airpurifier_local.custom_icons import PAP_ENTITY_ICONS
from homeassistant.core import HomeAssistant

from .conftest import DOMAIN_MODULE, LiveClient, make_entry
from .const import STATUS_AC2889

INTEGRATION = Path(__file__).parents[1] / "custom_components" / "philips_airpurifier_local"
FILES = {f"pap:{path.stem}" for path in (INTEGRATION / "pap_icons" / "pap").glob("*.svg")}


async def test_icons_are_served(hass: HomeAssistant) -> None:
    """The setup registers the icon files, the login-only list and the loader script."""
    hass.http = MagicMock(async_register_static_paths=AsyncMock())
    with patch(f"{DOMAIN_MODULE}.add_extra_js_url") as add_js:
        assert await async_setup(hass, {})

    add_js.assert_called_once_with(hass, LOADER_URL)
    assert hass.http.async_register_static_paths.await_count == 2
    (view,) = hass.http.register_view.call_args.args
    assert view.requires_auth

    listing = ListingView("/list", str(INTEGRATION / "pap_icons" / "pap"), hass)
    names = {item["name"].strip("/") for item in json.loads(await listing.get(None))}
    assert {f"pap:{name}" for name in names} == FILES


def _icons(value: object) -> set[str]:
    """Return every icon name in a nested structure."""
    if isinstance(value, dict):
        return set().union(*(_icons(item) for item in value.values()))
    return {str(value)}


def test_used_icons_exist() -> None:
    """Every Philips icon that the code uses has a file."""
    used = {str(icon) for icon in ICON} | set(PresetMode.ICON_MAP.values())
    used |= _icons(PAP_ENTITY_ICONS)
    assert used <= FILES


def test_turbo_has_its_own_icon() -> None:
    """Turbo does not look like speed 3, on the preset buttons and on the fan itself."""
    icons = json.loads((INTEGRATION / "icons.json").read_text(encoding="utf-8"))
    for platform in icons["entity"].values():
        for entity in platform.values():
            presets = entity.get("state_attributes", {}).get("preset_mode", {}).get("state", {})
            if "turbo" in presets:
                assert presets["turbo"] == "mdi:fan-plus"
                assert presets["turbo"] != presets["speed_3"]

    icon_map = PresetMode.ICON_MAP
    assert icon_map[PresetMode.TURBO] == ICON.TURBO
    assert icon_map[PresetMode.TURBO] != icon_map[PresetMode.SPEED_3]


@pytest.mark.parametrize(
    ("level", "icon"), [(0, "pap:water_refill"), (60, "mdi:water"), (None, "pap:water_refill")]
)
async def test_icon_follows_the_level(
    hass: HomeAssistant, mock_connect: AsyncMock, level: int | None, icon: str
) -> None:
    """The water level warns with another icon when the tank is empty."""
    status = {**STATUS_AC2889, "wl": level}
    mock_connect.return_value = LiveClient(status)
    entry = make_entry(hass, {"status": status})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    state = hass.states.get("sensor.bedroom_water_level")
    assert state is not None
    assert state.attributes["icon"] == icon
    assert await hass.config_entries.async_unload(entry.entry_id)
