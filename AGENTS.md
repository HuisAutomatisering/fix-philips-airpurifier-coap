# Agents Guidelines for philips_airpurifier_local

## Project Overview

Home Assistant custom integration for Philips air purifiers, humidifiers, and
heaters that communicate over CoAP. Supports 50+ device models across three
API generations.

- **Domain:** `philips_airpurifier_local`
- **Platforms:** `binary_sensor`, `climate`, `fan`, `humidifier`, `light`,
  `number`, `select`, `sensor`, `switch`
- **External dependencies:** `aiocoap` (the CoAP protocol)
- **HA dependencies:** `frontend`, `http`
- **IoT class:** `local_push`

## File Structure

```
custom_components/philips_airpurifier_local/
├── __init__.py           # Entry setup/unload, icon serving, MAC detection
├── config_flow.py        # Config flow: user, DHCP discovery and reconfigure
├── config_entry_data.py  # ConfigEntryData dataclass + PhilipsConfigEntry type
├── coordinator.py        # Push-based coordinator: observe, reconnect, availability, repair issues
├── diagnostics.py        # Diagnostics download, without private details
├── coap_client.py        # CoAP client for Philips devices, on top of aiocoap
├── encryption.py         # Encryption of the Philips protocol
├── entity.py             # PhilipsEntity base class
├── quality_scale.yaml    # Self-assessment up to Gold
├── custom_icons.py       # Philips pap: icons per entity (icons.json only allows mdi:)
├── philips.py            # Control base classes + 50+ device-specific fan classes
├── model.py              # DeviceInformation, DeviceStatus, TypedDict descriptors
├── helpers.py            # Name, model and MAC address, safe number parsing, log redaction
├── const.py              # DOMAIN, enums, API mappings, entity type dicts
├── timer.py              # Async timer utility
├── binary_sensor.py      # Water tank / humidification sensors
├── climate.py            # Heater entities (HVAC mode, temperature, swing)
├── fan.py                # Fan platform setup
├── humidifier.py         # Humidifier entities
├── light.py              # Display backlight / brightness
├── number.py             # Oscillation angle, target temperature
├── select.py             # Function, lamp mode, timer, etc.
├── sensor.py             # Air quality, filter life, RSSI
├── switch.py             # Child lock, beep, standby sensors
├── manifest.json         # Integration metadata
├── strings.json          # English translation strings
├── icons.json            # MDI icon for every entity (fallback for the pap: icons)
├── main.js               # Loads the pap: icons in the frontend (minified from js/main.js)
├── LICENSE.txt           # Licenses of the third-party code
├── brand/                # Integration icon
├── pap_icons/            # Custom PAP icons (not "icons": Samba hides icon? names)
└── translations/         # Translation files
```

## Architecture

### Three Device Generations

The integration supports three CoAP API variants:

1. **Original** (`PhilipsGenericFan`) — uses keys like `pwr`, `mode`, `om`
2. **New** (`PhilipsNewGenericFan`) — uses keys like `D03-02`, `D03-12`
3. **New2** (`PhilipsNew2GenericFan`) — uses keys like `D03102`, `D03112`

Each generation has its own `PhilipsApi` field mappings in `const.py`.

### Class Hierarchy

```
PhilipsEntity (entity.py — coordinator access, availability, device_info)
├── PhilipsGenericControlBase (philips.py — attributes and preset modes)
│   ├── PhilipsGenericFanBase (speed/preset management)
│   │   ├── PhilipsGenericFan (original API)
│   │   ├── PhilipsNewGenericFan (new API)
│   │   └── PhilipsNew2GenericFan (new2 API)
│   ├── PhilipsHeater (climate)
│   └── PhilipsHumidifier
├── PhilipsBinarySensor
├── PhilipsLight
├── PhilipsNumber
├── PhilipsSelect
├── PhilipsSensor / PhilipsFilterSensor
└── PhilipsSwitch
```

`model_to_class` in `philips.py` maps each `FanModel` to its device class.

### Entity Creation Pattern

Platform `async_setup_entry` functions:
1. Look up the device model in `entry.runtime_data.device_information`
2. Collect the `AVAILABLE_*` attributes of the device class and its parents with
   `available_features()` or `available_patterns()` (`philips.py`)
