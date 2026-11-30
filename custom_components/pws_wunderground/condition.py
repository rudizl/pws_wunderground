"""Current weather condition from the station's own readings.

The PWS API has no condition or icon for the current observation. The
forecast icon of the running 12-hour period is a poor stand-in: it says
"cloudy" while the sun is out, and "rainy" for a whole evening in which the
station has not seen a drop.

The station measures things that settle the question better than a forecast
can:

- rain rate: if it rains at the station, it rains. Whether it falls as rain,
  sleet or snow follows the wet-bulb temperature (Stull 2011), which takes
  the humidity into account; without humidity the air temperature is used;
- solar radiation in daylight: compared with what a clear sky would give at
  the sun elevation of the observation (Haurwitz clear-sky model), it shows
  how much of the sun the clouds block. The ratio is the median of 20 minutes
  and the sky class only changes when the ratio clears the threshold by a
  margin, so passing clouds do not flip the icon every 5 minutes. Each
  sensor reads differently (Ecowitt stations derive W/m² from a lux reading),
  so the ratio is scaled by what the sensor shows on clear days;
- temperature, dew point and wind: a dew point spread of 1 °C or less in
  calm air is fog.

The order is: rain first, then fog, then the radiation ratio, then the
forecast as the fallback. The thresholds are this integration's own. The 75%
line for "sunny" is close to what CumulusMX uses for its sunshine flag and to
the Meteo-France sunshine-duration threshold; 7.6 mm/h is the AMS boundary
for heavy rain; a wet-bulb temperature around 1 °C is where rain and snow are
about equally likely (Jennings et al. 2018).
"""

from __future__ import annotations

from collections import deque
from datetime import date, datetime
import math
import statistics
from typing import Any

from astral import Observer
from astral.sun import elevation as solar_elevation
from homeassistant.components.weather import (
    ATTR_CONDITION_CLEAR_NIGHT,
    ATTR_CONDITION_CLOUDY,
    ATTR_CONDITION_FOG,
    ATTR_CONDITION_LIGHTNING,
    ATTR_CONDITION_LIGHTNING_RAINY,
    ATTR_CONDITION_PARTLYCLOUDY,
    ATTR_CONDITION_POURING,
    ATTR_CONDITION_RAINY,
    ATTR_CONDITION_SNOWY,
    ATTR_CONDITION_SNOWY_RAINY,
    ATTR_CONDITION_SUNNY,
)

# Below this sun elevation the radiation reading says little about clouds
# (low sun, long path through the air, obstacles around the sensor).
MIN_ELEVATION_FOR_SOLAR = 10.0
# Measured / clear-sky radiation
SUNNY_RATIO = 0.75
PARTLY_CLOUDY_RATIO = 0.40
# How far past a threshold the ratio must go before the sky class changes
HYSTERESIS = 0.05
# Ratios averaged over this window
SMOOTHING_SECONDS = 20 * 60
# 7.6 mm/h is the usual threshold for heavy rain
POURING_MM_H = 7.6
# Air temperature limits, used when there is no humidity reading
SNOW_MAX_C = 0.0
SLEET_MAX_C = 2.0
# Wet-bulb limits, used when there is
SNOW_MAX_WET_BULB_C = 0.0
SLEET_MAX_WET_BULB_C = 1.0
# Fog: dew point within this of the temperature, in air calmer than this
FOG_MAX_SPREAD_C = 1.0
FOG_MAX_WIND_KMH = 10.0
# TWC thunderIndex is 0 (none) to 5; from 2 a storm is likely enough to call
# rain at the gauge a thunderstorm
THUNDER_INDEX_MIN = 2
# Conditions a dry gauge rules out. Snow is left alone: an unheated gauge
# does not see it until it melts. Without a lightning detector, a storm in
# the forecast is not a storm now either.
DRY_GAUGE_OVERRIDES = (
    ATTR_CONDITION_RAINY,
    ATTR_CONDITION_POURING,
    ATTR_CONDITION_SNOWY_RAINY,
    ATTR_CONDITION_LIGHTNING_RAINY,
    ATTR_CONDITION_LIGHTNING,
)
SNOW_FROM_FORECAST = (ATTR_CONDITION_SNOWY, ATTR_CONDITION_SNOWY_RAINY)
THUNDER_FROM_FORECAST = (ATTR_CONDITION_LIGHTNING, ATTR_CONDITION_LIGHTNING_RAINY)

# Sky classes from the radiation ratio, lowest first
_SKY_LEVELS = (
    ATTR_CONDITION_CLOUDY,
    ATTR_CONDITION_PARTLYCLOUDY,
    ATTR_CONDITION_SUNNY,
)
_SKY_THRESHOLDS = (
    (ATTR_CONDITION_SUNNY, SUNNY_RATIO),
    (ATTR_CONDITION_PARTLYCLOUDY, PARTLY_CLOUDY_RATIO),
)

# Calibration of the radiation sensor
CALIBRATION_MIN_ELEVATION = 20.0
CALIBRATION_DAYS = 30
CALIBRATION_MIN_DAYS = 7
CALIBRATION_PERCENTILE = 0.9
CALIBRATION_LIMITS = (0.7, 1.5)


