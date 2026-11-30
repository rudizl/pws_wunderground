"""Client for the Weather Underground PWS API (run by The Weather Company).

The client knows the endpoints a PWS API key can call and nothing about Home
Assistant. Station records come back flat: the API nests the unit-dependent
values in a block named after the unit system ("metric", "imperial"), and
that block is merged into the record here, so callers read
``record["temp"]`` whatever the units.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import date
from http import HTTPStatus
import json
from typing import Any, Final

import aiohttp

API_HOST: Final = "https://api.weather.com"
API_KEYS_URL: Final = "https://www.wunderground.com/member/api-keys"
REQUEST_TIMEOUT: Final = 30

_UNIT_BLOCKS: Final = ("metric", "imperial", "metric_si", "uk_hybrid")
_NESTED_HUMIDITY: Final = {
    "humidityHigh": "max",
    "humidityLow": "min",
    "humidityAvg": "avg",
}
# The two answers that mean the key itself is not valid: a JSON error with
# this code for a malformed key, plain text for a key the API does not know
_CODE_INVALID_KEY: Final = "CDN-0001"
_TEXT_KEY_NOT_AUTHORIZED: Final = "apikey is not authorized"


class WundergroundError(Exception):
    """The API could not be reached or answered with an error."""


class WundergroundAuthError(WundergroundError):
    """The API rejected the key."""


class WundergroundNoDataError(WundergroundError):
    """The API has nothing for the request (HTTP 204).

    For a station that means it is unknown or has not reported for over an
    hour; the API does not tell the two apart.
    """


@dataclass(frozen=True, slots=True)
class NearbyStation:
    """A station from the list of stations around a point."""

    station_id: str
    distance_km: float | None
    qc_passed: bool
    updated: int | None
    """Epoch of the station's last report."""


def flatten(record: dict[str, Any]) -> dict[str, Any]:
    """Merge the unit block of a station record into the record."""
    flat = {key: value for key, value in record.items() if key not in _UNIT_BLOCKS}
    for block in _UNIT_BLOCKS:
        if isinstance(record.get(block), dict):
            flat.update(record[block])
    return flat


def _errors(body: Any) -> list[dict[str, Any]]:
    """Error entries of a response.

    v3 products wrap each one as {"error": {"code", "message"}}, v2 products
    put code and message on the entry itself.
    """
    if not isinstance(body, dict):
        return []
    entries = []
    for item in body.get("errors") or []:
        if isinstance(item, dict):
            inner = item.get("error", item)
            entries.append(inner if isinstance(inner, dict) else {"message": inner})
        else:
            entries.append({"message": item})
    return entries


