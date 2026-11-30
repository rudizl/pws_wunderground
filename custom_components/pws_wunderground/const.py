"""Constants of the Weather Underground PWS integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "pws_wunderground"
MANUFACTURER: Final = "Weather Underground"
ATTRIBUTION: Final = "Data provided by Weather Underground"

CONF_STATION_ID: Final = "station_id"
CONF_CALENDAR_DAY_TEMPERATURE: Final = "calendar_day_temperature"
CONF_FALLBACK_STATION: Final = "fallback_station"

DEFAULT_LANGUAGE: Final = "en-US"

OBSERVATION_INTERVAL: Final = timedelta(minutes=5)
SUMMARY_INTERVAL: Final = timedelta(minutes=15)
FORECAST_INTERVAL: Final = timedelta(minutes=30)
# A failed forecast refresh is retried at this pace, and the last forecast
# stays in use this long after the last good refresh
FORECAST_RETRY_INTERVAL: Final = timedelta(minutes=5)
FORECAST_GRACE: Final = timedelta(minutes=60)

# Fallback station: the list of nearby stations is read once a day, and at
# most this many of those that passed quality control are tried per refresh.
# (Its updateTimeUtc is not the time of a station's last report, so it says
# nothing about who is reporting now; the answer of each station does.)
NEARBY_MAX_AGE: Final = timedelta(hours=24)
NEARBY_TRIES: Final = 3
# The radiation calibration learns only while the forecast cloud cover of
# the running period is at most this (%)
CALIBRATION_MAX_CLOUD_COVER: Final = 30
# Fog only counts once the air has stayed saturated and calm this long
FOG_HOLD: Final = timedelta(minutes=15)
# A repair issue is raised after the own station has been silent this long
OFFLINE_ISSUE_AFTER: Final = timedelta(hours=1)

# Yesterday's history is read again once the station's clock passes this
# time, and a failed read is retried after this long
YESTERDAY_SETTLED_AT: Final = "00:30"
YESTERDAY_RETRY: Final = timedelta(hours=1)

# Days the forecast sensors cover (the API returns today and five more)
FORECAST_SENSOR_DAYS: Final = 5

# Languages the forecast API translates its texts into
FORECAST_LANGUAGES: Final = (
    "am-ET", "ar-AE", "az-AZ", "bg-BG", "bn-BD", "bn-IN", "bs-BA", "ca-ES",
    "cs-CZ", "da-DK", "de-DE", "el-GR", "en-GB", "en-IN", "en-US", "es-AR",
    "es-ES", "es-LA", "es-MX", "es-UN", "es-US", "et-EE", "fa-IR", "fi-FI",
    "fr-CA", "fr-FR", "gu-IN", "he-IL", "hi-IN", "hr-HR", "hu-HU", "in-ID",
    "is-IS", "it-IT", "iw-IL", "ja-JP", "jv-ID", "ka-GE", "kk-KZ", "km-KH",
    "kn-IN", "ko-KR", "lo-LA", "lt-LT", "lv-LV", "mk-MK", "mn-MN", "mr-IN",
    "ms-MY", "my-MM", "ne-IN", "ne-NP", "nl-NL", "no-NO", "om-ET", "pa-IN",
    "pa-PK", "pl-PL", "pt-BR", "pt-PT", "ro-RO", "ru-RU", "si-LK", "sk-SK",
    "sl-SI", "sq-AL", "sr-BA", "sr-ME", "sr-RS", "sv-SE", "sw-KE", "ta-IN",
    "ta-LK", "te-IN", "ti-ER", "ti-ET", "tg-TJ", "th-TH", "tk-TM", "tl-PH",
    "tr-TR", "uk-UA", "ur-PK", "uz-UZ", "vi-VN", "zh-CN", "zh-HK", "zh-TW",
)  # fmt: skip