3. Create an entity for each description the model has

The descriptions are in `const.py`. Set `PARALLEL_UPDATES = 0` in every platform.

### Data Flow

1. `Coordinator` connects to device via `CoAPClient` in `coap_client.py`
2. Device pushes status updates → coordinator stores the latest one in `self.status`
3. The coordinator calls the callbacks that entities registered with `async_add_listener()`
4. Entities read values from `self._device_status` (the coordinator's `status`)
5. Control commands go through `PhilipsEntity._async_send()` to
   `coordinator.async_set_control_values()` (one at a time, paced, with a timeout). It raises a
   translated error when the device does not confirm; the entity then keeps its state

### Availability

Entities are available while `coordinator.available` is true: from the first status until the
connection is lost (`connection_lost()`, logged once, at info level). A device without power at startup does not
fail the setup. Repair issues: `no_status` (connected, but stuck) and `wrong_device` (another device
id at the address).

### Custom Icons

Custom PAP icons are served via HTTP at `/philips_airpurifier_local/icons/`.
`custom_icons.py` chooses the icon per entity and state, the `ICON` enum in `const.py` lists the names.

## Key Patterns

- **ConfigEntryData:** dataclass on `entry.runtime_data` holding coordinator,
  device_information, latest_status
- **Address:** `entry.data["host"]`, changed with Reconfigure (entries before minor version 2
  could have it in the options)
- **DHCP discovery:** 5 MAC prefixes + hostname pattern `mxchip*` +
  `registered_devices` trigger
- **Reconnection:** Coordinator uses Timer; if 3 status updates missed,
  triggers full reconnect cycle (Max-Age clamped to 15-600 s, pause doubles up to 600 s);
  a new connection gets 180 s for its first status
- **Model detection:** Config flow tries exact model match, then model + firmware
  suffix, then model family (first 6 chars)

## Development

### Prerequisites

- Python 3.14+ (needed by the Home Assistant version in `requirements_test.txt`)
- Linux environment (Home Assistant core requires `fcntl`)
- Use the devcontainer for development

### Running in devcontainer

```bash
# Open in VS Code with Dev Containers extension
# Or: devcontainer up --workspace-folder .
```

### Linting

```bash
ruff check custom_components/ tests/
ruff format --check custom_components/ tests/
```

### Testing

```bash
python -m pytest tests/ -x -q
python -m pytest tests/ --cov    # with coverage
```

### Local only

```bash
python3 scripts/check_local_only.py
```

The runtime side is `tests/test_local_only.py` (real client against `tests/fake_device.py`).

### Fuzzing

```bash
pip install atheris
PYTHONPATH=. python fuzz/fuzz_device_data.py -max_total_time=60
```

### Coverage

99% (December 2026). The Tests workflow fails below 95%.

## Code Style

Follow [Home Assistant code style](https://developers.home-assistant.io/docs/development_guidelines):

- Use `ruff` for linting and formatting (config in `ruff.toml`)
- Line length: 100
- Target: Python 3.13
- Type hints on all public functions
- Use `async`/`await` consistently
- Entity attributes use `_attr_*` pattern
- Prefer `hass.config_entries.async_forward_entry_setups()` over individual
  platform forwards
- Translation keys in `strings.json`, never hardcoded user-facing strings

## Testing Guidelines

Follow [Home Assistant testing guidelines](https://developers.home-assistant.io/docs/development_testing):

- Use `pytest-homeassistant` for test infrastructure, on the same version as `homeassistant`
- `asyncio_mode = "auto"` — no need for `@pytest.mark.asyncio`
- Mock the `CoAPClient` (`coap_client.py`) or use the fake purifier in `tests/fake_device.py`,
  never a real device
- `tests/test_entities.py` uses every function of every supported model; a new model is
  included by itself
- `tests/test_quality_scale.py` checks names, icons and translations; a new entity needs all three
- Config flow tests need `enable_custom_integrations` fixture
- Use `MockConfigEntry` for entry setup
- Patch at module import path, not instance level

## PR & Commit Conventions

- Conventional commit style: `feat:`, `fix:`, `refactor:`, `test:`, `ci:`, `docs:`
- One logical change per commit
- PR description should explain the "why"
- All CI checks must pass before merge
