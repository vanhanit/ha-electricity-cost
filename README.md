# Electricity Cost Tracker

A Home Assistant integration that works out what your electricity really
costs, every 15 minutes: spot price, the supplier's margin, grid transfer,
electricity tax, VAT and monthly fees, each kept apart. It keeps the
history of your contracts, so changing supplier never rewrites the past,
and it is ready for solar panels and a home battery.

It is made for Finland (Nord Pool area FI, Finnish VAT and electricity tax
are filled in for you) but works for the Swedish areas and Estonia too.

## What you get

- **Correct history.** Every contract, grid tariff, tax and VAT rate has a
  start date. Add a new contract when you change supplier; older months keep
  the old prices. Correct a price and the history is recalculated from that
  date.
- **Reliable spot prices.** Nord Pool publishes tomorrow's prices around
  12:45 CET (13:45 in Finland). The integration asks then, and every five
  minutes until they are there, and then stays quiet until the next day.
  Prices are stored, so a restart or an outage loses nothing.
- **Old prices.** Nord Pool only gives about two months back. Older prices
  for Finland and Estonia come from the open API of Elering, the Estonian
  grid operator, with no key needed; a site fills its history from its
  start date by itself. For other areas, or if you prefer, a free ENTSO-E
  token works too.
- **Price forecast (FI).** After the published prices, the price sensors
  carry predicted prices for about a week, from the open Nordpool Predict FI
  model, with your own margin, transfer, tax and VAT added. Heating and
  charging can be planned days ahead without a separate forecast
  integration.
- **Several sites.** Each site (a house, a garage, a summer cottage) has its
  own meter, contracts and figures.
- **Cost per device.** Pick the devices that have their own energy meter;
  each gets a daily and monthly cost, shown on that device in Home
  Assistant. What is left is reported as *untracked*.
- **Solar and battery.** Solar production is split into what the house
  used, what went into the battery and what was sold. The battery keeps a
  running average price per stored kWh: solar energy is free (or worth its
  lost sale price, if you prefer), grid energy costs what it cost in that
  15-minute interval. Discharges are priced at that average, so you see
  what you really saved or earned.
- **Payback.** Add investments (panels, battery, installation) and follow
  how much the savings have paid back.
- **Graphs.** Hourly statistics for costs and energy, ready for the
  *Statistics graph* card with day, week, month or year bars.

## Installation

1. In HACS, add this repository as a custom repository (type
   *Integration*) and install **Electricity Cost Tracker**.
2. Restart Home Assistant.
3. *Settings → Devices & services → Add integration → Electricity Cost
   Tracker*.

## Setting up a site

The first step asks for:

| Field | Meaning |
|---|---|
| Site name | For example *Hemma*. Used in entity and statistic names. |
| Spot price area | FI, SE1–SE4 or EE. |
| Energy bought from the grid | A cumulative kWh sensor of the main meter. |
| Energy sold to the grid | Optional, if you export. |
| Calculate history from | Optional first day of the ledger. |

Finnish sites start with the VAT history and electricity tax (class I)
filled in. Check them against your bill; they are ordinary entries you can
change.

Then add the price periods with the **⋮ → Add …** buttons on the site:

- **Electricity contract**: supplier, spot + margin or fixed price, monthly
  fee.
- **Grid tariff**: grid operator, product, transfer price, basic fee and,
  if you produce, the production transfer price.
- **Sale contract**: who buys your surplus and their margin.
- **Electricity tax** and **VAT rate**.
- **Investment**: name, date, amount and category.

Prices are entered the way price lists print them: cents per kWh and euros
per month. Tick *Prices include VAT* when they do (consumer price lists
usually do). A period lasts until the next one of the same kind starts, or
until its optional end date.

Example, Vaasan Sähköverkko / Vasa Elnät *Allmän el* 3×25 A from
2026-04-01: transfer 4.83 c/kWh and basic fee 11.51 €/month, both incl.
VAT.

The site's **Configure** button holds the rest: export, solar, battery
meters, the devices to cost, how to value solar energy, and the ENTSO-E
token.

## Entities

Every site gets a device *Electricity <site>* with these sensors:

| Sensor | Unit | Notes |
|---|---|---|
| Spot price | EUR/kWh | Excl. VAT. Attributes `raw_today`, `raw_tomorrow`, `today`, `tomorrow`, `tomorrow_valid`. |
| Spot price incl. VAT | EUR/kWh | |
| Price now | EUR/kWh | Everything incl. VAT; attributes with each part, supplier, grid operator and the same `raw_today`/`raw_tomorrow` lists. |
| Price now (c/kWh) | c/kWh | The same price in cents, with every attribute of the custom Nord Pool integration (see below). |
| Sell price now | EUR/kWh | What an exported kWh earns. |
| Cost today / this month / this year | EUR | Net cost; attributes split it into parts. |
| Average price today / this month / this year | EUR/kWh | Weighted by consumption, fees included. |
| Bought today / this month | kWh | |
| Sales this month, Solar today / this month | EUR, kWh | |
| Battery energy, Battery energy price | kWh, EUR/kWh | Average cost of the stored energy. |
| Savings total, Paid back | EUR, % | Payback attributes: invested, remaining, days left. |
| Last priced interval | timestamp | Diagnostic. |
| Selected day | EUR | Net cost of the day picked with *Show day*; attribute `quarters` lists every 15 minutes (kWh bought, sold and used, cost, price, spot price), `devices` the cost of each device that day. |

And a date entity *Show day* (configuration) that picks the day *Selected
day* shows. Today is the default and follows the clock; the pick survives
restarts. With a date tile and an apexcharts card you can look at any day
in the history, 15 minutes at a time.

### Replacing the custom Nord Pool integration

The price sensors carry the attributes of the popular custom Nord Pool
integration: `raw_today`, `raw_tomorrow`, `today`, `tomorrow`,
`tomorrow_valid`, `current_price`, `average`, `min`, `max`, `mean` (the
median), `peak` (08–20), `off_peak_1` (00–08), `off_peak_2` (20–24),
`low_price` and `price_percent_to_average`. *Price now (c/kWh)* also has
`price_in_cents`, `currency`, `region` and `additional_costs_current_hour`
(EUR/kWh on top of the spot price incl. VAT), and its `start`/`end` values
are datetimes, as in that integration.

To move over: remove the Nord Pool integration's entries, then rename
*Price now (c/kWh)* to the entity ID the old sensor had (for example
`sensor.nordpool`). Templates, automations and cards that read it keep
working, now with your real price: spot, margin, transfer and tax incl. VAT.

The price sensors also have `forecast`: predicted prices for the hours
after the last published one, in the same `start`/`end`/`value` form and
with the same fees and VAT as `raw_today`, plus `forecast_source`.
`forecast_earlier` holds what the newest prediction says about the hours
from today's midnight that are now published, so a chart can draw the
prediction next to the real price. Only the FI area has a forecast;
elsewhere the lists are empty.

The lists of prices are not stored in the recorder database (they are
large and change once a day).

Each costed device gets *Electricity cost today* and *Electricity cost this
month*.

## Statistics for graphs

Hourly external statistics are written per site (Home Assistant's
external statistics are hourly). The 15-minute details stay in the site's
own ledger: see *Selected day* above. They are built from the 5-minute
statistics of your meters as far back as the recorder keeps them, and from
hourly statistics, split evenly, before that.

The ids are, for example:

```
electricity_cost:hemma_net_cost        electricity_cost:hemma_grid_import_kwh
electricity_cost:hemma_energy_cost     electricity_cost:hemma_load_kwh
electricity_cost:hemma_spot_cost       electricity_cost:hemma_solar_kwh
electricity_cost:hemma_margin_cost     electricity_cost:hemma_solar_to_house_kwh
electricity_cost:hemma_transfer_cost   electricity_cost:hemma_solar_to_battery_kwh
electricity_cost:hemma_tax_cost        electricity_cost:hemma_solar_to_grid_kwh
electricity_cost:hemma_fixed_cost      electricity_cost:hemma_battery_to_house_kwh
electricity_cost:hemma_export_revenue  electricity_cost:hemma_untracked_kwh
electricity_cost:hemma_savings         electricity_cost:hemma_device_<sensor>_cost
```

Monthly cost split into parts, as stacked bars:

```yaml
type: statistics-graph
title: Elkostnad per månad
period: month
chart_type: bar
stat_types: [change]
days_to_show: 365
entities:
  - electricity_cost:hemma_spot_cost
  - electricity_cost:hemma_margin_cost
  - electricity_cost:hemma_transfer_cost
  - electricity_cost:hemma_tax_cost
  - electricity_cost:hemma_fixed_cost
```

