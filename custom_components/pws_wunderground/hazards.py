"""Frost tonight and the risk of ice now.

Both take metric values. The station measures the air at about 2 m; the
ground under a clear, calm night sky gets colder than that, so frost is
possible with the air a few degrees above zero. The thresholds are the usual
rules of thumb of gardeners and road services, not a model:

- frost tonight: the forecast low of the coming night is 0 °C or below, or
  3 °C or below with little cloud and little wind;
- ice now: the air is at 1 °C or below and there is water to freeze: it
  falls now, the forecast for now is freezing rain or sleet, rain from the
  last 24 hours lies on the ground while the air is below zero, or the air
  is saturated below zero, so hoar frost and rime form.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

FROST_LOW_C: Final = 0.0
FROST_CLEAR_LOW_C: Final = 3.0
FROST_CLEAR_MAX_CLOUD: Final = 40
FROST_CLEAR_MAX_WIND_KMH: Final = 15.0

ICE_MAX_TEMP_C: Final = 1.0
ICE_DEPOSIT_MAX_SPREAD_C: Final = 1.0
# TWC icon codes: rain and snow, rain and sleet, wintry mix, freezing drizzle,
# freezing rain, sleet
FREEZING_ICONS: Final = frozenset({5, 6, 7, 8, 10, 18})


@dataclass(frozen=True, slots=True)
class Night:
    """The forecast of one night."""

    low_c: float | None
    cloud_cover: float | None
    wind_kmh: float | None


def frost_expected(night: Night) -> bool:
    """Whether the night is cold enough for frost."""
    low = night.low_c
    if low is None:
        return False
    if low <= FROST_LOW_C:
        return True
    return (
        low <= FROST_CLEAR_LOW_C
        and night.cloud_cover is not None
        and night.cloud_cover <= FROST_CLEAR_MAX_CLOUD
        and (night.wind_kmh is None or night.wind_kmh <= FROST_CLEAR_MAX_WIND_KMH)
    )


def ice_risk(
    *,
    temp_c: float | None,
    dewpoint_c: float | None,
    precip_rate_mm_h: float | None,
    rain_last_24h_mm: float | None,
    forecast_icon: int | None,
) -> str | None:
    """Return why ice is likely now, or None when it is not."""
    if temp_c is None or temp_c > ICE_MAX_TEMP_C:
        return None
    if precip_rate_mm_h is not None and precip_rate_mm_h > 0:
        return "precipitation"
    if forecast_icon in FREEZING_ICONS:
        return "freezing_precipitation"
    if temp_c <= 0 and rain_last_24h_mm is not None and rain_last_24h_mm > 0:
        return "wet_surfaces"
    if (
        temp_c <= 0
        and dewpoint_c is not None
        and temp_c - dewpoint_c <= ICE_DEPOSIT_MAX_SPREAD_C
    ):
        return "hoar_frost"
    return None
