"""Config flow: add a station, replace its API key, set the options."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import (
    CONF_API_KEY,
    CONF_LANGUAGE,
    CONF_LATITUDE,
    CONF_LONGITUDE,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
import voluptuous as vol

from .api import (
    API_KEYS_URL,
    WundergroundAuthError,
    WundergroundClient,
    WundergroundError,
    WundergroundNoDataError,
)
from .const import (
    CONF_CALENDAR_DAY_TEMPERATURE,
    CONF_FALLBACK_STATION,
    CONF_STATION_ID,
    DEFAULT_LANGUAGE,
    DOMAIN,
    FORECAST_LANGUAGES,
)
from .coordinator import PwsConfigEntry

_API_KEY = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
USER_SCHEMA = vol.Schema(
    {vol.Required(CONF_API_KEY): _API_KEY, vol.Required(CONF_STATION_ID): str}
)
API_KEY_SCHEMA = vol.Schema({vol.Required(CONF_API_KEY): _API_KEY})
PLACEHOLDERS = {"api_keys_url": API_KEYS_URL}


# Home Assistant language codes the API spells differently
LANGUAGE_ALIASES = {"nb": "no", "nn": "no", "id": "in", "he": "he"}
# The variant to use when the country does not settle it
PREFERRED_VARIANT = {"en": "en-US", "es": "es-ES", "pt": "pt-PT", "fr": "fr-FR"}


def default_language(hass: HomeAssistant) -> str:
    """Pick the forecast language closest to the language of Home Assistant."""
    language, _, region = hass.config.language.partition("-")
    language = LANGUAGE_ALIASES.get(language, language)
    for country in (region, hass.config.country):
        if country and (code := f"{language}-{country.upper()}") in FORECAST_LANGUAGES:
            return code
    if language in PREFERRED_VARIANT:
        return PREFERRED_VARIANT[language]
    return next(
        (code for code in FORECAST_LANGUAGES if code.startswith(f"{language}-")),
        DEFAULT_LANGUAGE,
    )


async def _async_read_station(
    hass: HomeAssistant, api_key: str, station_id: str
) -> tuple[dict[str, Any] | None, str | None]:
    """Read a station with a key; return its observation or an error key."""
    client = WundergroundClient(async_get_clientsession(hass), api_key)
    try:
        return await client.async_current(station_id), None
    except WundergroundAuthError:
        return None, "invalid_auth"
    except WundergroundNoDataError:
        return None, "station_not_reporting"
    except WundergroundError:
        return None, "cannot_connect"


class PwsConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add a station or replace its API key."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: PwsConfigEntry) -> PwsOptionsFlow:
        """Return the options flow."""
        return PwsOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the API key and the station."""
        errors: dict[str, str] = {}
        if user_input is not None:
            api_key = user_input[CONF_API_KEY].strip()
            station_id = user_input[CONF_STATION_ID].strip().upper()
            record, error = await _async_read_station(self.hass, api_key, station_id)
            if record is None:
                errors["base"] = error or "cannot_connect"
            else:
                # The ID as the API spells it
                station_id = record.get("stationID") or station_id
                await self.async_set_unique_id(station_id.upper())
                self._abort_if_unique_id_configured()
                data = {CONF_API_KEY: api_key, CONF_STATION_ID: station_id}
                # Kept so the forecast works while the station is silent
                if record.get("lat") is not None and record.get("lon") is not None:
                    data[CONF_LATITUDE] = record["lat"]
                    data[CONF_LONGITUDE] = record["lon"]
                return self.async_create_entry(
                    title=station_id,
                    data=data,
                    options={CONF_LANGUAGE: default_language(self.hass)},
                )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(  # type: ignore[arg-type,unused-ignore]
                USER_SCHEMA,  # type: ignore[arg-type,unused-ignore]
                user_input,
            ),
            errors=errors,
            description_placeholders=PLACEHOLDERS,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start again after the API rejected the key."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a new key after the API rejected the saved one."""
        return await self._async_replace_key("reauth_confirm", user_input)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the user replace the key at any time."""
        return await self._async_replace_key("reconfigure", user_input)

    async def _async_replace_key(
        self, step_id: str, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        entry = (
            self._get_reauth_entry()
            if step_id == "reauth_confirm"
            else self._get_reconfigure_entry()
        )
        station_id: str = entry.data[CONF_STATION_ID]
        errors: dict[str, str] = {}
        if user_input is not None:
            api_key = user_input[CONF_API_KEY].strip()
            _, error = await _async_read_station(self.hass, api_key, station_id)
            # A silent station cannot vouch for the key, but it does not
            # speak against it either: the API checks the key first
            if error in (None, "station_not_reporting"):
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_API_KEY: api_key}
                )
            errors["base"] = error or "cannot_connect"
        return self.async_show_form(
            step_id=step_id,
            data_schema=API_KEY_SCHEMA,  # type: ignore[arg-type,unused-ignore]
            errors=errors,
            description_placeholders={**PLACEHOLDERS, "station": station_id},
        )


class PwsOptionsFlow(OptionsFlowWithReload):
    """Options of a station."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the options."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        schema = vol.Schema(
            {
                vol.Required(CONF_LANGUAGE, default=DEFAULT_LANGUAGE): SelectSelector(
                    SelectSelectorConfig(
                        options=list(FORECAST_LANGUAGES),
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(
                    CONF_CALENDAR_DAY_TEMPERATURE, default=False
                ): BooleanSelector(),
                vol.Required(CONF_FALLBACK_STATION, default=False): BooleanSelector(),
            }
        )
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(  # type: ignore[arg-type,unused-ignore]
                schema,  # type: ignore[arg-type,unused-ignore]
                self.config_entry.options,
            ),
        )
