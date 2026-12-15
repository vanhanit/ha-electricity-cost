"""Diagnostics: settings, price periods and ledger state (token redacted)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import CONF_ENTSOE_TOKEN

TO_REDACT = {CONF_ENTSOE_TOKEN}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return what helps to understand a wrong price or a gap."""
    coordinator = entry.runtime_data
    ledger = coordinator.ledger
    prices = coordinator.prices
    db = ledger.db
    return {
        "data": async_redact_data(dict(entry.data), TO_REDACT),
        "options": async_redact_data(dict(entry.options), TO_REDACT),
        "subentries": [
            {"type": sub.subentry_type, "title": sub.title, "data": dict(sub.data)}
            for sub in entry.subentries.values()
        ],
        "ledger": {
            "first_interval": str(await hass.async_add_executor_job(db.first_start)),
            "last_interval": str(await hass.async_add_executor_job(db.last_start)),
            "waiting_for_price": str(ledger.waiting_for_price),
            "behind": ledger.behind,
        },
        "prices": {
            "area": prices.area,
            "first_price": str(prices.store.first(prices.area)),
            "last_error": prices.last_error,
            "last_success": str(prices.last_success),
            "next_fetch": str(prices.next_fetch),
            "forecast_source": prices.forecaster.name if prices.forecaster else None,
            "forecast_updated": str(prices.forecast_updated),
            "forecast_error": prices.forecast_error,
            "forecast_hours": len(prices.forecast()),
            "forecast_quality": prices.forecast_quality(),
        },
    }
