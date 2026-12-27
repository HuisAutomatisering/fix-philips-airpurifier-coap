"""The promises in quality_scale.yaml that can be checked by a test."""

import importlib
import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from custom_components.philips_airpurifier_local import PLATFORMS, const

ROOT = Path(__file__).parents[1]
INTEGRATION = ROOT / "custom_components" / "philips_airpurifier_local"
LANGUAGES = sorted(path.stem for path in (INTEGRATION / "translations").glob("*.json"))
DESCRIPTIONS = {
    "sensor": [const.SENSOR_TYPES, const.FILTER_TYPES],
    "binary_sensor": [const.BINARY_SENSOR_TYPES],
    "switch": [const.SWITCH_TYPES],
    "light": [const.LIGHT_TYPES],
    "select": [const.SELECT_TYPES],
    "number": [const.NUMBER_TYPES],
}

# https://developers.home-assistant.io/docs/core/integration-quality-scale/
RULES = set(
    # Bronze
    "action-setup appropriate-polling brands common-modules config-flow "
    "config-flow-test-coverage dependency-transparency docs-actions docs-conditions "
    "docs-high-level-description docs-installation-instructions docs-removal-instructions "
    "docs-triggers entity-event-setup entity-unique-id has-entity-name runtime-data "
    "test-before-configure test-before-setup unique-config-entry "
    # Silver
    "action-exceptions config-entry-unloading docs-configuration-parameters "
    "docs-installation-parameters entity-unavailable integration-owner log-when-unavailable "
    "parallel-updates reauthentication-flow test-coverage "
    # Gold
    "devices diagnostics discovery discovery-update-info docs-data-update docs-examples "
    "docs-known-limitations docs-supported-devices docs-supported-functions "
    "docs-troubleshooting docs-use-cases dynamic-devices entity-category entity-device-class "
    "entity-disabled-by-default entity-translations exception-translations icon-translations "
    "reconfiguration-flow repair-issues stale-devices".split()
)


def _json(name: str) -> dict[str, Any]:
    return json.loads((INTEGRATION / name).read_text(encoding="utf-8"))


def _keys(value: dict[str, Any], prefix: str = "") -> dict[str, str]:
    """Return a nested translation as one level: path -> text."""
    result: dict[str, str] = {}
    for key, item in value.items():
        path = f"{prefix}{key}"
        result |= _keys(item, f"{path}.") if isinstance(item, dict) else {path: item}
    return result


def test_every_rule_is_done_or_exempt() -> None:
    """All rules up to Gold are listed, nothing is left to do, and exemptions are explained."""
    rules = yaml.safe_load((INTEGRATION / "quality_scale.yaml").read_text(encoding="utf-8"))
    assert set(rules["rules"]) == RULES
    for name, rule in rules["rules"].items():
        status = rule if isinstance(rule, str) else rule["status"]
        assert status in ("done", "exempt"), name
        assert status == "done" or rule["comment"], name


def test_every_platform_has_parallel_updates() -> None:
    """The coordinator paces the commands per device, so the platforms do not have to."""
    for platform in PLATFORMS:
        module = importlib.import_module(f"custom_components.philips_airpurifier_local.{platform}")
        assert module.PARALLEL_UPDATES == 0


@pytest.mark.parametrize("platform", DESCRIPTIONS)
def test_every_entity_has_a_name_and_an_icon(platform: str) -> None:
    """Each kind of entity has a translated name and an icon in icons.json."""
    names = _json("strings.json")["entity"][platform]
    icons = _json("icons.json")["entity"][platform]
    for descriptions in DESCRIPTIONS[platform]:
        for description in descriptions.values():
            label = str(description[const.FanAttributes.LABEL])
            assert names[label]["name"]
            assert icons[label]


def test_every_option_is_translated() -> None:
    """Each choice of a select has a readable name."""
    names = _json("strings.json")["entity"]["select"]
    for description in const.SELECT_TYPES.values():
        label = str(description[const.FanAttributes.LABEL])
        options = {str(option) for option in description[const.OPTIONS].values()}
        assert options <= set(names[label]["state"])


def test_every_preset_mode_is_translated() -> None:
    """Each preset mode of the fan has a readable name and an icon."""
    modes = set(const.PresetMode.ICON_MAP)
    for name in ("strings.json", "icons.json"):
        fan = _json(name)["entity"]["fan"]["pap"]
        assert modes <= set(fan["state_attributes"]["preset_mode"]["state"])


@pytest.mark.parametrize("language", LANGUAGES)
def test_translations_fit(language: str) -> None:
    """A translation has no unknown texts and keeps the placeholders; some are complete."""
    english = _keys(_json("strings.json"))
    translated = _keys(_json(f"translations/{language}.json"))
    assert not set(translated) - set(english)
    for key, text in translated.items():
        for name in ("{name}", "{host}", "{model}", "{seconds}", "{error}", "{mode}", "{modes}"):
            assert (name in text) == (name in english[key]), (key, name)
    if language in ("en", "nl", "de"):
        assert set(translated) == set(english)
