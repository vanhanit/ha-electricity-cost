# Changelog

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