def sun_elevation(latitude: float, longitude: float, when: datetime) -> float:
    """Sun elevation in degrees at the given place and time (UTC aware)."""
    return float(solar_elevation(Observer(latitude, longitude), when))


def clear_sky_radiation(elevation_deg: float) -> float:
    """Global horizontal irradiance under a clear sky, W/m² (Haurwitz 1945)."""
    if elevation_deg <= 0:
        return 0.0
    sin_e = math.sin(math.radians(elevation_deg))
    return 1098.0 * sin_e * math.exp(-0.057 / sin_e)


def clear_sky_ratio(
    solar_radiation: float | None, elevation_deg: float | None
) -> float | None:
    """Measured over clear-sky radiation, or None when the sun is too low."""
    if (
        solar_radiation is None
        or elevation_deg is None
        or elevation_deg < MIN_ELEVATION_FOR_SOLAR
    ):
        return None
    return solar_radiation / clear_sky_radiation(elevation_deg)


def wet_bulb(temp_c: float, humidity: float) -> float:
    """Wet-bulb temperature in °C (Stull 2011, valid for 5-99% humidity)."""
    rh = min(max(humidity, 5.0), 99.0)
    return float(
        temp_c * math.atan(0.151977 * math.sqrt(rh + 8.313659))
        + math.atan(temp_c + rh)
        - math.atan(rh - 1.676331)
        + 0.00391838 * rh**1.5 * math.atan(0.023101 * rh)
        - 4.686035
    )


def classify_sky(ratio: float, previous: str | None = None) -> str:
    """Sky class for a radiation ratio, keeping the previous class near a line.

    To leave its class the ratio has to pass a threshold by HYSTERESIS.
    """
    level = _SKY_LEVELS.index(previous) if previous in _SKY_LEVELS else None
    for sky, threshold in _SKY_THRESHOLDS:
        if level is None:
            limit = threshold
        elif level >= _SKY_LEVELS.index(sky):
            limit = threshold - HYSTERESIS
        else:
            limit = threshold + HYSTERESIS
        if ratio >= limit:
            return sky
    return ATTR_CONDITION_CLOUDY


class SkyTracker:
    """Smoothed radiation ratio and the sky class it gives, with memory."""

    def __init__(self) -> None:
        """Start empty."""
        self._samples: deque[tuple[int, float]] = deque()
        self.sky: str | None = None

    def add(self, epoch: int, ratio: float | None) -> None:
        """Take the ratio of a new observation (None when the sun is low)."""
        if ratio is None:
            self.reset()
            return
        if self._samples and self._samples[-1][0] >= epoch:
            return
        self._samples.append((epoch, ratio))
        while self._samples and self._samples[0][0] < epoch - SMOOTHING_SECONDS:
            self._samples.popleft()
        self.sky = classify_sky(
            statistics.median(r for _, r in self._samples), self.sky
        )

    @property
    def ratio(self) -> float | None:
        """Median ratio over the smoothing window.

        The median, not the mean: one cloud passing in front of the sun at
        the moment of a reading does not move it.
        """
        if not self._samples:
            return None
        return statistics.median(r for _, r in self._samples)

    def reset(self) -> None:
        """Forget everything (low sun, or another station)."""
        self._samples.clear()
        self.sky = None


class SolarCalibration:
    """What the radiation sensor reads on clear days, relative to Haurwitz.

    Every day the highest 20-minute median ratio seen with the sun at 20° or
    more is kept; a median, so one bright reading at the edge of a cloud
    does not count. On a clear day that is the sensor's clear-sky reading;
    on a cloudy day it is lower. The 90th percentile of the last 30 daily
    values picks the clear days, and the ratio is divided by it. Until 7
    days are known, nothing is scaled, and the factor stays between 0.7 and
    1.5, so a week of clouds cannot make a dull sky look sunny.
    """

    def __init__(self, daily_max: dict[str, float] | None = None) -> None:
        """Start from stored daily maxima."""
        self.daily_max: dict[str, float] = dict(daily_max or {})

    def add(self, day: date, ratio: float, elevation_deg: float) -> bool:
        """Record a raw reading; True when the stored data changed."""
        if elevation_deg < CALIBRATION_MIN_ELEVATION or ratio <= 0:
            return False
        key = day.isoformat()
        if ratio <= self.daily_max.get(key, 0.0):
            return False
        self.daily_max[key] = ratio
        for old in sorted(self.daily_max)[:-CALIBRATION_DAYS]:
            del self.daily_max[old]
        return True

    @property
    def factor(self) -> float | None:
        """The clear-sky reading of the sensor, or None while still learning."""
        values = sorted(self.daily_max.values())
        if len(values) < CALIBRATION_MIN_DAYS:
            return None
        # Nearest rank: of 10 values the 9th, not the highest
        rank = math.ceil(CALIBRATION_PERCENTILE * len(values))
        index = min(len(values) - 1, max(rank - 1, 0))
        low, high = CALIBRATION_LIMITS
        return min(max(values[index], low), high)

    def apply(self, ratio: float | None) -> float | None:
        """Scale a raw ratio by the learned factor."""
        factor = self.factor
        if ratio is None or factor is None:
            return ratio
        return ratio / factor

    def as_dict(self) -> dict[str, Any]:
        """For storage."""
        return {"daily_max": self.daily_max}


