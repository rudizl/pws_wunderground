"""How cold or hot the air feels: wind chill and heat index.

Both take metric values. The wind chill is the formula of Environment Canada
and the US National Weather Service (2001), defined at 10 °C and below with
wind over 4.8 km/h. The heat index is the regression of Rothfusz (1990) as the
NWS uses it, from 26.7 °C (80 °F) up; below that the air feels as it is.
"""

from __future__ import annotations

from typing import Final

WIND_CHILL_MAX_C: Final = 10.0
WIND_CHILL_MIN_KMH: Final = 4.8
HEAT_INDEX_MIN_C: Final = 26.7


def wind_chill(temp_c: float, wind_kmh: float) -> float:
    """Return the wind chill temperature in °C."""
    speed: float = wind_kmh**0.16
    return 13.12 + 0.6215 * temp_c - 11.37 * speed + 0.3965 * temp_c * speed


def heat_index(temp_c: float, humidity: float) -> float:
    """Return the heat index in °C."""
    t = temp_c * 9 / 5 + 32
    rh = humidity
    simple = 0.5 * (t + 61.0 + (t - 68.0) * 1.2 + rh * 0.094)
    if (simple + t) / 2 < 80:
        result = simple
    else:
        result = (
            -42.379
            + 2.04901523 * t
            + 10.14333127 * rh
            - 0.22475541 * t * rh
            - 6.83783e-3 * t * t
            - 5.481717e-2 * rh * rh
            + 1.22874e-3 * t * t * rh
            + 8.5282e-4 * t * rh * rh
            - 1.99e-6 * t * t * rh * rh
        )
        if rh < 13 and 80 <= t <= 112:
            result -= ((13 - rh) / 4) * ((17 - abs(t - 95)) / 17) ** 0.5
        elif rh > 85 and 80 <= t <= 87:
            result += ((rh - 85) / 10) * ((87 - t) / 5)
    return (result - 32) * 5 / 9


def feels_like(temp_c: float, wind_kmh: float | None, humidity: float | None) -> float:
    """Return the temperature the air feels like, in °C."""
    if (
        temp_c <= WIND_CHILL_MAX_C
        and wind_kmh is not None
        and wind_kmh > WIND_CHILL_MIN_KMH
    ):
        return wind_chill(temp_c, wind_kmh)
    if temp_c >= HEAT_INDEX_MIN_C and humidity is not None:
        return heat_index(temp_c, humidity)
    return temp_c