class WundergroundClient:
    """The products of the API a PWS key gives access to."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        api_key: str,
        *,
        metric: bool = True,
    ) -> None:
        """Set up the client; `metric` picks the units of every answer."""
        self._session = session
        self._api_key = api_key
        self.metric = metric

    async def async_current(self, station_id: str) -> dict[str, Any]:
        """Return the latest observation of a station."""
        body = await self._station_request("/v2/pws/observations/current", station_id)
        return self._records(body, "observations", at_least_one=True)[0]

    async def async_today(self, station_id: str) -> list[dict[str, Any]]:
        """Return a station's observations since local midnight, oldest first."""
        body = await self._station_request("/v2/pws/observations/all/1day", station_id)
        return self._records(body, "observations")

    async def async_history(self, station_id: str, day: date) -> list[dict[str, Any]]:
        """Return a station's observations of one local day, oldest first."""
        body = await self._station_request(
            "/v2/pws/history/all", station_id, date=day.strftime("%Y%m%d")
        )
        return self._records(body, "observations")

    async def async_daily_history(
        self, station_id: str, start: date, end: date
    ) -> list[dict[str, Any]]:
        """Return one summary per local day from start to end, at most 31 days."""
        body = await self._station_request(
            "/v2/pws/history/daily",
            station_id,
            startDate=start.strftime("%Y%m%d"),
            endDate=end.strftime("%Y%m%d"),
        )
        return self._records(body, "observations")

    async def async_daily_summaries(self, station_id: str) -> list[dict[str, Any]]:
        """Return daily summaries of the last 7 days, the running day last."""
        body = await self._station_request("/v2/pws/dailysummary/7day", station_id)
        summaries = self._records(body, "summaries")
        for record in summaries:
            # Humidity extremes are humidityHigh/humidityLow on the record in
            # live answers; some descriptions of the API nest them instead
            nested = record.get("humidity")
            if isinstance(nested, dict):
                for field, key in _NESTED_HUMIDITY.items():
                    record.setdefault(field, nested.get(key))
        return summaries

    async def async_forecast(
        self, latitude: float, longitude: float, language: str
    ) -> dict[str, Any]:
        """Return the daily forecast for a point: today and five more days."""
        body = await self._request(
            "/v3/wx/forecast/daily/5day",
            geocode=f"{latitude},{longitude}",
            language=language,
            units=self._units,
        )
        if not isinstance(body, dict):
            raise WundergroundError("forecast: unexpected response")
        return body

    async def async_nearby_stations(
        self, latitude: float, longitude: float
    ) -> list[NearbyStation]:
        """Return the stations around a point, nearest first."""
        body = await self._request(
            "/v3/location/near", geocode=f"{latitude},{longitude}", product="pws"
        )
        near = body.get("location") if isinstance(body, dict) else None
        if not isinstance(near, dict):
            raise WundergroundError("location/near: unexpected response")

        def column(name: str) -> list[Any]:
            values = near.get(name)
            return values if isinstance(values, list) else []

        ids = column("stationId")
        distance, qc, updated = (
            column("distanceKm"),
            column("qcStatus"),
            column("updateTimeUtc"),
        )

        def at(values: list[Any], index: int) -> Any:
            return values[index] if index < len(values) else None

        return [
            NearbyStation(
                station_id=station_id,
                distance_km=at(distance, index),
                qc_passed=at(qc, index) == 1,
                updated=at(updated, index),
            )
            for index, station_id in enumerate(ids)
            if station_id
        ]

    @property
    def _units(self) -> str:
        return "m" if self.metric else "e"

    async def _station_request(self, path: str, station_id: str, **params: str) -> Any:
        return await self._request(
            path,
            stationId=station_id,
            units=self._units,
            numericPrecision="decimal",
            **params,
        )

    @staticmethod
    def _records(
        body: Any, field: str, *, at_least_one: bool = False
    ) -> list[dict[str, Any]]:
        records = body.get(field) if isinstance(body, dict) else None
        if not isinstance(records, list):
            raise WundergroundError(f"The response has no {field}")
        flat = [flatten(record) for record in records if isinstance(record, dict)]
        if at_least_one and not flat:
            raise WundergroundNoDataError(f"The response has no {field}")
        return flat

    async def _request(self, path: str, **params: str) -> Any:
        """Call one product and return its JSON body.

        The API key never appears in an exception message.
        """
        query = {"format": "json", "apiKey": self._api_key, **params}
        try:
            async with (
                asyncio.timeout(REQUEST_TIMEOUT),
                self._session.get(
                    f"{API_HOST}{path}",
                    params=query,
                    headers={"Accept-Encoding": "gzip"},
                ) as response,
            ):
                status = response.status
                text = await response.text()
        except TimeoutError:
            raise WundergroundError(f"{path}: no answer in time") from None
        except aiohttp.ClientError as err:
            raise WundergroundError(
                self._redact(f"{path}: {type(err).__name__}: {err}")
            ) from None

        if status == HTTPStatus.NO_CONTENT:
            raise WundergroundNoDataError(f"{path}: no data")
        try:
            body = json.loads(text) if text else None
        except ValueError:
            body = None  # not JSON, for example a gateway error page

        errors = _errors(body)
        message = "; ".join(
            " ".join(str(part) for part in (e.get("code"), e.get("message")) if part)
            for e in errors
        )
        if status == HTTPStatus.UNAUTHORIZED and (
            _TEXT_KEY_NOT_AUTHORIZED in text.lower()
            or any(e.get("code") == _CODE_INVALID_KEY for e in errors)
        ):
            raise WundergroundAuthError(
                self._redact(f"{path}: {message or 'API key rejected'}")
            )
        if status >= HTTPStatus.BAD_REQUEST or errors:
            raise WundergroundError(
                self._redact(f"{path}: HTTP {status} {message}".rstrip())
            )
        if not body:
            raise WundergroundError(f"{path}: empty or invalid response")
        return body

    def _redact(self, text: str) -> str:
        return text.replace(self._api_key, "**REDACTED**") if self._api_key else text
