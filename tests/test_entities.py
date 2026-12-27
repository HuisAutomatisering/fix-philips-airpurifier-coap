"""Every function of every supported model, used through Home Assistant's own actions."""

from collections.abc import Generator
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.philips_airpurifier_local.const import (
    BINARY_SENSOR_TYPES,
    FILTER_TYPES,
    SENSOR_TYPES,
    FanAttributes,
    PhilipsApi,
)
from custom_components.philips_airpurifier_local.philips import model_to_class
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNKNOWN, EntityCategory
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er

from .conftest import DOMAIN_MODULE, LiveClient, make_entry
from .const import DEVICE_ID, STATUS_AC2889

# a status with every key that any model can have
FULL_STATUS: dict[str, Any] = {
    **STATUS_AC2889,
    **dict.fromkeys(SENSOR_TYPES, 20),
    **dict.fromkeys(BINARY_SENSOR_TYPES, 0),
    **dict.fromkeys(FILTER_TYPES, 300),
    PhilipsApi.NEW_POWER: "ON",
    PhilipsApi.NEW2_POWER: 1,
    PhilipsApi.NEW_NAME: "Bedroom",
    PhilipsApi.NEW2_NAME: "Bedroom",
    PhilipsApi.CHILD_LOCK: False,
    PhilipsApi.FUNCTION: "P",
    PhilipsApi.TEMPERATURE: 21,
    PhilipsApi.RUNTIME: 123456789,
    PhilipsApi.RSSI: -60,
    PhilipsApi.HUMIDITY_TARGET: 50,
    "D03128": 50,
    PhilipsApi.NEW2_TARGET_TEMP: 20,
    PhilipsApi.NEW2_OSCILLATION: 0,
    PhilipsApi.NEW2_CHILD_LOCK: 0,
    PhilipsApi.NEW2_BEEP: 0,
    PhilipsApi.NEW2_STANDBY_SENSORS: 0,
    PhilipsApi.NEW2_AUTO_PLUS_AI: 0,
    PhilipsApi.NEW2_QUICKDRY_MODE: 0,
    PhilipsApi.NEW2_AUTO_QUICKDRY_MODE: 0,
    PhilipsApi.NEW2_DISPLAY_BACKLIGHT: 0,
    "D03105": 0,
    PhilipsApi.NEW_DISPLAY_BACKLIGHT: 0,
}


@pytest.fixture(autouse=True)
def no_waiting() -> Generator[None]:
    """Skip the pauses that the AC1214 needs between commands."""
    with patch(f"{DOMAIN_MODULE}.philips.AC1214_PAUSE", 0):
        yield


async def _setup(
    hass: HomeAssistant, connect: AsyncMock, model: str, **status: Any
) -> tuple[MockConfigEntry, LiveClient]:
    """Set up a device of a model that reports every possible status key."""
    full = {**FULL_STATUS, **status}
    client = connect.return_value = LiveClient(full)
    entry = make_entry(hass, {"model": model, "status": full})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry, client


async def _call(hass: HomeAssistant, entity_id: str, action: str, **data: Any) -> State:
    """Use an action and return the new state."""
    domain = entity_id.partition(".")[0]
    await hass.services.async_call(domain, action, {"entity_id": entity_id, **data}, blocking=True)
    await hass.async_block_till_done()
    state = hass.states.get(entity_id)
    assert state is not None
    return state


