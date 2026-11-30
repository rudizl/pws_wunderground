"""Config flow: adding a station, replacing the key, options."""

from __future__ import annotations

import aiohttp
from homeassistant import config_entries
from homeassistant.const import (
    CONF_API_KEY,
    CONF_LANGUAGE,
    CONF_LATITUDE,
    CONF_LONGITUDE,
)
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.pws_wunderground.config_flow import default_language
from custom_components.pws_wunderground.const import (
    CONF_CALENDAR_DAY_TEMPERATURE,
    CONF_FALLBACK_STATION,
    CONF_STATION_ID,
    DOMAIN,
)
from tests.conftest import API_KEY, CURRENT_URL, STATION_ID, mock_api, setup_entry

NEW_KEY = "ffffffffffffffffffffffffffffffff"
NOT_AUTHORIZED = "apikey is not authorized for this product"


async def _submit_user(hass: HomeAssistant, station_id: str = STATION_ID):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: NEW_KEY, CONF_STATION_ID: station_id}
    )


async def test_user_flow_creates_entry(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """The entry keeps the key, the station as the API spells it, its position."""
    hass.config.language = "bg"
    hass.config.country = "BG"
    mock_api(aioclient_mock)
    result = await _submit_user(hass, " ivarna103 ")

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == STATION_ID
    assert result["data"] == {
        CONF_API_KEY: NEW_KEY,
        CONF_STATION_ID: STATION_ID,
        CONF_LATITUDE: 43.26,
        CONF_LONGITUDE: 28.01,
    }
    assert result["options"] == {CONF_LANGUAGE: "bg-BG"}
    assert result["result"].unique_id == STATION_ID


@pytest.mark.parametrize(
    ("language", "country", "expected"),
    [
        ("bg", "BG", "bg-BG"),
        ("en", "GB", "en-GB"),
        ("en", None, "en-US"),
        ("es", None, "es-ES"),
        ("nb", "NO", "no-NO"),
        ("id", "ID", "in-ID"),
        ("en-GB", "US", "en-GB"),
        ("pt-BR", "BR", "pt-BR"),
        ("de", "AT", "de-DE"),
        ("xx", "XX", "en-US"),
    ],
)
def test_default_language(
    hass: HomeAssistant, language: str, country: str | None, expected: str
) -> None:
    """The forecast language starts as the closest one to Home Assistant's."""
    hass.config.language = language
    hass.config.country = country
    assert default_language(hass) == expected


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"exc": TimeoutError()}, "cannot_connect"),
        ({"exc": aiohttp.ClientConnectionError("no route")}, "cannot_connect"),
        ({"status": 500}, "cannot_connect"),
        ({"status": 401, "text": NOT_AUTHORIZED}, "invalid_auth"),
        ({"status": 204}, "station_not_reporting"),
    ],
)
async def test_user_flow_errors_and_recovery(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, kwargs: dict, error: str
) -> None:
    """A problem shows on the form; the same flow goes through once it is gone."""
    aioclient_mock.get(CURRENT_URL, **kwargs)
    result = await _submit_user(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}

    mock_api(aioclient_mock)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: NEW_KEY, CONF_STATION_ID: STATION_ID}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_user_flow_rejects_a_configured_station(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """One entry per station, however the ID is typed."""
    config_entry.add_to_hass(hass)
    mock_api(aioclient_mock)
    result = await _submit_user(hass, "ivarna103")
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


@pytest.mark.parametrize("source", ["reauth", "reconfigure"])
async def test_key_replacement(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
    source: str,
) -> None:
    """Reauth and reconfigure check the new key and save it."""
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)
    if source == "reauth":
        result = await config_entry.start_reauth_flow(hass)
        assert result["step_id"] == "reauth_confirm"
    else:
        result = await config_entry.start_reconfigure_flow(hass)
        assert result["step_id"] == "reconfigure"
    assert result["description_placeholders"]["station"] == STATION_ID

    aioclient_mock.clear_requests()
    aioclient_mock.get(CURRENT_URL, status=401, text=NOT_AUTHORIZED)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: "bad"}
    )
    assert result["errors"] == {"base": "invalid_auth"}
    assert config_entry.data[CONF_API_KEY] == API_KEY

    mock_api(aioclient_mock)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: f" {NEW_KEY} "}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == f"{source}_successful"
    assert config_entry.data[CONF_API_KEY] == NEW_KEY
    assert config_entry.data[CONF_STATION_ID] == STATION_ID
    # The reloaded entry calls the API with the new key
    assert aioclient_mock.mock_calls[-1][1].query["apiKey"] == NEW_KEY


async def test_key_replacement_while_station_is_silent(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """A silent station answers 204 to a good key: the key is accepted."""
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)
    result = await config_entry.start_reconfigure_flow(hass)

    mock_api(aioclient_mock, skip=(CURRENT_URL,))
    aioclient_mock.get(CURRENT_URL, status=204)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: NEW_KEY}
    )
    await hass.async_block_till_done()
    assert result["reason"] == "reconfigure_successful"
    assert config_entry.data[CONF_API_KEY] == NEW_KEY


async def test_options_flow(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """Options are saved and the entry reloads with them."""
    mock_api(aioclient_mock)
    await setup_entry(hass, config_entry)
    before = config_entry.runtime_data

    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_LANGUAGE: "bg-BG",
            CONF_CALENDAR_DAY_TEMPERATURE: True,
            CONF_FALLBACK_STATION: True,
        },
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert config_entry.options == {
        CONF_LANGUAGE: "bg-BG",
        CONF_CALENDAR_DAY_TEMPERATURE: True,
        CONF_FALLBACK_STATION: True,
    }
    assert config_entry.runtime_data is not before
    forecast_call = next(
        c for c in reversed(aioclient_mock.mock_calls) if "forecast" in str(c[1])
    )
    assert forecast_call[1].query["language"] == "bg-BG"
