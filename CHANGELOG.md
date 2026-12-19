# Changelog

## 0.9.1

- New action `backfill_forecast`: fills in locked predictions for past
  hours from the forecast model's git history, using for each hour the run
  published just before its day-ahead auction closed.

## 0.9.0

- The prediction is fetched every half hour instead of every three hours,
  so the nearest hours follow the model's newest run.
- `forecast_earlier` is now locked: each hour keeps the last prediction
  fetched before its price was published, with `predicted_at`, instead of
  the model's later rework of past hours. Locked predictions are stored
  for 62 days, and the forecast error in diagnostics is measured on them.

## 0.8.2

- `get_summary` gives the spot price per device (`devices_spot`) and for
  the untracked rest (`untracked_spot`): the device's consumption-weighted
  spot price and the day-weighted average for the same days.
- The card's list in energy mode shows each area's, device's and part's
  spot price against that average, green below and red above.

## 0.8.1

- `get_summary` gives `market_spot_price_day_weighted`: the average spot
  price of each day weighted by that day's import. Over a week, month or
  year the plain average flatters the market, because most energy is used
  in winter when every hour is dear; the day-weighted average leaves only
  the timing within the day.
- The card compares your spot price with the day-weighted average and
  shows the plain average beside it.

## 0.8.0

- The card has an energy mode (`mode: energy`): energy and cost of a day,
  week, month or year per area, device and part, with tiles for the
  energy, cost, average price and spot price, and a comparison of your
  spot price against the average of the same hours.
- `chart: both` shows the rings and the flow side by side on a wide card.
- `get_summary` also gives `market_spot_price`: the plain average spot
  price of the period's intervals, to compare with the consumption-weighted
  `average_spot_price`.

## 0.7.0

- New price attribute `forecast_earlier`: the prediction for the hours
  from today's midnight that are now published, to compare the forecast
  with the real price.

## 0.6.1

- The card is again also added to the page itself, with the same URL as
  its dashboard resource, so it loads at start in the companion app and
  in every resource mode.

## 0.6.0

- The card can show a flow (`chart: sankey`) from the meter through areas
  and devices to their parts.
- A list of areas, devices and parts with power, share and a bar replaces
  the legend (`list: true`). Areas fold; tapping a device opens its
  history.
- The card is added as a dashboard resource instead of only to the page,
  so an open app or browser finds it after an update without a full
  reload. The resource is removed with the last site.

## 0.5.0

- New dashboard card, `custom:electricity-sunburst-card`: the power used
  right now as rings per area, device and part, with each sum outside its
  parts (or inside, as a classic sunburst). The devices and how they nest
  come from the energy dashboard settings. The integration loads the card
  on every dashboard by itself.

## 0.4.0

- Price forecast for the FI area: the price sensors get a `forecast`
  attribute with predicted prices for about a week after the published
  ones, priced with the site's own margin, transfer, tax and VAT. The
  prediction comes from the open Nordpool Predict FI model and is fetched
  every three hours. `get_prices` returns it with `forecast: true`.
  Diagnostics show how far the prediction was off on published hours.

## 0.3.1

- Fix: costs and energy of today, the month and the year no longer drop to
  zero for a few minutes after a price period, meter or device is changed.
  History is priced again in the background a week at a time, and each week
  is swapped in one transaction, so the old totals stay visible until the
  new ones are ready. Statistics are written once when the recalculation is
  done.
- A recalculation interrupted by a restart or reload is resumed.
- Fix: pricing got stuck when a whole week had no meter readings, e.g.
  when the history start is earlier than the meter's first statistics or a
  meter was offline for a week. Such weeks are now stepped over.
- Fix: energy measured around a meter outage was lost. When a meter comes
  back, its first reading holds the energy of the whole gap, but a quarter
  without all three 5-minute rows was dropped and the hour's total ignored.
  Every hour now adds up to its hourly statistics; the part the complete
  quarters do not explain goes to the others, where the 5-minute rows put it.
- The last two hours are priced again on every run, so they are corrected
  once the hourly statistics arrive. Run *Recalculate* once to correct older
  history.

## 0.3.0

- New sensor *Price now (c/kWh)* with all attributes of the custom Nord
  Pool integration, so it can take over `sensor.nordpool` and keep
  templates, automations and cards working.
- The price sensors also get the Nord Pool day statistics: `current_price`,
  `average`, `min`, `max`, `mean`, `peak`, `off_peak_1`, `off_peak_2`,
  `low_price`, `price_percent_to_average`.
- New date entity *Show day* and sensor *Selected day*: any day of the
  history, quarter by quarter, with the cost of each device.
- Price lists are no longer written to the recorder database.

## 0.2.1

- Fix: new sites no longer get a made-up 2.325 c/kWh electricity tax from
  2026. The tax is still 2.253 c/kWh excl. VAT (2.82752 c/kWh incl. 25.5 %
  VAT). Existing sites: edit or delete the 2026-01-01 tax item.

## 0.2.0

- Old spot prices come from Elering's open API (FI, EE), no key needed.
  ENTSO-E is used instead when a token is set.
- A site fills its price history from its history start by itself.
- Device costs appear on the metered device (Home Assistant 2026.12 way of
  linking entities to another integration's device).
- Changing meters or devices prices the history again.
- Money sensors are rounded to 4 decimals.

## 0.1.0

First version.

- Sites as config entries; supply contracts, grid tariffs, sale contracts,
  electricity tax, VAT rates and investments as subentries with dates.
- Nord Pool day-ahead prices, fetched from 12:45 CET and every 5 minutes
  until tomorrow is known; kept in storage.
- ENTSO-E backfill of old spot prices.
- 15-minute ledger in SQLite with every cost part, solar and battery flows,
  battery cost per kWh, per-device cost and savings.
- Hourly external statistics for graphs, sensors for prices and totals,
  actions for summaries, prices, recalculation and backfill.
- English and Swedish translations.
