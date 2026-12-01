"""Przełącznik automatycznego sterowania magazynem (używany przez blueprint)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import PstrykConfigEntry
from .entity import PstrykEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PstrykConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Dodanie przełącznika."""
    async_add_entities([PstrykAutoControlSwitch(entry.runtime_data)])


class PstrykAutoControlSwitch(PstrykEntity, SwitchEntity, RestoreEntity):
    """Włącza/wyłącza wykonywanie trybu przez automatyzację (blueprint)."""

    _attr_icon = "mdi:robot"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "automatic_control")
        self.entity_id = "switch.pstryk_automatic_control"
        self._attr_is_on = True

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_state()) is not None:
            self._attr_is_on = last.state != "off"

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._attr_is_on = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._attr_is_on = False
        self.async_write_ha_state()
