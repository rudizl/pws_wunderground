"""Translations and icons match the entities and the flows."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from custom_components.pws_wunderground.const import (
    CONF_CALENDAR_DAY_TEMPERATURE,
    CONF_FALLBACK_STATION,
)
from custom_components.pws_wunderground.sensor import (
    FORECAST_PERIOD_SENSORS,
    FORECAST_SENSORS,
    OBSERVATION_SENSORS,
    SUMMARY_SENSORS,
)

COMPONENT = Path(__file__).parents[1] / "custom_components" / "pws_wunderground"
LANGUAGES = sorted(path.stem for path in (COMPONENT / "translations").glob("*.json"))
DESCRIPTIONS = (
    *OBSERVATION_SENSORS,
    *SUMMARY_SENSORS,
    *FORECAST_SENSORS,
    *FORECAST_PERIOD_SENSORS,
)


def _load(name: str) -> dict:
    return json.loads((COMPONENT / name).read_text(encoding="utf-8"))


def _keys(node: object, prefix: str = "") -> set[str]:
    if not isinstance(node, dict):
        return {prefix}
    return {
        key for name, child in node.items() for key in _keys(child, f"{prefix}/{name}")
    }


def test_languages() -> None:
    """English is the reference; Bulgarian ships with it."""
    assert {"en", "bg"} <= set(LANGUAGES)


@pytest.mark.parametrize("language", LANGUAGES)
def test_every_language_has_every_string(language: str) -> None:
    """No language is missing a string English has, or has one it lacks."""
    assert _keys(_load(f"translations/{language}.json")) == _keys(
        _load("translations/en.json")
    )


def test_every_sensor_is_named() -> None:
    """Each description has a name; no name is left without a sensor."""
    names = _load("translations/en.json")["entity"]["sensor"]
    keys = [description.translation_key for description in DESCRIPTIONS]
    assert len(set(keys)) == len(keys)
    assert set(keys) == set(names)
    assert all(
        description.key == description.translation_key for description in DESCRIPTIONS
    )


def test_enum_sensors_have_their_states() -> None:
    """Every option of an enum sensor is translated."""
    names = _load("translations/en.json")["entity"]["sensor"]
    for description in DESCRIPTIONS:
        if description.options:
            assert set(names[description.key]["state"]) == set(description.options)


def test_options_are_described() -> None:
    """Every option has a label and a description."""
    step = _load("translations/en.json")["options"]["step"]["init"]
    options = {"language", CONF_CALENDAR_DAY_TEMPERATURE, CONF_FALLBACK_STATION}
    assert set(step["data"]) == options
    assert set(step["data_description"]) == options


def test_icons_belong_to_entities() -> None:
    """Icons name existing translation keys and states."""
    icons = _load("icons.json")["entity"]
    names = _load("translations/en.json")["entity"]
    for platform, entries in icons.items():
        assert set(entries) <= set(names[platform]), platform
    by_key = {description.key: description for description in DESCRIPTIONS}
    for key, entry in icons["sensor"].items():
        assert set(entry.get("state", {})) <= set(by_key[key].options or [])


def test_exceptions_are_translated() -> None:
    """Every translation key the code raises with exists in each language."""
    import re

    used: set[str] = set()
    for path in COMPONENT.glob("*.py"):
        used |= set(
            re.findall(
                r'translation_domain=DOMAIN,\s*translation_key="([a-z_]+)"',
                path.read_text(),
            )
        )
    assert used, "no translated exception found"
    for language in LANGUAGES:
        exceptions = _load(f"translations/{language}.json")["exceptions"]
        assert used <= set(exceptions), language


def test_period_names_have_the_placeholder() -> None:
    """Names of the per-period forecast sensors carry {period} in every language."""
    for language in LANGUAGES:
        names = _load(f"translations/{language}.json")["entity"]["sensor"]
        for description in FORECAST_PERIOD_SENSORS:
            assert "{period}" in names[description.key]["name"], language


def test_manifest_categories() -> None:
    """The manifest names its category, as HACS and Home Assistant ask."""
    manifest = _load("manifest.json")
    assert manifest["categories"] == ["weather_alerts.forecasts"]
