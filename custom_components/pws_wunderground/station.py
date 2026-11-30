"""Values derived from a station's recent observations.

Records are the flat ones the API client returns (the unit block merged into
the record). The API gives a snapshot every 5 minutes. Rain in the last hour or day and
the pressure tendency need the snapshots before it, so they are kept here.
At startup the buffers are filled from the station's recent history, so the
values are there at once instead of after an hour or three.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta
import itertools
from typing import Any

# Rain buffer reach, and how much of the last hour it must cover
RAIN_BUFFER_SECONDS = 2 * 3600
RAIN_HOUR_MIN_COVERAGE = 55 * 60
# Pressure: tendency over 3 hours (the WMO convention), reported once 2 h 45
# min are covered
PRESSURE_WINDOW_SECONDS = 3 * 3600
PRESSURE_MIN_COVERAGE = 165 * 60
PRESSURE_BUFFER_SECONDS = PRESSURE_WINDOW_SECONDS + 15 * 60
# hPa per 3 hours; below STEADY the change is within sensor noise. "Quickly"
# is the rate weather services use for a notable change (about 2 hPa/3 h).
PRESSURE_STEADY_HPA = 0.5
PRESSURE_QUICK_HPA = 2.0
HPA_PER_INHG = 33.8639

TREND_STATES = [
    "falling_quickly",
    "falling",
    "steady",
    "rising",
    "rising_quickly",
]


def record_epoch(record: dict[str, Any]) -> int | None:
    """Epoch of an observation or history record."""
    try:
        return int(record["epoch"])
    except (KeyError, TypeError, ValueError):
        return None


def record_day(record: dict[str, Any]) -> str | None:
    """Local date (YYYY-MM-DD) of a record."""
    return (record.get("obsTimeLocal") or "")[:10] or None


def record_pressure(record: dict[str, Any]) -> float | None:
    """Pressure of a current observation, or the middle of a history record."""
    if record.get("pressure") is not None:
        return float(record["pressure"])
    high, low = record.get("pressureMax"), record.get("pressureMin")
    if high is not None and low is not None:
        return (float(high) + float(low)) / 2
    return None


def record_rain_total(record: dict[str, Any]) -> float | None:
    """Rain since local midnight."""
    value = record.get("precipTotal")
    return None if value is None else float(value)


class RainSeries:
    """Daily rain totals of recent observations."""

    def __init__(self) -> None:
        """Start empty."""
        self._points: list[tuple[int, float, str | None]] = []

    def add(self, epoch: int, total: float, day: str | None) -> None:
        """Add a point; older and repeated observations are ignored."""
        if self._points and self._points[-1][0] >= epoch:
            return
        self._points.append((epoch, total, day))
        while self._points and self._points[0][0] < epoch - RAIN_BUFFER_SECONDS:
            self._points.pop(0)

    def clear(self) -> None:
        """Forget all points."""
        self._points.clear()

    def __len__(self) -> int:
        """Return the number of points."""
        return len(self._points)

    @property
    def last_hour(self) -> float | None:
        """Rain over the last 60 minutes, or None until an hour is covered."""
        if len(self._points) < 2:
            return None
        end = self._points[-1][0]
        start_index = None
        for index, (epoch, _, _) in enumerate(self._points):
            if epoch <= end - 3600:
                start_index = index
        if start_index is None:
            if self._points[0][0] > end - RAIN_HOUR_MIN_COVERAGE:
                return None
            start_index = 0
        rain = 0.0
        points = self._points[start_index:]
        for (_, previous, day_before), (_, current, day) in itertools.pairwise(points):
            if current >= previous:
                rain += current - previous
            elif day is None or day != day_before:
                # The total restarts at local midnight
                rain += current
            # A drop within the same day is a correction, not new rain
        return round(rain, 2)


class PressureSeries:
    """Recent pressure readings, for the 3-hour tendency."""

    def __init__(self) -> None:
        """Start empty."""
        self._points: list[tuple[int, float]] = []

    def add(self, epoch: int, pressure: float) -> None:
        """Add a reading; older and repeated observations are ignored."""
        if self._points and self._points[-1][0] >= epoch:
            return
        self._points.append((epoch, pressure))
        while self._points and self._points[0][0] < epoch - PRESSURE_BUFFER_SECONDS:
            self._points.pop(0)

    def clear(self) -> None:
        """Forget all points."""
        self._points.clear()

    @property
    def change_3h(self) -> float | None:
        """Change over the last 3 hours, in the units of the readings."""
        if len(self._points) < 2:
            return None
        end_epoch, end_value = self._points[-1]
        start = None
        for epoch, value in self._points:
            if epoch <= end_epoch - PRESSURE_WINDOW_SECONDS:
                start = (epoch, value)
        if start is None:
            first_epoch, first_value = self._points[0]
            if first_epoch > end_epoch - PRESSURE_MIN_COVERAGE:
                return None
            start = (first_epoch, first_value)
        return round(end_value - start[1], 2)


def pressure_trend(change: float | None, metric: bool) -> str | None:
    """Tendency class of a 3-hour pressure change."""
    if change is None:
        return None
    hpa = change if metric else change * HPA_PER_INHG
    if abs(hpa) < PRESSURE_STEADY_HPA:
        return "steady"
    if hpa > 0:
        return "rising_quickly" if hpa >= PRESSURE_QUICK_HPA else "rising"
    return "falling_quickly" if hpa <= -PRESSURE_QUICK_HPA else "falling"


def rain_last_24h(
    today_total: float | None,
    yesterday: Iterable[dict[str, Any]],
    now_local: datetime,
) -> float | None:
    """Rain in the last 24 hours, across local midnight.

    That is today's total so far plus the part of yesterday's total that fell
    after this time of day. `yesterday` is the station's history for the
    previous local day.
    """
    if today_total is None:
        return None
    records = [r for r in yesterday if record_rain_total(r) is not None]
    if not records:
        return None
    records.sort(key=lambda r: record_epoch(r) or 0)
    day = record_day(records[-1])
    if day != (now_local - timedelta(days=1)).date().isoformat():
        return None  # not yesterday's history
    totals: list[tuple[str, float]] = []
    for record in records:
        total = record_rain_total(record)
        if total is not None:
            totals.append((record.get("obsTimeLocal") or "", total))
    whole_day = max(total for _, total in totals)
    cutoff = (now_local - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
    before = [total for stamp, total in totals if stamp <= cutoff]
    fallen_before = max(before) if before else 0.0
    return round(today_total + whole_day - fallen_before, 2)