## Sunburst card

The integration brings a dashboard card that shows the power used right now
per area of a site, the devices in it and the parts of each device: as
rings (sunburst), as a flow from the meter to the parts (sankey), and as a
list with a share bar per row. Tap a device for its history. The
integration adds the card as a dashboard resource by itself (or to the
page, when resources are kept in YAML); there is nothing to add by hand.

```yaml
type: custom:electricity-sunburst-card
title: Hemma
source: sensor.hemma_grid_home_effekt   # the site's meter: the whole circle
areas: [hemma, kok, kontor, vardagsrum] # only devices in these areas
parents: outside                        # sums outside their parts (default)
chart: sunburst                         # sunburst, sankey or none
list: true                              # the list below the chart
```

| Option | Default | |
|:--|:--|:--|
| `source` | – | Power sensor of the whole. What the devices do not explain is shown grey as untracked. Without it, the whole is the sum of the devices. |
| `areas` | all | Area ids. A device belongs to the area of its top parent. |
| `exclude` | – | Power sensors to leave out. |
| `parents` | `outside` | `outside`: areas on the outer ring and the parts inside them, like an onion. `inside`: a classic sunburst with the areas in the middle. |
| `group_by_area` | `true` | `false` puts the devices on the outer ring directly. |
| `chart` | `sunburst` | `sunburst`, `sankey` (a flow from the whole to the parts), `both` (side by side on a wide card) or `none`. |
| `list` | `true` | A list of areas, devices and parts with power, share and a bar. Tap an area to fold it, a device for its history. |
| `min_watts` | `1` | Smaller slices are left out. |

The devices come from the energy dashboard settings: every individual
device that has a power sensor. A device with *Upstream device* set
(`included_in_stat`) is drawn inside that device. When the upstream device
measures more than its parts, the difference is shown as "Övrigt i …".
Point at a slice to see its power and share in the middle; tap it for the
sensor's details.

To show three phases with their sum, make a sum sensor for both power and
energy (for example template helpers), add the sum as a device with its
power sensor, and set the sum as the upstream device of each phase.

### Energy and cost of a period

With `mode: energy` the card shows a day, week, month or year instead of
the power now: tabs pick the period and the arrows step back in time.

```yaml
type: custom:electricity-sunburst-card
mode: energy
site: sensor.el_hemma_kostnad_idag      # any entity of the site
areas: [hemma, kok, kontor, vardagsrum]
period: month                           # the tab that opens first
chart: both
```

- Tiles with the energy, what it cost (with the fixed fees), the average
  price with everything included and your average spot price.
- The rings, flow and list in kWh with the cost of each area, device and
  part. The cost per device comes from the ledger, the energy from the
  statistics of the device's energy sensor. The whole is the site's
  consumption; what the devices do not explain is untracked.
- A column in the list with each area's, device's and part's spot price
  against the average of the same days: which loads already run in cheap
  hours and which could be moved. Hover for both prices.
- *Your spot against the average*: your consumption-weighted spot price
  against the plain average spot price of the same hours, per hour, day
  or month of the period, as bars. Green below the average, red above.
  The table under it compares today, this week, this month and this year,
  so you can see whether moving consumption to cheap hours pays off.

The average is each day's average spot price weighted by your import that
day. A plain average of all hours would make a year look worse than it was:
most energy is used in winter, when every hour is dear, so well-timed use
can be below the average every month and still above the plain average of
the year. The plain average is shown beside it. Prices of the comparison
are spot prices without VAT. `compare: false`
hides the table. Devices are the energy dashboard's individual devices
with an energy sensor (`stat_consumption`); `exclude` takes energy
sensors in this mode. The card asks for new numbers every five minutes.

## Actions

All take `config_entry_id` (the site).

| Action | What it does |
|---|---|
| `electricity_cost.get_summary` | Rows per `quarter`, `hour`, `day`, `week`, `month` or `year` between `start` and `end`, with every cost part, energy, average prices and device costs, plus a total. 15-minute and hourly rows: at most 62 days per call. |
| `electricity_cost.get_prices` | Spot, buy and sell price per 15 minutes; with `forecast: true` also the predicted hours (FI). |
| `electricity_cost.recalculate` | Prices the ledger again from `start`. Price period changes do this by themselves. |
| `electricity_cost.backfill_forecast` | Fills in locked predictions for past hours from the forecast model's history (FI, up to 62 days). Returns hours locked, runs used and hours still missing. |
| `electricity_cost.backfill_prices` | Fetches missing spot prices (Elering, or ENTSO-E when a token is set) and prices the history they make possible. Returns days still missing. |

