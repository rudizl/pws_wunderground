"""The daily forecast as the API returns it, with a few ways to read it.

The response is a set of parallel lists. Top-level fields have one value per
day (today first); the fields under "daypart" have one per 12-hour period:
index 0 is today's day part, 1 tonight, 2 tomorrow's day part and so on.
After 3 pm local time the API empties today's day part, so index 0 of every
daypart field is null and the running period is index 1.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from homeassistant.components.weather import (
    ATTR_CONDITION_CLEAR_NIGHT,
    ATTR_CONDITION_CLOUDY,
    ATTR_CONDITION_EXCEPTIONAL,
    ATTR_CONDITION_FOG,
    ATTR_CONDITION_HAIL,
    ATTR_CONDITION_LIGHTNING_RAINY,
    ATTR_CONDITION_PARTLYCLOUDY,
    ATTR_CONDITION_POURING,
    ATTR_CONDITION_RAINY,
    ATTR_CONDITION_SNOWY,
    ATTR_CONDITION_SNOWY_RAINY,
    ATTR_CONDITION_SUNNY,
    ATTR_CONDITION_WINDY,
)

# TWC icon code -> Home Assistant condition. 44 ("not available") has none.
_CONDITIONS: Final[dict[str, tuple[int, ...]]] = {
    # tornado, tropical storm, hurricane, dust, smoke
    ATTR_CONDITION_EXCEPTIONAL: (0, 1, 2, 19, 22),
    # strong, plain, isolated and scattered thunderstorms
    ATTR_CONDITION_LIGHTNING_RAINY: (3, 4, 37, 38, 47),
    # rain with snow or sleet, wintry mix, freezing drizzle and rain, sleet
    ATTR_CONDITION_SNOWY_RAINY: (5, 6, 7, 8, 10, 18),
    # drizzle, showers, rain, scattered showers
    ATTR_CONDITION_RAINY: (9, 11, 12, 39, 45),
    # flurries, snow showers, blowing snow, snow, heavy snow, blizzard, ice crystals
    ATTR_CONDITION_SNOWY: (13, 14, 15, 16, 25, 41, 42, 43, 46),
    # hail, rain with hail
    ATTR_CONDITION_HAIL: (17, 35),
    # fog, haze
    ATTR_CONDITION_FOG: (20, 21),
    ATTR_CONDITION_WINDY: (23, 24),
    ATTR_CONDITION_CLOUDY: (26, 27, 28),
    ATTR_CONDITION_PARTLYCLOUDY: (29, 30),
    ATTR_CONDITION_CLEAR_NIGHT: (31, 33),
    # sunny, mostly sunny, hot
    ATTR_CONDITION_SUNNY: (32, 34, 36),
    ATTR_CONDITION_POURING: (40,),
}
ICON_CONDITIONS: Final[dict[int, str]] = {
    code: condition for condition, codes in _CONDITIONS.items() for code in codes
}


def condition_from_icon(icon_code: int | None) -> str | None:
    """Map a TWC icon code to a Home Assistant weather condition."""
    return None if icon_code is None else ICON_CONDITIONS.get(icon_code)


@dataclass(frozen=True, slots=True)
class Forecast:
    """One response of the daily forecast product."""

    raw: dict[str, Any]

    @property
    def days(self) -> int:
        """Number of days in the forecast."""
        return len(self.raw.get("validTimeUtc") or [])

    def daily(self, field: str, day: int = 0) -> Any:
        """Return a per-day (24-hour) field; day 0 is today."""
        return _item(self.raw.get(field), day)

    def today(self, now: datetime) -> int:
        """Return the index of the day that is today at the forecast's place.

        Shortly after midnight the response can still start with the day
        that just ended.
        """
        for day, stamp in enumerate(self.raw.get("validTimeLocal") or []):
            try:
                start = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%S%z")
            except (TypeError, ValueError):
                continue
            if start.date() >= now.astimezone(start.tzinfo).date():
                return day
        return 0

    def daypart(self, field: str, period: int) -> Any:
        """Return a field of one 12-hour period."""
        dayparts = self.raw.get("daypart")
        if not isinstance(dayparts, list) or not dayparts:
            return None
        return _item((dayparts[0] or {}).get(field), period)

    @property
    def current_period(self) -> int:
        """Index of the 12-hour period that is running now."""
        return 1 if self.daypart("iconCode", 0) is None else 0

    @property
    def coming_night(self) -> int | None:
        """Index of the night that is running now or comes next."""
        for period in range(self.current_period, self.days * 2):
            day_or_night = self.daypart("dayOrNight", period)
            if day_or_night == "N" or (day_or_night is None and period % 2):
                return period
        return None

    def current(self, field: str) -> Any:
        """Return a daypart field of the running period."""
        return self.daypart(field, self.current_period)

    def condition(self, period: int) -> str | None:
        """Return the Home Assistant condition of one 12-hour period."""
        return condition_from_icon(self.daypart("iconCode", period))


def _item(values: Any, index: int) -> Any:
    if isinstance(values, list) and 0 <= index < len(values):
        return values[index]
    return None
