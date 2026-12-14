"""Set up sites and their price periods in the UI.

A site is a config entry. Its contracts, grid tariffs, taxes, VAT rates and
investments are subentries, so each can be added, changed or removed on its
own, and the history follows them.
"""

from __future__ import annotations

from datetime import date
from typing import Any, ClassVar, Literal

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryData,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    DateSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
import voluptuous as vol

from .const import (
    AREAS,
    CONF_AMOUNT,
    CONF_AREA,
    CONF_BATTERY_CHARGE,
    CONF_BATTERY_DISCHARGE,
    CONF_BATTERY_ENERGY,
    CONF_CATEGORY,
    CONF_COMPANY,
    CONF_DEVICES,
    CONF_ENTSOE_TOKEN,
    CONF_FIXED_PRICE,
    CONF_GRID_EXPORT,
    CONF_GRID_IMPORT,
    CONF_HISTORY_START,
    CONF_MARGIN,
    CONF_MONTHLY_FEE,
    CONF_NAME,
    CONF_NOTE,
    CONF_PRICES_INCLUDE_VAT,
    CONF_PRICING,
    CONF_PRODUCT,
    CONF_PRODUCTION_TRANSFER,
    CONF_SITE_NAME,
    CONF_SOLAR,
    CONF_SOLAR_VALUATION,
    CONF_TAX,
    CONF_TRANSFER,
    CONF_VALID_FROM,
    CONF_VALID_UNTIL,
    CONF_VAT_PERCENT,
    DEFAULT_AREA,
    DEFAULT_TAX_FI,
    DEFAULT_VAT_FI,
    DOMAIN,
    SUBENTRY_GRID,
    SUBENTRY_INVESTMENT,
    SUBENTRY_SALE,
    SUBENTRY_SUPPLY,
    SUBENTRY_TAX,
    SUBENTRY_VAT,
)
from .domain.ledger import SolarValuation
from .domain.tariffs import Pricing

ENERGY_SENSOR = EntitySelector(
    EntitySelectorConfig(domain="sensor", device_class=SensorDeviceClass.ENERGY)
)
ENERGY_SENSORS = EntitySelector(
    EntitySelectorConfig(
        domain="sensor", device_class=SensorDeviceClass.ENERGY, multiple=True
    )
)
PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


def _number(step: float | Literal["any"], unit: str) -> NumberSelector:
    return NumberSelector(
        NumberSelectorConfig(
            min=-1000,
            max=100000,
            step=step,
            mode=NumberSelectorMode.BOX,
            unit_of_measurement=unit,
        )
    )


CENTS = _number("any", "c/kWh")
EUR_MONTH = _number(0.01, "€/mån")


def _select(options: list[str], key: str) -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(
            options=options, translation_key=key, mode=SelectSelectorMode.DROPDOWN
        )
    )


def _optional(key: str, defaults: dict[str, Any]) -> vol.Optional:
    """Make an optional field that shows its current value (if any)."""
    if defaults.get(key) not in (None, ""):
        return vol.Optional(key, description={"suggested_value": defaults[key]})
    return vol.Optional(key)


def _clean(data: dict[str, Any]) -> dict[str, Any]:
    """Drop empty optional values; store dates as text."""
    return {
        key: value.isoformat() if isinstance(value, date) else value
        for key, value in data.items()
        if value not in (None, "", [])
    }


def default_subentries() -> list[ConfigSubentryData]:
    """Finnish VAT and electricity tax history, editable later."""
    vat = [
        ConfigSubentryData(
            subentry_type=SUBENTRY_VAT,
            title=f"{percent:g} % ({start.isoformat()})",
            unique_id=None,
            data={CONF_VALID_FROM: start.isoformat(), CONF_VAT_PERCENT: percent},
        )
        for start, percent in DEFAULT_VAT_FI
    ]
    tax = [
        ConfigSubentryData(
            subentry_type=SUBENTRY_TAX,
            title=f"{eur * 100:g} c/kWh ({start.isoformat()})",
            unique_id=None,
            data={
                CONF_VALID_FROM: start.isoformat(),
                CONF_TAX: round(eur * 100, 4),
                CONF_PRICES_INCLUDE_VAT: False,
                CONF_NAME: "Elskatt klass I",
            },
        )
        for start, eur in DEFAULT_TAX_FI
    ]
    return vat + tax


class ElectricityCostConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add a site."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Name the site and pick its grid meter."""
        errors: dict[str, str] = {}
        if user_input is not None:
            await self.async_set_unique_id(user_input[CONF_GRID_IMPORT])
            self._abort_if_unique_id_configured()
            data = _clean(user_input)
            data[CONF_AREA] = str(data.get(CONF_AREA, DEFAULT_AREA)).upper()
            subentries = (
                default_subentries()
                if data.get(CONF_AREA, DEFAULT_AREA) == "FI"
                else []
            )
            return self.async_create_entry(
                title=data[CONF_SITE_NAME], data=data, subentries=subentries
            )
        schema = vol.Schema(
            {
                vol.Required(CONF_SITE_NAME): TextSelector(),
                vol.Required(CONF_AREA, default=DEFAULT_AREA.lower()): _select(
                    [area.lower() for area in AREAS], "area"
                ),
                vol.Required(CONF_GRID_IMPORT): ENERGY_SENSOR,
                vol.Optional(CONF_GRID_EXPORT): ENERGY_SENSOR,
                vol.Optional(CONF_HISTORY_START): DateSelector(),
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Meters, devices and history source."""
        return ElectricityCostOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Kinds of price periods a site can have."""
        return {
            SUBENTRY_SUPPLY: SupplyContractFlow,
            SUBENTRY_GRID: GridTariffFlow,
            SUBENTRY_SALE: SaleContractFlow,
            SUBENTRY_TAX: TaxFlow,
            SUBENTRY_VAT: VatFlow,
            SUBENTRY_INVESTMENT: InvestmentFlow,
        }


class ElectricityCostOptionsFlow(OptionsFlow):
    """Change a site's meters, devices and history settings."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the settings."""
        if user_input is not None:
            return self.async_create_entry(data=_clean(user_input))
        current = {**self.config_entry.data, **self.config_entry.options}
        schema = vol.Schema(
            {
                _optional(CONF_GRID_EXPORT, current): ENERGY_SENSOR,
                _optional(CONF_SOLAR, current): ENERGY_SENSOR,
                _optional(CONF_BATTERY_CHARGE, current): ENERGY_SENSOR,
                _optional(CONF_BATTERY_DISCHARGE, current): ENERGY_SENSOR,
                _optional(CONF_BATTERY_ENERGY, current): ENERGY_SENSOR,
                _optional(CONF_DEVICES, current): ENERGY_SENSORS,
                vol.Required(
                    CONF_SOLAR_VALUATION,
                    default=current.get(CONF_SOLAR_VALUATION, SolarValuation.FREE),
                ): _select([v.value for v in SolarValuation], "solar_valuation"),
                _optional(CONF_HISTORY_START, current): DateSelector(),
                _optional(CONF_ENTSOE_TOKEN, current): PASSWORD,
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)


class PeriodFlow(ConfigSubentryFlow):
    """Add or change one dated item; subclasses give the fields and title."""

    fields: ClassVar[list[tuple[str, bool, Any]]]
    """(key, required, selector) after the validity dates."""
    dated_until: ClassVar[bool] = True

    def title(self, data: dict[str, Any]) -> str:
        """Title shown in the list of subentries."""
        return str(data[CONF_VALID_FROM])

    def _schema(self, defaults: dict[str, Any]) -> vol.Schema:
        schema: dict[Any, Any] = {
            vol.Required(
                CONF_VALID_FROM, default=defaults.get(CONF_VALID_FROM, vol.UNDEFINED)
            ): DateSelector()
        }
        if self.dated_until:
            schema[_optional(CONF_VALID_UNTIL, defaults)] = DateSelector()
        for key, required, selector in self.fields:
            if required:
                schema[vol.Required(key, default=defaults.get(key, vol.UNDEFINED))] = (
                    selector
                )
            else:
                schema[_optional(key, defaults)] = selector
        return vol.Schema(schema)

    def _validate(
        self, data: dict[str, Any], editing: str | None = None
    ) -> dict[str, str]:
        until = data.get(CONF_VALID_UNTIL)
        if until and str(until) <= str(data[CONF_VALID_FROM]):
            return {CONF_VALID_UNTIL: "until_before_from"}
        if self.dated_until:
            kind = self.handler[1]
            for subentry_id, other in self._get_entry().subentries.items():
                if (
                    subentry_id != editing
                    and other.subentry_type == kind
                    and other.data.get(CONF_VALID_FROM) == data[CONF_VALID_FROM]
                ):
                    return {CONF_VALID_FROM: "duplicate_start"}
        return {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Add an item."""
        errors: dict[str, str] = {}
        if user_input is not None:
            data = _clean(user_input)
            errors = self._validate(data)
            if not errors:
                return self.async_create_entry(title=self.title(data), data=data)
        return self.async_show_form(
            step_id="user", data_schema=self._schema(user_input or {}), errors=errors
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Change an item."""
        subentry = self._get_reconfigure_subentry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = _clean(user_input)
            errors = self._validate(data, editing=subentry.subentry_id)
            if not errors:
                return self.async_update_and_abort(
                    self._get_entry(), subentry, title=self.title(data), data=data
                )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self._schema(user_input or dict(subentry.data)),
            errors=errors,
        )


VAT_INCLUDED = (CONF_PRICES_INCLUDE_VAT, True, BooleanSelector())
NOTE = (CONF_NOTE, False, TextSelector(TextSelectorConfig(multiline=True)))
PRICING = (CONF_PRICING, True, _select([p.value for p in Pricing], "pricing"))


class SupplyContractFlow(PeriodFlow):
    """Electricity supplier and its prices."""

    fields: ClassVar = [
        (CONF_COMPANY, True, TextSelector()),
        PRICING,
        (CONF_MARGIN, False, CENTS),
        (CONF_FIXED_PRICE, False, CENTS),
        (CONF_MONTHLY_FEE, False, EUR_MONTH),
        VAT_INCLUDED,
        NOTE,
    ]

    def title(self, data: dict[str, Any]) -> str:
        """E.g. 'Supplier (2026-12-15)'."""
        return f"{data[CONF_COMPANY]} ({data[CONF_VALID_FROM]})"


class GridTariffFlow(PeriodFlow):
    """Grid operator's transfer prices."""

    fields: ClassVar = [
        (CONF_COMPANY, True, TextSelector()),
        (CONF_PRODUCT, False, TextSelector()),
        (CONF_TRANSFER, True, CENTS),
        (CONF_MONTHLY_FEE, True, EUR_MONTH),
        (CONF_PRODUCTION_TRANSFER, False, CENTS),
        VAT_INCLUDED,
        NOTE,
    ]

    def title(self, data: dict[str, Any]) -> str:
        """E.g. 'Vasa Elnät Allmän el (2026-04-01)'."""
        product = f" {data[CONF_PRODUCT]}" if data.get(CONF_PRODUCT) else ""
        return f"{data[CONF_COMPANY]}{product} ({data[CONF_VALID_FROM]})"


class SaleContractFlow(SupplyContractFlow):
    """Who buys your surplus energy, and for how much."""


class TaxFlow(PeriodFlow):
    """Electricity tax."""

    fields: ClassVar = [
        (CONF_TAX, True, CENTS),
        (CONF_NAME, False, TextSelector()),
        VAT_INCLUDED,
    ]

    def title(self, data: dict[str, Any]) -> str:
        """E.g. '2.325 c/kWh (2026-01-01)'."""
        return f"{data[CONF_TAX]:g} c/kWh ({data[CONF_VALID_FROM]})"


class VatFlow(PeriodFlow):
    """VAT rate."""

    fields: ClassVar = [
        (CONF_VAT_PERCENT, True, _number(0.1, "%")),
    ]

    def title(self, data: dict[str, Any]) -> str:
        """E.g. '25.5 % (2024-09-01)'."""
        return f"{data[CONF_VAT_PERCENT]:g} % ({data[CONF_VALID_FROM]})"


class InvestmentFlow(PeriodFlow):
    """Something bought that should pay itself back."""

    dated_until = False
    fields: ClassVar = [
        (CONF_NAME, True, TextSelector()),
        (CONF_AMOUNT, True, _number(0.01, "€")),
        (
            CONF_CATEGORY,
            True,
            _select(
                ["solar", "battery", "inverter", "installation", "other"], "category"
            ),
        ),
        NOTE,
    ]

    def title(self, data: dict[str, Any]) -> str:
        """E.g. 'Battery 4000 € (2027-06-01)'."""
        return f"{data[CONF_NAME]} {data[CONF_AMOUNT]:g} € ({data[CONF_VALID_FROM]})"
