# Philips AirPurifier Local (CoAP)

[![Release](https://img.shields.io/github/v/release/HuisAutomatisering/fix-philips-airpurifier-coap?sort=semver&display_name=tag)](https://github.com/HuisAutomatisering/fix-philips-airpurifier-coap/releases/latest)
[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz/docs/faq/custom_repositories)
[![HACS validation](https://github.com/HuisAutomatisering/fix-philips-airpurifier-coap/actions/workflows/hacs.yml/badge.svg?branch=master)](https://github.com/HuisAutomatisering/fix-philips-airpurifier-coap/actions/workflows/hacs.yml)
[![Hassfest](https://github.com/HuisAutomatisering/fix-philips-airpurifier-coap/actions/workflows/hassfest.yml/badge.svg?branch=master)](https://github.com/HuisAutomatisering/fix-philips-airpurifier-coap/actions/workflows/hassfest.yml)
[![Ruff](https://github.com/HuisAutomatisering/fix-philips-airpurifier-coap/actions/workflows/ruff.yml/badge.svg?branch=master)](https://github.com/HuisAutomatisering/fix-philips-airpurifier-coap/actions/workflows/ruff.yml)
[![Tests](https://github.com/HuisAutomatisering/fix-philips-airpurifier-coap/actions/workflows/tests.yml/badge.svg?branch=master)](https://github.com/HuisAutomatisering/fix-philips-airpurifier-coap/actions/workflows/tests.yml)
[![CodeQL](https://github.com/HuisAutomatisering/fix-philips-airpurifier-coap/actions/workflows/codeql.yml/badge.svg?branch=master)](https://github.com/HuisAutomatisering/fix-philips-airpurifier-coap/actions/workflows/codeql.yml)
[![Fuzz](https://github.com/HuisAutomatisering/fix-philips-airpurifier-coap/actions/workflows/fuzz.yml/badge.svg?branch=master)](https://github.com/HuisAutomatisering/fix-philips-airpurifier-coap/actions/workflows/fuzz.yml)
[![Local only](https://github.com/HuisAutomatisering/fix-philips-airpurifier-coap/actions/workflows/local-only.yml/badge.svg?branch=master)](https://github.com/HuisAutomatisering/fix-philips-airpurifier-coap/actions/workflows/local-only.yml)
[![IoT class](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2FHuisAutomatisering%2Ffix-philips-airpurifier-coap%2Fmaster%2Fcustom_components%2Fphilips_airpurifier_local%2Fmanifest.json&query=%24.iot_class&label=IoT%20class&color=41BDF5)](#local-only)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Quality scale: Gold (aligned)](https://img.shields.io/badge/quality%20scale-Gold%20(aligned)-ffd700.svg)](#quality-scale)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/HuisAutomatisering/fix-philips-airpurifier-coap/badge)](https://scorecard.dev/viewer/?uri=github.com/HuisAutomatisering/fix-philips-airpurifier-coap)

[![Open your Home Assistant instance and open this repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=HuisAutomatisering&repository=fix-philips-airpurifier-coap&category=integration)

This is a `Local Push` integration for Philips air purifiers, humidifiers and fan heaters.
Home Assistant talks to the device directly over your own network, without the Philips cloud or
app. You can see the air quality, choose modes and speeds, and control the lights, the child lock
and the humidifier. Currently only encrypted CoAP is implemented.

## What can you do with it?

- See the PM2.5 value and the allergen index of the room in Home Assistant, with history graphs.
- Let the purifier work harder when the air gets worse, for example while you are cooking, and
  quietly at night.
- Switch it off when a window is open or when nobody is at home.
- Keep the humidity in a room at the right level with a 2-in-1 device or a humidifier.
- Get a message when a filter needs cleaning or the water tank is empty.
- Keep the Philips device off the internet and still control everything.

Ready-made automations are under [Examples](#examples).

## About this fork

This repository is a maintained fork of
[kongo09/philips-airpurifier-coap](https://github.com/kongo09/philips-airpurifier-coap).
All device support comes from the original project and its contributors (see [Credits](#credits)).
It uses its own domain, `philips_airpurifier_local`, so it can be installed next to the original.
This fork adds:

- the `UnitOfDensity` fix for the deprecated `CONCENTRATION_MICROGRAMS_PER_CUBIC_METER` constant
- alignment with the Home Assistant quality scale up to and including the **Gold** tier
- hardening against a misbehaving device: bounded connection watchdog, growing pause between
  attempts to connect, one command at a time with a timeout, unusable values shown as unknown
  instead of errors (covered by property-based Hypothesis tests and coverage-guided Atheris
  fuzzing)
- privacy: device id, product id and name are redacted in the debug log and the id attributes are
  kept out of the recorder history
- the device connection and the encryption are part of the integration itself; the only extra
  package is `aiocoap`
- more patience with silent devices: a purifier that has no news stays available, and the
  subscription to its status is renewed without making a new connection every time
- a clean goodbye: the connection is closed properly when Home Assistant stops or restarts
- honest states: a purifier that no longer answers is unavailable instead of showing old values,
  and a command that fails gives an error instead of a wrong state
- signed releases: every release from v0.39.10 on has a zip with a SLSA build provenance
  attestation, built by GitHub
- CI for Ruff (incl. Bandit security rules), hassfest, HACS validation, tests, CodeQL,
  a local-only check and OpenSSF Scorecard, with all GitHub Actions pinned by commit

## Word of caution

The Philips CoAP interface was reverse engineered and the devices are known to stop
responding now and then. When that happens, the integration tries to reconnect
automatically; in stubborn cases the Philips device has to be unplugged for a minute (see
[Troubleshooting](#troubleshooting)). Using the Philips app at the same time as Home Assistant
tends to make this worse, because both compete for the same encrypted session.

It all goes back to reverse engineering by @rgerganov, you can read about it here:
https://xakcop.com/post/ctrl-air-purifier/

Philips also offers a cloud API, but it is not public and only integrates with Google Home
and Alexa.

## Supported devices

Philips air purifiers, 2-in-1 purifiers and humidifiers, humidifiers and fan heaters with Wi-Fi
that allow local control. These models are known to the integration:

- AC0850/11 AWS_Philips_AIR
- AC0850/11 AWS_Philips_AIR_Combo
- AC0850/20 AWS_Philips_AIR
- AC0850/20 AWS_Philips_AIR_Combo
- AC0850/31 AWS_Philips_AIR
- AC0850/31 AWS_Philips_AIR_Combo
- AC0850/41 AWS_Philips_AIR
- AC0850/41 AWS_Philips_AIR_Combo
- AC0850/70 AWS_Philips_AIR
- AC0850/70 AWS_Philips_AIR_Combo
- AC0850/81
- AC0850/85
- AC0950
- AC0951
- AC1214
- AC1715
- AC2210
- AC2220
- AC2221
- AC2729
- AC2889
- AC2936
- AC2939
- AC2958
- AC2959
- AC3021
- AC3033
- AC3036
- AC3039
- AC3055
- AC3059
- AC3210
- AC3220
- AC3221
- AC3420
- AC3421
- AC3259
- AC3737
- AC3829
- AC3836
- AC3854/50
- AC3854/51
- AC3858/50
- AC3858/51
- AC3858/83
- AC3858/86
- AC4220
- AC4221
- AC4231
- AC4236
- AC4550
- AC4558
- AC5660
- AC5659
- AMF765
- AMF870
- CX3120
- CX5120
- CX3550
- HU1509
- HU1510
- HU4209
- HU4210
- HU5710

**Note:** some of these models seem to have newer firmware that no longer allows local connections. If you buy a device to manage it with Home Assistant, make sure you can return it if the integration doesn't work for you.

### Is your model not supported yet?

You can help to get it supported. The integration can already read the status of an unknown
model and write it to the Home Assistant log. Nothing has to be installed for this.

1. Open **Developer tools** → **Actions** and run this action. It switches on the debug log until
   the next restart:

   ```yaml
   action: logger.set_level
   data:
     custom_components.philips_airpurifier_local: debug
   ```

2. Set the purifier to a mode or speed, with its own buttons or with the Philips app. Close the
   app afterwards.
3. Add the purifier under **Settings** → **Devices & services** → **Add integration** →
   **Philips AirPurifier Local**. You will be told that the model is not supported, but its status
   is now in the log.
4. Go to **Settings** → **System** → **Logs**, open the raw log and copy the line that contains
   `got status for host`.
5. Repeat steps 2 to 4 for every mode and speed.

Then [open an issue](https://github.com/HuisAutomatisering/fix-philips-airpurifier-coap/issues)
with the model and, for each line, the mode and speed it belongs to. The device id, product id
and name are already removed from these lines. They do contain the local IP address of the
purifier, which you can leave out.

## Installation

This integration is installed through [HACS](https://hacs.xyz) as a custom repository.

1. Click the **Open in HACS** badge above, or in HACS open the menu (three dots) →
   **Custom repositories**, add `https://github.com/HuisAutomatisering/fix-philips-airpurifier-coap` with category **Integration**.
2. Download **Philips AirPurifier Local (CoAP)** in HACS.
3. Restart Home Assistant.

This needs Home Assistant 2025.10 or newer.

### Installing without HACS

1. Download `philips_airpurifier_local.zip` from the
   [latest release](https://github.com/HuisAutomatisering/fix-philips-airpurifier-coap/releases/latest).
   You do not need the *Source code* files: GitHub adds those to every release, and they contain
   the whole project.
2. Create the folder `custom_components/philips_airpurifier_local` in your Home Assistant
   configuration folder and unpack the zip in it.
3. Restart Home Assistant.

### Checking the zip (optional)

HACS installs the integration straight from this repository. The zip is an extra with every
release, signed by GitHub. With the GitHub CLI you can verify that it was built by the release
workflow of this repository:

```bash
gh attestation verify philips_airpurifier_local.zip --repo HuisAutomatisering/fix-philips-airpurifier-coap
```

### Switching from the original integration

This integration has its own domain, so you can install it next to the original
*Philips AirPurifier (with CoAP)*. Your devices have to be added again:

1. Delete the purifier from the original integration first (**Settings** → **Devices &
   services**). This frees its entity IDs, so the new entities usually get the same IDs and your
   automations keep working.
2. Install this integration as described above and add the purifier (autodiscovery or IP address).
3. When everything works, remove the original integration in HACS. While both are installed,
   both may offer a discovered purifier: pick this one.

## Configuration

Home Assistant usually finds the device by itself (DHCP discovery) and shows it under
**Settings** → **Devices & services** as discovered. Select **Add** and confirm.

To add a device by hand:

1. Go to **Settings** → **Devices & services** and click **Add integration**.
2. Search for **Philips AirPurifier Local** and select it.
3. Fill in the form:

| Field | Required | Description |
|---|---|---|
| Device hostname or IP address | yes | The address of the Philips device on your local network, for example `192.0.2.50`. You can find it in your router. A fixed IP address (DHCP reservation in your router) is recommended. |

The model and the name are read from the device. Setup takes a few seconds, because the
integration gives the device a short pause after the first contact. If the model is not supported,
the form tells you so; see [Is your model not supported yet?](#is-your-model-not-supported-yet)

There are no options, and `configuration.yaml` is not supported.

### Changing the address

- If autodiscovery works for your device and network, Home Assistant recognises a device with a
  new IP address and updates it automatically.
- Otherwise, open the integration under **Settings** → **Devices & services**, open the menu
  (three dots) of the device, select **Reconfigure** and enter the new address. The integration
  checks that the device at that address is the same one.
- Adding the device again with its new address also works: Home Assistant recognises it and
  updates the existing entry.

## Supported functions

Every device gets the entities that its model supports, so you will not see all of these.

| Platform | What it does |
|---|---|
| `fan` | On, off, speed and preset modes such as auto, sleep, allergen and turbo. Some models can oscillate. |
| `humidifier` | Target humidity and mode, for humidifiers and 2-in-1 devices |
| `climate` | Target temperature, heating mode and swing, for fan heaters |
| `sensor` | PM2.5, indoor allergen index, gas or TVOC level, humidity, temperature, remaining time of the timer |
| `sensor` (diagnostic) | Life of each filter (in percent, or in hours if the device does not report a total), water level, Wi-Fi signal strength |
| `binary_sensor` | Water tank empty or not, humidification on or off |
| `switch` | Child lock, beep, standby sensors, auto plus, (auto) quickdry mode |
| `light` | Display backlight and brightness of the air quality light, on some models with an automatic mode |
| `select` | Function, preferred index on the display, lamp mode, ambient light, timer |
| `number` | Oscillation angle, target temperature |

The `fan` and the `humidifier` of a 2-in-1 device work together: the `fan` controls power, modes
and speed, the `humidifier` adds the humidity. The Wi-Fi signal strength is disabled by default;
you can enable it on the device page.

### Actions

The integration does not add its own actions. Use the standard actions of Home Assistant, such as
`fan.set_preset_mode` and `humidifier.set_humidity`. When the device does not accept or answer a
command, the action gives an error and the entity keeps its old state.

### Attributes

The `fan` entity has some additional attributes that are not available as sensors. Which ones you get depends on the model. The following list gives an overview:

| attribute | content | example |
|---|---|---|
| name: | Name of the device | bedroom |
| type: | Configured model | AC2729 |
| model_id: | Philips model ID | AC2729/10 |
| product_id: | Philips product ID | 0123456789abcdef0123456789abcdef |
| device_id: | Philips device ID | 0123456789abcdef0123456789abcdef |
| device_version: | Version of the device | 0.2.1 |
| software_version: | Installed software version on device | 0.2.1 |
| wifi_version: | Installed Wi-Fi version on device | AWS_Philips_AIR\@62.1 |
| error_code: | Philips error code | 49408 |
| language: | Language set on the device | EN |
| preferred_index: | Preferred air quality index | `pm25`, `indoor_allergen_index`, `gas_level` |
| runtime: | Time the device is running, in readable text | 9 days, 10:44:41 |

### Icons

The integration also provides the original Philips icons for your use in the frontend. The icons have the prefix `pap:` (for example `pap:power_button`) and are available in the icon picker. Credit for this part of the code goes to @thomasloven.

| icon                                                                                           | name                    |
|------------------------------------------------------------------------------------------------|-------------------------|
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/power_button.svg)            | power_button            |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/child_lock_button.svg)       | child_lock_button       |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/child_lock_button_open.svg)  | child_lock_button_open  |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/auto_mode_button.svg)        | auto_mode_button        |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/fan_speed_button.svg)        | fan_speed_button        |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/humidity_button.svg)         | humidity_button         |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/light_dimming_button.svg)    | light_dimming_button    |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/light_function.svg)          | light_function          |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/ambient_light.svg)           | ambient_light           |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/two_in_one_mode_button.svg)  | two_in_one_mode_button  |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/timer_reset_button.svg)      | timer_reset_button      |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/sleep_mode.svg)              | sleep_mode              |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/auto_mode.svg)               | auto_mode               |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/speed_1.svg)                 | speed_1                 |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/speed_2.svg)                 | speed_2                 |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/speed_3.svg)                 | speed_3                 |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/allergen_mode.svg)           | allergen_mode           |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/purification_only_mode.svg)  | purification_only_mode  |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/two_in_one_mode.svg)         | two_in_one_mode         |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/bacteria_virus_mode.svg)     | bacteria_virus_mode     |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/pollution_mode.svg)          | pollution_mode          |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/nanoprotect_filter.svg)      | nanoprotect_filter      |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/filter_replacement.svg)      | filter_replacement      |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/water_refill.svg)            | water_refill            |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/prefilter_cleaning.svg)      | prefilter_cleaning      |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/prefilter_wick_cleaning.svg) | prefilter_wick_cleaning |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/pm25.svg)                    | pm25                    |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/iai.svg)                     | iai                     |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/wifi.svg)                    | wifi                    |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/reset.svg)                   | reset                   |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/circulate.svg)               | circulate               |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/clean.svg)                   | clean                   |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/mode.svg)                    | mode                    |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/pm25b.svg)                   | pm25b                   |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/rotate.svg)                  | rotate                  |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/oscillate.svg)               | oscillate               |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/heating.svg)                 | heating                 |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/gas.svg)                     | gas                     |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/circle.svg)                  | circle                  |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/temp_high.svg)               | temp_high               |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/temp_medium.svg)             | temp_medium             |
| ![Preview](./custom_components/philips_airpurifier_local/pap_icons/pap/temp_low.svg)                | temp_low                |

