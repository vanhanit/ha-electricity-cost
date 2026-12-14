"""The day the site's detail sensor shows, quarter by quarter."""

from __future__ import annotations

from datetime import date

from homeassistant.components.date import DateEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import dt as dt_util

from .coordinator import SiteCoordinator
from .sensor import SiteEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the day picker of a site."""
    async_add_entities([SelectedDayEntity(entry.runtime_data)])


class SelectedDayEntity(SiteEntity, DateEntity, RestoreEntity):
    """Pick a day; ``Vald dag`` then shows its 96 quarters.

    The pick is kept over restarts. Today is the default.
    """

    _attr_translation_key = "selected_day"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: SiteCoordinator) -> None:
        """Create for a site."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_selected_day"

    async def async_added_to_hass(self) -> None:
        """Restore the last pick."""
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state not in ("unknown", "unavailable"):
            try:
                day = date.fromisoformat(last.state)
            except ValueError:
                return
            if day != dt_util.now().date():
                await self.coordinator.async_select_day(day)

    @property
    def native_value(self) -> date:
        """The day shown."""
        return self.coordinator.shown_day

    async def async_set_value(self, value: date) -> None:
        """Show another day. Today follows the clock from then on."""
        today = dt_util.now().date()
        await self.coordinator.async_select_day(None if value == today else value)
