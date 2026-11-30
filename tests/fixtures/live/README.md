# Live API captures

Responses of the nine products a PWS API key can call, captured for station
IVARNA103 on 30 November 2026 at 19:08 local time (17:08 UTC), with
`units=m` and `numericPrecision=decimal` unless the file name says otherwise.

- The API key is not in any file. Coordinates are rounded to two decimals.
- `../current.json`, `../summary.json` and `../forecast.json` are complete
  captures from the same minute and are the fixtures the tests load.
- The files here are for reference. `rapid_1day`, `hourly_7day`,
  `history_all` and `history_hourly` keep the first and last three records
  only (the full responses have 229, 141, 288 and 24).

What the captures settle:

- `forecast/daily/5day` returns six days and twelve dayparts. After 3 pm
  `temperatureMax[0]` and index 0 of every daypart field are null;
  `calendarDayTemperatureMax[0]` stays.
- `dailysummary/7day` returns seven records, oldest first, the last one
  being the running day. Humidity extremes are on the record, not in the
  unit block. Each record carries `tz`.
- Without `numericPrecision=decimal` temperature, wind, humidity and
  elevation are integers; pressure and precipitation stay decimal.
- An unknown station answers 204 with an empty body. A key without access
  to a product answers 401 with the plain text
  `apikey is not authorized for this product`.
- `Cache-Control`: current `max-age=0..5`, daily summary and recent history
  `max-age=900`, forecast up to its `expirationTimeUtc`, history 86400.

`history_daily_month.json` was captured later, on 30 November 2026 at 23:10
local time: `history/daily` with `startDate=20261101&endDate=20261129`, one
record per day. The range is limited to 31 days; a longer one answers 400.