Note: you may have to clear your browser cache after installation to see the icons.

## Data updates

The integration does not poll. It subscribes to the device, and the device sends its complete
status whenever something changes. Changes made on the device itself or in the Philips app
therefore show up in Home Assistant right away.

- Many devices send nothing as long as nothing changes, for example at night. That is normal: the
  entities keep their last value. After a minute without news the integration asks for the status
  again, and every three minutes it checks whether the device still answers.
- When the device does not answer anymore, all entities become **unavailable**. The integration
  keeps trying, and waits longer every time: up to five minutes.
- The same happens when the device has no power while Home Assistant starts: the entities are
  unavailable, and they come back by themselves.
- When the device answers after a start of Home Assistant or an interruption, but sends no status
  within a minute, its entities are **unknown**. You can already use them: as soon as you change
  something, the device sends its status.
- After a day without a status, the values are unknown too, and you get a message under
  **Settings** → **Repairs**. When the device has sent no status at all since Home Assistant
  started, that message comes after an hour.
- Commands are sent one at a time, with a short pause in between.

The log stays quiet: the integration writes one line when the device goes away and one when it is
back. Both are at `info` level, so you normally do not see them under **Settings** → **System** →
**Logs**.

## Examples

Replace the entity IDs with those of your own device. The names of the preset modes differ per
model; you can find them in the attributes of your `fan` entity.