async def _check_fan(hass: HomeAssistant, state: State, patterns: dict[str, Any]) -> None:
    fan = state.entity_id
    for preset in state.attributes["preset_modes"]:
        new = (await _call(hass, fan, "set_preset_mode", preset_mode=preset)).attributes
        # two names can stand for the same setting; the first one is shown
        assert patterns[new["preset_mode"]] == patterns[preset]
    step = state.attributes.get("percentage_step")
    if step is not None and step < 100:
        for number in range(1, round(100 / step) + 1):
            new = await _call(hass, fan, "set_percentage", percentage=int(number * step))
            assert new.attributes["percentage"] == int(number * step)
    if "oscillating" in state.attributes:
        for oscillating in (True, False):
            new = await _call(hass, fan, "oscillate", oscillating=oscillating)
            assert new.attributes["oscillating"] is oscillating
    assert (await _call(hass, fan, "turn_off")).state == STATE_OFF
    assert (await _call(hass, fan, "turn_on")).state == STATE_ON
    preset = state.attributes["preset_modes"][0]
    assert (await _call(hass, fan, "turn_off")).state == STATE_OFF
    new = await _call(hass, fan, "turn_on", preset_mode=preset)
    assert new.state == STATE_ON
    assert new.attributes["preset_mode"] == preset
    if step is not None:
        assert (await _call(hass, fan, "set_percentage", percentage=0)).state == STATE_OFF
        new = await _call(hass, fan, "turn_on", percentage=100)
        assert (new.state, new.attributes["percentage"]) == (STATE_ON, 100)


async def _check_humidifier(hass: HomeAssistant, state: State) -> None:
    humidifier = state.entity_id
    low, high = state.attributes["min_humidity"], state.attributes["max_humidity"]
    for humidity in (low, high):
        new = await _call(hass, humidifier, "set_humidity", humidity=humidity)
        assert new.attributes["humidity"] == humidity
    # the minus button of the frontend asks for one less, the device knows bigger steps
    new = await _call(hass, humidifier, "set_humidity", humidity=high - 1)
    assert new.attributes["humidity"] in (high - 5, high - 10)
    for mode in state.attributes.get("available_modes", []):
        assert (await _call(hass, humidifier, "set_mode", mode=mode)).attributes["mode"] == mode
    if "available_modes" in state.attributes:
        with pytest.raises(ServiceValidationError) as error:
            await _call(hass, humidifier, "set_mode", mode="party")
        assert error.value.translation_key == "invalid_mode"
    assert (await _call(hass, humidifier, "turn_off")).state == STATE_OFF
    assert (await _call(hass, humidifier, "turn_on")).state == STATE_ON


async def _check_heater(hass: HomeAssistant, state: State) -> None:
    heater = state.entity_id
    for mode in state.attributes["hvac_modes"]:
        assert (await _call(hass, heater, "set_hvac_mode", hvac_mode=mode)).state == mode
    for preset in state.attributes["preset_modes"]:
        new = await _call(hass, heater, "set_preset_mode", preset_mode=preset)
        assert new.attributes["preset_mode"] == preset
    for swing in state.attributes["swing_modes"]:
        new = await _call(hass, heater, "set_swing_mode", swing_mode=swing)
        assert new.attributes["swing_mode"] == swing
    assert (await _call(hass, heater, "set_temperature", temperature=23)).attributes[
        "temperature"
    ] == 23
    new = await _call(hass, heater, "set_temperature", temperature=24, hvac_mode="auto")
    assert (new.state, new.attributes["temperature"]) == ("auto", 24)
    assert (await _call(hass, heater, "turn_off")).state == STATE_OFF
    assert (await _call(hass, heater, "turn_on")).state != STATE_OFF


async def _check_light(hass: HomeAssistant, state: State) -> None:
    light = state.entity_id
    assert (await _call(hass, light, "turn_on")).state == STATE_ON
    if state.attributes["supported_color_modes"] == ["brightness"]:
        for brightness in (128, 255):
            new = await _call(hass, light, "turn_on", brightness=brightness)
            assert new.attributes["brightness"] == pytest.approx(brightness, abs=2)
    if "effect_list" in state.attributes:
        new = await _call(hass, light, "turn_on", effect="auto")
        assert (new.attributes["effect"], new.attributes["brightness"]) == ("auto", None)
        # choosing a brightness ends the automatic mode
        new = await _call(hass, light, "turn_on", brightness=255)
        assert (new.attributes["effect"], new.attributes["brightness"]) == ("off", 255)
    assert (await _call(hass, light, "turn_off")).state == STATE_OFF


