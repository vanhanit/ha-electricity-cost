# Changelog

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