Turbo while the air is bad, for example when cooking, and back to automatic when it is clean:

```yaml
alias: Purifier on turbo when the air is bad
triggers:
  - trigger: numeric_state
    entity_id: sensor.bedroom_pm2_5
    above: 35
    for: "00:02:00"
    id: bad
  - trigger: numeric_state
    entity_id: sensor.bedroom_pm2_5
    below: 10
    for: "00:10:00"
    id: clean
actions:
  - action: fan.set_preset_mode
    target:
      entity_id: fan.bedroom
    data:
      preset_mode: "{{ 'turbo' if trigger.id == 'bad' else 'auto' }}"
```

Quiet and dark at night:

```yaml
alias: Purifier in night mode
triggers:
  - trigger: time
    at: "22:30:00"
conditions:
  - condition: state
    entity_id: fan.bedroom
    state: "on"
actions:
  - action: fan.set_preset_mode
    target:
      entity_id: fan.bedroom
    data:
      preset_mode: sleep
  - action: light.turn_off
    target:
      entity_id: light.bedroom_display_backlight
```

A message when the purifier has been away for a while:

```yaml
alias: Purifier does not answer
triggers:
  - trigger: state
    entity_id: fan.bedroom
    to: unavailable
    for: "00:30:00"
actions:
  - action: persistent_notification.create
    data:
      title: Air purifier
      message: The air purifier has not answered for half an hour. Is it still plugged in?
```

