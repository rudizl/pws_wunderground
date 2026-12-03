# Changelog

## v1.2.1

- Stop using the deprecated `UndefinedType` alias, which Home Assistant
  2026.11 warns about and 2027.12 removes.

## v1.2.0

- Frost tonight: a binary sensor from the forecast of the coming night, on
  at a low of 0 °C or below, or up to 3 °C under a clear, calm sky.
- Ice risk: a binary sensor from the station and the forecast for now, with
  the reason (precipitation, freezing rain or sleet, wet surfaces freezing,
  hoar frost).
- The "feels like" temperature of each forecast period is worked out from its
  temperature, wind and humidity (wind chill or heat index). The API's figure
  for a day part was the wind chill of its coldest hour, so a 5 °C day felt
  like -9 °C.
- The pressure change over 3 hours has the unit `hPa/3h` (`inHg/3h`), so a
  card can tell it from a change per hour. Home Assistant asks once to fix
  the unit of its long-term statistics.

## v1.1.0

- Rain this month: a new sensor, from the station's daily history (one call
  after midnight and one after 00:30) plus today's rain.
- Today's highest solar radiation and UV index from the daily summary, off by
  default like the other highs.
- The forecast of the weather entity carries the "feels like" temperature of
  each period: the wind chill in the cold, the heat index in the heat.
- The solar sensor calibration only learns while the forecast for the running
  period has at most 30% cloud.
- Error messages are translated (English and Bulgarian).
- The names of the forecast sensors per period come from the translations,
  with the period's name in them.
- README: data updates, known limitations, troubleshooting and removal.
- The manifest names its categories; CI uses the current GitHub actions.

## v1.0.1

Fixes from a review of 1.0.0.

- Fallback station: candidates are no longer filtered by the `updateTimeUtc`
  of the nearby-stations list. That field is hours old even for stations that
  report every few minutes, so no station ever qualified. A station's own
  answer now tells whether it reports, and the station that worked last time
  is asked first.
- Rain today is unavailable while a fallback station is read, so its total
  does not enter this station's long-term statistics.
- Snow in the forecast is in centimetres (it was labelled millimetres).
- Sunrise, sunset and moon phase are read for the local day, also in the
  hours after midnight when the forecast can still start with yesterday.
- Radiation calibration learns from the 20-minute median instead of single
  readings, takes the 90th percentile properly with few days, and keeps the
  factor at 0.7 or more.
- Fog needs 15 minutes of saturated, calm air.
- A pending calibration is saved on unload and does not come back after the
  entry is removed; removing the entry also clears its repair issue.
- A station silent at startup counts as silent since its last record.
- Rain in the last 24 hours is today's total when the station did not report
  the day before, instead of unknown.
- Forecast language: Norwegian and Indonesian map to the codes the API uses;
  English and Spanish without a country default to en-US and es-ES.
- README: the numbering of the 12-hour forecast sensors compared with recent
  `wundergroundpws` releases, the call count with the fallback option, and
  what stays available while the station is silent.
- CI also runs on Python 3.14 with the newest Home Assistant.

## v1.0.0

First release.
