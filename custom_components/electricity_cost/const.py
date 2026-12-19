"""Constants of the Electricity Cost Tracker."""

from __future__ import annotations

from datetime import date
from typing import Final

DOMAIN: Final = "electricity_cost"

# Site (config entry data)
CONF_SITE_NAME: Final = "site_name"
CONF_AREA: Final = "area"
CONF_GRID_IMPORT: Final = "grid_import"
CONF_GRID_EXPORT: Final = "grid_export"
CONF_SOLAR: Final = "solar"
CONF_BATTERY_CHARGE: Final = "battery_charge"
CONF_BATTERY_DISCHARGE: Final = "battery_discharge"
CONF_BATTERY_ENERGY: Final = "battery_energy"
CONF_DEVICES: Final = "devices"
CONF_SOLAR_VALUATION: Final = "solar_valuation"
CONF_ENTSOE_TOKEN: Final = "entsoe_token"
CONF_HISTORY_START: Final = "history_start"

AREAS: Final = ["FI", "SE1", "SE2", "SE3", "SE4", "EE"]
DEFAULT_AREA: Final = "FI"

# Subentry types and their fields
SUBENTRY_SUPPLY: Final = "supply_contract"
SUBENTRY_GRID: Final = "grid_tariff"
SUBENTRY_SALE: Final = "sale_contract"
SUBENTRY_TAX: Final = "electricity_tax"
SUBENTRY_VAT: Final = "vat_rate"
SUBENTRY_INVESTMENT: Final = "investment"

CONF_VALID_FROM: Final = "valid_from"
CONF_VALID_UNTIL: Final = "valid_until"
CONF_COMPANY: Final = "company"
CONF_PRODUCT: Final = "product"
CONF_PRICING: Final = "pricing"
CONF_MARGIN: Final = "margin"
CONF_FIXED_PRICE: Final = "fixed_price"
CONF_MONTHLY_FEE: Final = "monthly_fee"
CONF_TRANSFER: Final = "transfer"
CONF_PRODUCTION_TRANSFER: Final = "production_transfer"
CONF_TAX: Final = "tax"
CONF_VAT_PERCENT: Final = "vat_percent"
CONF_PRICES_INCLUDE_VAT: Final = "prices_include_vat"
CONF_NAME: Final = "name"
CONF_AMOUNT: Final = "amount"
CONF_CATEGORY: Final = "category"
CONF_NOTE: Final = "note"

# Finnish defaults, seeded when a site is created; editable afterwards.
# VAT on electricity in Finland.
DEFAULT_VAT_FI: Final = [
    (date(2013, 1, 1), 24.0),
    (date(2022, 12, 1), 10.0),
    (date(2023, 5, 1), 24.0),
    (date(2024, 9, 1), 25.5),
]
# Electricity tax class I incl. security of supply fee, EUR/kWh excl. VAT
# (2.24 + 0.013 c/kWh; 2.82752 c/kWh incl. 25.5 % VAT on 2026 invoices).
DEFAULT_TAX_FI: Final = [
    (date(2015, 1, 1), 0.02253),
]

STORAGE_VERSION: Final = 1
SPOT_STORAGE_KEY: Final = "electricity_cost.spot_prices"
FORECAST_STORAGE_KEY: Final = "electricity_cost.forecast_locked"
STATISTICS_SOURCE: Final = DOMAIN

SERVICE_RECALCULATE: Final = "recalculate"
SERVICE_GET_SUMMARY: Final = "get_summary"
SERVICE_GET_PRICES: Final = "get_prices"
SERVICE_BACKFILL_FORECAST: Final = "backfill_forecast"
SERVICE_BACKFILL_PRICES: Final = "backfill_prices"