**Tip:** when a device comes back, its entities go from `unavailable`, sometimes by way of
`unknown`, to their normal state. If an automation should not react to that, add
`not_from: [unavailable, unknown]` to its state trigger.

## Known limitations

- Philips decides whether a device can be controlled locally. Newer firmware can switch that off.
- The devices are not made for several connections at the same time. Using the Philips app next to
  Home Assistant can make the connection less stable.
- Autodiscovery only works when the device is in the same network (VLAN) as Home Assistant and has
  a known MAC address prefix or host name. Otherwise, add it by IP address.
- Which sensors you get is decided when the device is added. If a firmware update adds a new
  value, remove the device and add it again.
- The timer and the preferred index can only be set to the values that the device knows.
- Firmware updates are not possible through this integration.

## Troubleshooting

**The device does not answer while adding it.** Some devices only answer when something changes: try
again, and switch the device off and on while you wait. If that does not help, unplug it for a
minute, plug it in again, wait until it is back on your Wi-Fi and try once more. Close the Philips
app while you do this.

**All entities are unavailable.** Check that the device has power and Wi-Fi, and that its IP address
has not changed. The entities come back by themselves, a few minutes after the device does. If you
do not want to wait, open the menu (three dots) of the device in the integration and select
**Reload**.

**All entities are unknown.** The device answers, but has not sent its status yet. Switch it off and
on, in Home Assistant or on the device itself. If nothing changes, unplug it for a minute.

