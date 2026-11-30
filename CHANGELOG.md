# Changelog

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
