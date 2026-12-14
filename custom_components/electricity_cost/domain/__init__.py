"""Cost model of Electricity Cost Tracker.

Plain Python without Home Assistant imports: prices, contracts with validity
periods, 15-minute intervals, cost per interval, battery cost, solar use and
payback. Everything here can be unit tested on its own.

Units used throughout:
- energy in kWh, power is never used here
- money in EUR
- prices in EUR/kWh, excluding VAT unless a name says ``incl_vat``
- times are timezone-aware ``datetime`` objects in UTC
"""