**There is a message under Settings → Repairs.** The integration warns you about two problems that
it cannot solve itself:

- *... sends no status*: the device answers, but has not sent its status for a long time. Operate it
  first; if nothing changes in Home Assistant, unplug it for a minute.
- *Another device uses the address of ...*: your router gave the address to another Philips device.
  Use **Reconfigure** to enter the new address, and give your devices a fixed one.

Both messages disappear by themselves when the device sends its status again.

**An action gives an error.** The device refused the command or did not answer in time. Try it
again. If it keeps happening, unplug the device for a minute.

**The Philips icons are missing.** Clear the cache of your browser or restart the Home Assistant app.

### Diagnostics

For a bug report, go to **Settings** → **Devices & services** → **Philips AirPurifier Local**, open
the menu (three dots) of the device and select **Download diagnostics**. The file contains the model
and the complete status. The address, the name and the identifiers of your device are removed.

### Debug log

For a purifier that is already set up:

1. Go to **Settings** → **Devices & services** → **Philips AirPurifier Local**, open the menu
   (three dots) and select **Enable debug logging**.
2. Wait until the problem happens again.
3. Select **Disable debug logging** and download the log.

For problems while adding a purifier, or right after a start of Home Assistant, add this to your
`configuration.yaml` and restart:

```yaml
logger:
  logs:
    custom_components.philips_airpurifier_local: debug
    coap: debug
```

The messages are then in **Settings** → **System** → **Logs**, in the raw log. Remove the lines
again when you are done.