@pytest.mark.parametrize("model", sorted(model_to_class))
async def test_model(hass: HomeAssistant, mock_connect: AsyncMock, model: str) -> None:
    """Everything a model offers can be used, and the device confirms the result."""
    entry, _ = await _setup(hass, mock_connect, model)
    registry = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    states = [hass.states.get(item.entity_id) for item in registry if not item.disabled]
    assert states
    assert len({(item.domain, item.unique_id) for item in registry}) == len(registry)

    patterns: dict[str, Any] = {}
    for cls in reversed(model_to_class[model].__mro__):
        patterns.update(getattr(cls, "AVAILABLE_PRESET_MODES", {}))

    for state in states:
        assert state is not None
        domain = state.domain
        if domain == "fan":
            await _check_fan(hass, state, patterns)
        elif domain == "humidifier":
            await _check_humidifier(hass, state)
        elif domain == "climate":
            await _check_heater(hass, state)
        elif domain == "light":
            await _check_light(hass, state)
        elif domain == "switch":
            assert (await _call(hass, state.entity_id, "turn_on")).state == STATE_ON
            assert (await _call(hass, state.entity_id, "turn_off")).state == STATE_OFF
        elif domain == "select":
            for option in state.attributes["options"]:
                new = await _call(hass, state.entity_id, "select_option", option=option)
                assert new.state == option
        elif domain == "number":
            for value in (state.attributes["min"], state.attributes["max"]):
                new = await _call(hass, state.entity_id, "set_value", value=value)
                assert float(new.state) == value
        else:
            assert domain in ("sensor", "binary_sensor")
            assert state.state != STATE_UNKNOWN

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_ac1214_order_of_commands(hass: HomeAssistant, mock_connect: AsyncMock) -> None:
    """The AC1214 wants power, mode 'A' and the new mode one after the other."""
    entry, client = await _setup(hass, mock_connect, "AC1214", pwr="0", mode="P")

    await _call(hass, "fan.bedroom", "turn_on", preset_mode="speed_2")
    assert client.commands == [{"pwr": "1"}, {"mode": "A"}, {"mode": "M", "om": "2"}]

    # between speeds mode 'A' is not needed
    client.commands.clear()
    await _call(hass, "fan.bedroom", "set_percentage", percentage=100)
    assert client.commands == [{"mode": "M", "om": "t"}]
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_humidity_is_rounded_to_a_step(hass: HomeAssistant, mock_connect: AsyncMock) -> None:
    """The device and Home Assistant agree on the target, also without a known one."""
    entry, client = await _setup(hass, mock_connect, "AC3829", rhset=None)
    humidifier = "humidifier.bedroom"

    assert (await _call(hass, humidifier, "set_humidity", humidity=57)).attributes["humidity"] == 60
    assert (await _call(hass, humidifier, "set_humidity", humidity=61)).attributes["humidity"] == 70
    assert (await _call(hass, humidifier, "set_humidity", humidity=69)).attributes["humidity"] == 60
    assert [command["rhset"] for command in client.commands] == [60, 70, 60]
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_oscillation_angle_in_steps(hass: HomeAssistant, mock_connect: AsyncMock) -> None:
    """The angle is off, or at least the smallest angle the device knows."""
    entry, _ = await _setup(hass, mock_connect, "AMF870")
    number = "number.bedroom_oscillation"

    assert float((await _call(hass, number, "set_value", value=5)).state) == 30
    assert float((await _call(hass, number, "set_value", value=0)).state) == 0
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_filters_show_percent_or_hours(hass: HomeAssistant, mock_connect: AsyncMock) -> None:
    """With a total the filter life is a percentage, without it a number of hours."""
    entry, client = await _setup(
        hass, mock_connect, "AC2889", fltsts0=90, flttotal0=360, fltt0="A3", fltsts1=1200
    )

    percent = hass.states.get("sensor.bedroom_pre_filter")
    assert percent is not None
    assert (percent.state, percent.attributes["unit_of_measurement"]) == ("25", "%")
    assert "device_class" not in percent.attributes
    assert percent.attributes["total"] == 360
    assert percent.attributes["time_remaining"] == "90"

    hours = hass.states.get("sensor.bedroom_hepa_filter")
    assert hours is not None
    assert (hours.state, hours.attributes["unit_of_measurement"]) == ("1200", "h")
    assert hours.attributes["device_class"] == "duration"

    # an impossible total gives no value instead of an error
    client.push(flttotal0=0)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.bedroom_pre_filter").state == STATE_UNKNOWN  # type: ignore[union-attr]
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_registry_settings(hass: HomeAssistant, mock_connect: AsyncMock) -> None:
    """Settings and diagnostics have their category; the Wi-Fi signal is off by default."""
    entry, _ = await _setup(hass, mock_connect, "HU5710")
    registry = {
        item.unique_id.removeprefix(f"HU5710-{DEVICE_ID}-"): item
        for item in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    }

    assert registry[PhilipsApi.RSSI].disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert registry[PhilipsApi.RSSI].entity_category is EntityCategory.DIAGNOSTIC
    assert registry["d03134"].entity_category is EntityCategory.CONFIG  # standby sensors
    assert registry[FanAttributes.FILTER_HEPA].entity_category is EntityCategory.DIAGNOSTIC
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("model", sorted(model_to_class))
async def test_unknown_status(hass: HomeAssistant, mock_connect: AsyncMock, model: str) -> None:
    """Without a status every entity is unknown, never off or idle, and it can still be used."""
    entry, client = await _setup(hass, mock_connect, model)
    coordinator = entry.runtime_data.coordinator
    coordinator.status = {}
    coordinator._update_listeners()
    await hass.async_block_till_done()
    states = hass.states.async_all()
    assert states
    assert {state.entity_id: state.state for state in states} == {
        state.entity_id: STATE_UNKNOWN for state in states
    }

    for state in states:
        if state.domain in ("fan", "climate", "humidifier", "light", "switch"):
            coordinator.status = {}
            await _call(hass, state.entity_id, "turn_on")
            assert client.commands
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("model", ["AC0950", "AC0951", "AC3420", "AC3421"])
async def test_preset_while_the_device_sets_the_speed(
    hass: HomeAssistant, mock_connect: AsyncMock, model: str
) -> None:
    """In auto the device changes the fan speed itself; the preset stays auto (issue #1)."""
    entry, client = await _setup(hass, mock_connect, model)
    fan = next(state.entity_id for state in hass.states.async_all("fan"))
    presets = model_to_class[model].AVAILABLE_PRESET_MODES
    for preset, pattern in presets.items():
        await _call(hass, fan, "set_preset_mode", preset_mode=preset)
        # what is sent is unchanged, including the speed
        assert client.commands[-1] == pattern
        for speed in (1, 2, 3, 18, 19):
            client.push(**{PhilipsApi.NEW2_MODE_C: speed})
            await hass.async_block_till_done()
            state = hass.states.get(fan)
            assert state is not None
            assert state.attributes["preset_mode"] == preset
    # off is still off, and an unknown mode is no preset
    client.push(**{PhilipsApi.NEW2_MODE_B: 99})
    await hass.async_block_till_done()
    assert hass.states.get(fan).attributes["preset_mode"] is None
    assert (await _call(hass, fan, "turn_off")).state == STATE_OFF
    assert await hass.config_entries.async_unload(entry.entry_id)


def test_ignored_keys_keep_the_presets_apart() -> None:
    """Without the ignored keys, no two presets of a model look the same."""
    for model, cls in model_to_class.items():
        ignored = getattr(cls, "PRESET_IGNORED_KEYS", ())
        if not ignored:
            continue
        patterns = [
            tuple(sorted((k, v) for k, v in pattern.items() if k not in ignored))
            for pattern in cls.AVAILABLE_PRESET_MODES.values()
        ]
        assert len(set(patterns)) == len(patterns), model