def _precipitation(
    rate_mm_h: float,
    frost_check: float | None,
    snow_line: float,
    cold: bool,
    thunder: bool,
) -> str:
    """Condition while the gauge sees precipitation."""
    if thunder:
        return ATTR_CONDITION_LIGHTNING_RAINY
    if frost_check is not None and frost_check <= snow_line:
        return ATTR_CONDITION_SNOWY
    if rate_mm_h >= POURING_MM_H:
        return ATTR_CONDITION_POURING
    return ATTR_CONDITION_SNOWY_RAINY if cold else ATTR_CONDITION_RAINY


def foggy(
    temp_c: float | None,
    dewpoint_c: float | None,
    wind_kmh: float | None,
    ratio: float | None,
) -> bool:
    """Saturated, calm air with the sun not getting through."""
    return (
        temp_c is not None
        and dewpoint_c is not None
        and temp_c - dewpoint_c <= FOG_MAX_SPREAD_C
        and (wind_kmh is None or wind_kmh < FOG_MAX_WIND_KMH)
        and (ratio is None or ratio < PARTLY_CLOUDY_RATIO)
    )


def _under_sky(sky: str, cold: bool, forecast_condition: str | None) -> str:
    """Condition from the sky class the radiation sensor gives."""
    if sky != ATTR_CONDITION_CLOUDY:
        return sky
    if forecast_condition == ATTR_CONDITION_FOG:
        return ATTR_CONDITION_FOG
    # An unheated gauge does not see falling snow. Under a dull sky in the
    # cold, keep the forecast's snow instead of plain "cloudy"
    if cold and forecast_condition in SNOW_FROM_FORECAST:
        return forecast_condition
    return ATTR_CONDITION_CLOUDY


def _from_forecast(
    forecast_condition: str | None,
    gauge_reads: bool,
    cold: bool,
    elevation_deg: float | None,
) -> str | None:
    """Forecast for the running period, corrected by what the station knows.

    A rain gauge reading 0 means it does not rain now, whatever the forecast
    for the next hours says; in the cold, snow in the forecast is kept
    because an unheated gauge does not see it fall.
    """
    keep_snow = cold and forecast_condition in SNOW_FROM_FORECAST
    if gauge_reads and not keep_snow and forecast_condition in DRY_GAUGE_OVERRIDES:
        forecast_condition = ATTR_CONDITION_CLOUDY
    if elevation_deg is None:
        return forecast_condition
    is_day = elevation_deg > 0
    if forecast_condition == ATTR_CONDITION_SUNNY and not is_day:
        return ATTR_CONDITION_CLEAR_NIGHT
    if forecast_condition == ATTR_CONDITION_CLEAR_NIGHT and is_day:
        return ATTR_CONDITION_SUNNY
    return forecast_condition


def station_condition(
    *,
    precip_rate_mm_h: float | None,
    temp_c: float | None,
    elevation_deg: float | None,
    forecast_condition: str | None,
    solar_radiation: float | None = None,
    ratio: float | None = None,
    sky: str | None = None,
    humidity: float | None = None,
    dewpoint_c: float | None = None,
    wind_kmh: float | None = None,
    thunder_index: int | None = None,
) -> str | None:
    """Return the current condition, preferring what the station measures.

    `ratio` and `sky` come from a SkyTracker; without them a single
    solar_radiation reading is used.
    """
    if ratio is None:
        ratio = clear_sky_ratio(solar_radiation, elevation_deg)
    if sky is None and ratio is not None:
        sky = classify_sky(ratio)

    # Rain or snow follows the wet-bulb temperature where humidity is known
    frost_check: float | None
    if temp_c is not None and humidity is not None:
        frost_check = wet_bulb(temp_c, humidity)
        snow_line, sleet_line = SNOW_MAX_WET_BULB_C, SLEET_MAX_WET_BULB_C
    else:
        frost_check, snow_line, sleet_line = temp_c, SNOW_MAX_C, SLEET_MAX_C
    cold = frost_check is not None and frost_check <= sleet_line
    # Near freezing under a clear sky, a tipping gauge is melting old snow
    melting = cold and ratio is not None and ratio >= SUNNY_RATIO

    if precip_rate_mm_h is not None and precip_rate_mm_h > 0 and not melting:
        thunder = forecast_condition in THUNDER_FROM_FORECAST or (
            thunder_index is not None and thunder_index >= THUNDER_INDEX_MIN
        )
        return _precipitation(precip_rate_mm_h, frost_check, snow_line, cold, thunder)
    if foggy(temp_c, dewpoint_c, wind_kmh, ratio):
        return ATTR_CONDITION_FOG
    if sky is not None:
        return _under_sky(sky, cold, forecast_condition)
    return _from_forecast(
        forecast_condition, precip_rate_mm_h is not None, cold, elevation_deg
    )