A Home Assistant log also contains messages from your other integrations. Only share the lines
that are about this one.

## Removing the integration

1. Go to **Settings** → **Devices & services** → **Philips AirPurifier Local**.
2. Open the menu (three dots) of each device entry and select **Delete**.
3. In HACS, open **Philips AirPurifier Local (CoAP)**, open the menu and select **Remove**.
4. Restart Home Assistant.

## Local only

The integration only talks to your purifier, never to the internet or any other service.
All device traffic is CoAP over UDP to the configured address, port 5683. The status and the
commands are encrypted. The check whether the device still answers is not: it reads the general
information (name, model and device id) that every Philips device gives to anyone on the network.
One small, documented exception, also local: the Philips icons are served by Home Assistant's own
web server to its own frontend (no new port, nothing outgoing); the icon list requires a login.

The purifier's MAC address (for the device registry) is read from the network table of the
computer Home Assistant runs on. Nothing is sent for that.

The only extra package is [`aiocoap`](https://github.com/chrysn/aiocoap), a general, open source
library for the CoAP protocol.

Two automated checks back the **Local only** badge:

- `scripts/check_local_only.py` (the badge's workflow) reads the manifest, the Python code and
  the frontend JavaScript: local IoT class, only the allowed dependencies and packages, the
  device client only for the configured host and port, no listeners, sockets or webhooks, and no
  hard-coded internet addresses.
- The tests run the real client against a fake purifier and record every connection and packet
  during the config flow, setup, push updates and commands. All of them must go to the
  configured address, port 5683.

The **IoT class** badge shows the class declared in the manifest (`local_push`: the purifier
pushes changes over the local network).

This covers the integration itself; what Home Assistant does (for example its optional
analytics) is up to your Home Assistant settings.

## Security and network

The Philips CoAP protocol uses a fixed, publicly known key and no authentication: every device
that can reach the purifier on your network can read and control it. The integration cannot
change that, so the protection has to come from the network:

- Put the purifier in an IoT VLAN and give it a fixed IP address (DHCP reservation).
- Allow only Home Assistant → purifier on **UDP 5683** (stateful, so the answers are allowed back).
- Block the purifier from reaching your other LAN devices.
- Optional: block the purifier's internet access. Then the Philips app and cloud stop working,
  but a firmware update can no longer switch off local control.
- Autodiscovery does not work across VLANs: add the purifier by IP address.

The integration itself opens no listening ports. It only uses an outgoing UDP (CoAP) connection
to the purifier, and serves its icons to the Home Assistant frontend.

Debug logs of this integration redact the device id, product id and name. The `coap` logger
prints every network message: only enable it temporarily.

Report vulnerabilities as described in [SECURITY.md](SECURITY.md).

## Quality scale

This integration is aligned with **Gold**: it follows the Bronze, Silver and Gold rules of the
[Home Assistant integration quality scale](https://developers.home-assistant.io/docs/core/integration-quality-scale/).
Home Assistant only grades core integrations, so this is a self-assessment and not an official
tier. The status per rule is in
[`quality_scale.yaml`](custom_components/philips_airpurifier_local/quality_scale.yaml); a few rules
are marked there as exempt, each with the reason.

## License

MIT, as declared by the upstream project in its `pyproject.toml`. The upstream repositories do
not contain a license file yet and the upstream code remains copyright of its authors. See
[LICENSE](LICENSE) and [NOTICE.md](NOTICE.md).

## Credits

- Original reverse engineering by @rgerganov: https://github.com/rgerganov/py-air-control
- The base of the integration by @betaboon: https://github.com/betaboon/philips-airpurifier-coap
- The rework by @Denaun: https://github.com/Denaun/philips-airpurifier-coap
- The current upstream integration and the `aioairctrl` library by @kongo09:
  https://github.com/kongo09/philips-airpurifier-coap - if this integration is useful to you,
  consider [buying kongo09 a coffee](https://www.buymeacoffee.com/kongo09)
- Many other contributors, notably @mhetzi, @Kraineff and @shexbeer
- Icon loading code by @thomasloven

The integration icon in `brand/` is a generic drawing, not the Philips logo.

## Disclaimer

This project is an independent, community-made integration. It is not affiliated with, endorsed
by, sponsored by or otherwise connected to Koninklijke Philips N.V., Versuni (formerly Philips
Domestic Appliances) or any of their subsidiaries. "Philips" and the product names mentioned are
trademarks of their respective owners and are used only to identify compatible devices. Use at
your own risk.
