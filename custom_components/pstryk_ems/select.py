"""Ręczny wybór trybu magazynu (nadpisuje plan, z zachowaniem ochrony SoC)."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import PstrykConfigEntry
from .const import OVERRIDE_OPTIONS, OVERRIDE_PLAN
from .entity import PstrykEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PstrykConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Dodanie selektora."""
    async_add_entities([PstrykModeOverrideSelect(entry.runtime_data)])


class PstrykModeOverrideSelect(PstrykEntity, SelectEntity, RestoreEntity):
    """`plan` = tryb wyliczany automatycznie, pozostałe opcje wymuszają tryb."""

    _attr_icon = "mdi:hand-back-right"
    _attr_options = OVERRIDE_OPTIONS

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "mode_override")
        self.entity_id = "select.pstryk_mode_override"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state in OVERRIDE_OPTIONS:
            self.coordinator.async_set_override(last.state)

    @property
    def current_option(self) -> str:
        return self.coordinator.override or OVERRIDE_PLAN

    async def async_select_option(self, option: str) -> None:
        self.coordinator.async_set_override(option)