Example: what did each month of 2026 cost?

```yaml
action: electricity_cost.get_summary
data:
  config_entry_id: 01J...
  start: "2026-01-01"
  end: "2027-01-01"
  period: month
response_variable: months
```

## How the numbers are made

For every 15-minute interval the integration reads the meters from Home
Assistant's statistics (5-minute data for the last ten days, hourly data,
split evenly, before that), then:

1. Splits the energy: solar goes to the house first, then the battery, then
   the grid. Battery charging not covered by solar came from the grid.
   Battery discharge goes to the house first, the rest is exported.
2. Prices the grid energy: spot (from the contract, or fixed), margin,
   transfer, tax, all with the VAT of that day.
3. Spreads the monthly fees evenly over the hours of the month.
4. Updates the battery's average price per kWh.
5. Prices each device's energy at the average price the house paid in that
   interval, whatever the source.
6. Compares with what the whole load would have cost from the grid: the
   difference is the saving from solar and battery.

The ledger is a small SQLite file per site in `config/electricity_cost/`.
Intervals without a spot price wait until it arrives; intervals without
meter data (meter offline) are skipped.

## Price history sources

- **Elering** (default for FI and EE): `https://dashboard.elering.ee/api/nps/price`,
  open, no key, Nord Pool day-ahead prices back to at least 2018.
- **ENTSO-E** (optional, all areas): needs a free token, see below.

## Price forecast

For the FI area the integration reads the prediction of
[Nordpool Predict FI](https://github.com/vividfog/nordpool-predict-fi)
(MIT), an open machine learning model that predicts the Finnish day-ahead
price from wind, weather, nuclear and transmission forecasts about a week
ahead. It is fetched every half hour from
`https://raw.githubusercontent.com/vividfog/nordpool-predict-fi/main/deploy/prediction.json`;
the model is run about five times a day, so the nearest hours always follow
its newest run. The model gives c/kWh incl. 25.5 % VAT; the VAT is taken
off so it can be priced like a real spot price. A prediction never replaces
a published price.

The model keeps reworking hours after the fact, once the real weather is
known, so its own file is no record of what it predicted. The integration
locks each hour instead: an hour keeps the last prediction fetched before
its price was published, with the time it was fetched. These locked
predictions are kept for 62 days in Home Assistant's storage. The price
sensors list them from today's midnight on as `forecast_earlier` (each with
`predicted_at`), and diagnostics show how far they were off from the
published prices. Hours published before the integration fetched a
prediction for them have none.

The model's file is kept in git, one commit per run, so older hours can be
filled in from that history with `electricity_cost.backfill_forecast`
(up to 62 days back). For each hour it takes the run published just before
the day-ahead auction for that hour closed (12:00 CET the day before the
delivery day), which is about what the live lock would have kept. The run
list is read from the unauthenticated GitHub API
(`api.github.com/repos/vividfog/nordpool-predict-fi/commits`, a few
requests) and each run's file from `raw.githubusercontent.com`. Hours that
are already locked are left alone.

## ENTSO-E token

1. Register at [transparency.entsoe.eu](https://transparency.entsoe.eu/).
2. E-mail transparency@entsoe.eu with the subject *Restful API access*
   and your account's e-mail address.
3. When access is granted, generate a token under *My Account Settings*
   and paste it in the site's **Configure** dialog.

## Development

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements_test.txt
ruff format --check . && ruff check . && mypy custom_components && pytest
node --test tests/js/*.test.mjs   # the card
```

The code is split in layers:

- `domain/`: plain Python, no Home Assistant: intervals, dated periods,
  tariffs, energy flows, battery, ledger, summaries, payback. Fully unit
  tested.
- `providers/`: Nord Pool, Elering, ENTSO-E and price forecast clients and the fetch schedule.
- `ledger_db.py`, `spot_prices.py`, `meters.py`: storage and data access.
- `site_ledger.py`, `coordinator.py`: the work, run on a schedule.
- `config_flow.py`, `sensor.py`, `services.py`, `diagnostics.py`: the
  Home Assistant face.
- `frontend/`: the sunburst card, plain JavaScript without a build step,
  and the code that serves it.

## Licence

MIT
