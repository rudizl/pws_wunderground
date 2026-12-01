# Weather Underground PWS for Home Assistant

<img src="custom_components/pws_wunderground/brand/icon.png" alt="" width="96" align="right">

A Home Assistant integration for personal weather stations that upload to
[Weather Underground](https://www.wunderground.com/). It reads your station's
observations, its daily summaries and the 5-day forecast for its location,
and works out the current condition from what the station itself measures.

You need a station registered at Weather Underground and the API key that
comes with it. Keys are listed at
<https://www.wunderground.com/member/api-keys>.

Requires Home Assistant 2025.8 or newer.

## What you get

For each station there is one device with:

- a **weather entity** with the station's current values and a daily and a
  twice-daily forecast, with the "feels like" temperature of each period
  (wind chill in the cold, heat index in the heat, worked out from the
  period's temperature, wind and humidity);
- **sensors** for everything the station reports: temperature, dew point,
  heat index, wind chill, humidity, pressure, wind speed, gust and direction,
  rain rate, rain today, solar radiation and UV index;
- sensors the integration works out from the station's history: **rain in
  the last hour**, **in the last 24 hours** and **this month**, the
  **pressure change over 3 hours** and its **tendency** (falling quickly,
  falling, steady, rising, rising quickly);
- today's **highs and lows** and **yesterday's rain** from the station's
  daily summary (the highs of humidity, pressure, solar radiation and UV
  index are there too, off by default);
- **sunrise, sunset and moon phase**, and the forecast for the running
  12-hour period (summary, temperature, rain chance and amount);
- a **Station offline** binary sensor, and a repair issue after an hour of
  silence that clears by itself when the station reports again;
- **Frost tonight** and **Ice risk** binary sensors (see below);
- sensors per forecast day and per 12-hour period. These are off by default
  because the weather entity carries the same forecast. Enable the ones you
  want on the device page.

Entity names follow the language of Home Assistant (English and Bulgarian
ship with the integration). Entity IDs do not: they are built from the
station ID and a fixed English suffix, for example
`sensor.kcasanfr70_temperature`.

## The current condition

The API has no condition for the current observation, only a forecast. A
forecast says "rainy" for a whole evening in which your station has not seen
a drop. So the weather entity decides from the station first:

1. **Rain at the gauge** means rain. Whether it falls as rain, sleet or snow
   follows the wet-bulb temperature, which takes humidity into account: in
   dry air it snows at a few degrees above zero. 7.6 mm/h and more is
   pouring. With thunder in the forecast it is a thunderstorm.
2. **Fog** when the dew point is within 1 °C of the temperature, the air is
   calm and the sun is not getting through.
3. **In daylight the solar radiation** is compared with what a clear sky
   would give at that sun elevation. The ratio tells sunny, partly cloudy
   and cloudy apart. It is the median of the last 20 minutes and has to pass
   a line by a margin before the class changes, so a passing cloud does not
   flip the icon every 5 minutes.
4. Otherwise **the forecast** for the running period, corrected by the
   gauge: a dry gauge turns forecast rain into cloudy.

Radiation sensors read differently (Ecowitt stations derive W/m² from a lux
reading). The integration learns what yours shows on clear days and scales
the ratio by it. That takes a week of data to start. The **Solar sensor
calibration** diagnostic sensor shows the factor.

## Frost and ice

Two binary sensors, from data the integration already has:

- **Frost tonight** is on when the forecast low of the night that is running
  or comes next is 0 °C or below, or 3 °C or below with at most 40% cloud and
  wind up to 15 km/h. Under a clear, calm sky the ground gets colder than the
  air at 2 m, so frost forms above zero. The attributes show the night and
  its forecast.
- **Ice risk** is on when the air at the station is 1 °C or below and there
  is water to freeze. The `reason` attribute says which: precipitation now,
  freezing rain or sleet in the forecast for now, rain from the last 24 hours
  on the ground with the air below zero, or saturated air below zero (hoar
  frost and rime).

They are rules of thumb, not a road weather service: the station does not
measure the ground or the road.

## Installation

With [HACS](https://hacs.xyz/): add
`https://github.com/rudizl/pws_wunderground` as a custom repository of type
Integration, download **Weather Underground PWS** and restart Home Assistant.

By hand: copy `custom_components/pws_wunderground` into the
`custom_components` folder of your configuration and restart.

Then go to **Settings > Devices & services > Add integration**, pick
**Weather Underground PWS** and enter the API key and the station ID (the ID
Weather Underground shows for the station, not the station key).

## Options

| Option | What it does |
| --- | --- |
| Forecast language | Language of the forecast texts and day names. Starts as the one closest to your Home Assistant language. |
| Daily high and low by calendar day | Takes the daily high and low from midnight to midnight instead of 7 am to 7 am. |
| Use a nearby station while this one is silent | Reads the nearest station that passed quality control and reported in the last hour, until yours is back. Off by default. |

To replace the API key, use **Reconfigure** on the integration. If Weather
Underground rejects the key, Home Assistant asks for a new one.

## API calls

A PWS key allows about 1500 calls a day and 30 a minute. One station uses
about 437 a day: the observation every 5 minutes, the daily summary every 15,
the forecast every 30, and yesterday's history and the month's daily history
twice a day each.

With the fallback option on, a silent station costs one extra call every 5
minutes once a nearby station answers (288 a day), because the station that
worked last time is asked first. Until one answers, up to three are asked per
refresh, so a whole day with every station around silent would be about 1300
calls.

## Coming from wundergroundpws

The entity IDs of the station's sensors and the weather entity are the same
as in the `wundergroundpws` integration, so dashboards, automations and
long-term statistics carry over.

The forecast sensors per 12-hour period are numbered by day here: `_0d` is
today, `_0n` tonight, `_1d` tomorrow, up to `_4n`. Recent `wundergroundpws`
releases numbered them by period instead (`_0d`, `_1n`, `_2d` up to `_9n`),
so on an install created with those, `_1n` was tonight and is tomorrow night
here. Check the dashboards and automations that use them.

To move over:

1. Note which forecast sensors you use.
2. Remove the `wundergroundpws` integration and its files.
3. Install this one and add the station with the same ID.
4. Enable the forecast sensors you noted.

What is different: values always come with decimals, the forecast sensors are
off until you enable them, snow in the forecast is in centimetres, and the
forecast language starts from your Home Assistant language. Latitude and
longitude are taken from the station.

## Data updates

| Data | How often |
| --- | --- |
| Current observation | every 5 minutes |
| Daily summary (today's highs and lows, yesterday's rain) | every 15 minutes |
| Forecast | every 30 minutes; after a failed refresh, every 5 minutes, and the last forecast stays in use for an hour |
| Yesterday's history and the month's daily history | after midnight and again after 00:30 (station time); a failed read is tried again an hour later |

The station uploads to Weather Underground on its own schedule, often every
few minutes, so a reading can be up to that much older than the refresh.

## Known limitations

- While your station is silent, its sensors and the weather entity are
  unavailable, the forecast included. The Station offline sensor and the
  sunrise, sunset and forecast sensors stay. With the fallback option on,
  a nearby station fills in, except for rain today, in the last 24 hours and
  this month, which only ever come from your station.
- The API stops answering for a station an hour after its last upload, so
  Station offline turns on about an hour after the station goes quiet.
- The forecast sensors per period are named after the period in the API's
  words ("Tuesday night"), in the forecast language, so their names change
  every day.
- Fog is shown once the air has stayed saturated and calm for 15 minutes.
- The pressure change over 3 hours has the unit `hPa/3h` (`inHg/3h`) and no
  pressure device class, so Home Assistant does not convert it as a pressure.
- The solar sensor calibration needs a week of mostly clear days to start,
  and only learns while the forecast has little cloud.
- Only English and Bulgarian translations ship with the integration.

## Troubleshooting

| What you see | What to check |
| --- | --- |
| "Weather Underground does not accept this API key" when adding the station | The key from your API keys page, not the station key or password. |
| "No recent observation for this station" when adding it | The station ID (case does not matter) and that the station uploaded in the last hour. |
| Home Assistant asks for a new API key | Weather Underground rejected the saved one. Enter a valid key in the notice; the integration resumes by itself. |
| All station sensors unavailable, Station offline on | The station is not uploading. Check its power, network and the Weather Underground dashboard. |
| All sensors unavailable, Station offline off | Home Assistant cannot reach the API. It keeps trying every 5 minutes. |
| Rain in the last 24 hours or this month stays unknown | The station's history could not be read; it is tried again an hour later. |

For more detail, turn on debug logging on the integration's page, or download
its diagnostics there. The API key and the station's position are left out of
the diagnostics.

## Removing the integration

1. Go to **Settings > Devices & services**, open **Weather Underground PWS**
   and delete the station. Its entities, the repair notice and the stored
   solar calibration go with it.
2. If you installed with HACS, remove the integration there; otherwise
   delete `custom_components/pws_wunderground`.
3. Restart Home Assistant.

## Development

```
pip install -r requirements_test.txt
pytest
ruff check . && ruff format --check .
mypy custom_components/pws_wunderground
```

The test fixtures are live API responses captured for one station; see
`tests/fixtures/live/README.md`.

## License

MIT. Weather data is provided by Weather Underground. This project is not
affiliated with Weather Underground or The Weather Company.
