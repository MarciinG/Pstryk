"""Przycisk ręcznego odświeżenia cen."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import PstrykConfigEntry
from .entity import PstrykEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PstrykConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Dodanie przycisku."""
    async_add_entities([PstrykRefreshButton(entry.runtime_data)])


class PstrykRefreshButton(PstrykEntity, ButtonEntity):
    """Pobiera ceny od razu (jeśli pozwala limit 3 zapytań/h)."""

    _attr_icon = "mdi:refresh"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "refresh_prices")
        self.entity_id = "button.pstryk_refresh_prices"

    async def async_press(self) -> None:
        await self.coordinator.async_refresh_prices()
