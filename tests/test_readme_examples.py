"""The automations in the README are valid and work with the entities a new user gets."""

from collections.abc import AsyncGenerator
from pathlib import Path
import re
from typing import Any
from unittest.mock import AsyncMock

import pytest
from pytest_homeassistant.common import async_mock_service
import yaml

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from .conftest import LiveClient, make_entry
from .const import STATUS_AC2889

README = Path(__file__).resolve().parents[1] / "README.md"


def _examples() -> list[dict[str, Any]]:
    """Return the automations under "Examples"."""
    section = README.read_text(encoding="utf-8").split("\n## Examples\n")[1].split("\n## ")[0]
    return [yaml.safe_load(block) for block in re.findall(r"```yaml\n(.*?)```", section, re.S)]


@pytest.fixture
async def automations(
    hass: HomeAssistant, mock_connect: AsyncMock, tmp_path: Path
) -> AsyncGenerator[list[dict[str, Any]]]:
    """Set up a purifier and all examples."""
    mock_connect.return_value = LiveClient(STATUS_AC2889)
    entry = make_entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    # the automation integration writes its default blueprints to the configuration folder
    hass.config.config_dir = str(tmp_path)
    examples = _examples()
    assert await async_setup_component(hass, "automation", {"automation": examples})
    await hass.async_block_till_done()
    yield examples
    # the entities become unavailable when the entry is unloaded; no example should react
    await hass.services.async_call("automation", "turn_off", {"entity_id": "all"}, blocking=True)
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_examples_are_valid(hass: HomeAssistant, automations: list[dict[str, Any]]) -> None:
    """Home Assistant accepts every example, and the entities in it exist."""
    states = hass.states.async_all("automation")
    assert len(automations) == 3
    assert {state.name for state in states} == {item["alias"] for item in automations}
    assert {state.state for state in states} == {"on"}
    for entity_id in set(re.findall(r"\w+\.bedroom\w*", str(automations))):
        assert hass.states.get(entity_id) is not None, entity_id
    modes = hass.states.get("fan.bedroom").attributes["preset_modes"]  # type: ignore[union-attr]
    assert {"turbo", "auto", "sleep"} <= set(modes)


async def test_night_mode_runs(hass: HomeAssistant, automations: list[dict[str, Any]]) -> None:
    """The night mode example calls the right actions."""
    preset = async_mock_service(hass, "fan", "set_preset_mode")
    light = async_mock_service(hass, "light", "turn_off")

    await hass.services.async_call(
        "automation", "trigger", {"entity_id": "automation.purifier_in_night_mode"}, blocking=True
    )
    await hass.async_block_till_done()

    assert [call.data["preset_mode"] for call in preset] == ["sleep"]
    assert len(light) == 1
