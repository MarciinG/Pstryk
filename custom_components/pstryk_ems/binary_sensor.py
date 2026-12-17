"""Czujniki binarne: tanio / drogo / ładuj z sieci / zasilaj z magazynu."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import PstrykConfigEntry
from .coordinator import PstrykData
from .entity import PstrykEntity
from .planner import Mode, classify


def _labels(d: PstrykData) -> tuple[bool, bool]:
    cur = d.plan.current
    if cur is None:
        return False, False
    return classify(
        cur, d.plan_config, d.plan.cheap_threshold, d.plan.expensive_threshold
    )


@dataclass(frozen=True, kw_only=True)
class PstrykBinaryDescription(BinarySensorEntityDescription):
    """Opis czujnika binarnego."""

    value_fn: Callable[[PstrykData], bool]
    available_fn: Callable[[PstrykData], bool] | None = None


BINARY_SENSORS: tuple[PstrykBinaryDescription, ...] = (
    PstrykBinaryDescription(
        key="cheap_now", icon="mdi:cash-minus", value_fn=lambda d: _labels(d)[0]
    ),
    PstrykBinaryDescription(
        key="expensive_now", icon="mdi:cash-plus", value_fn=lambda d: _labels(d)[1]
    ),
    PstrykBinaryDescription(
        key="charge_from_grid",
        icon="mdi:battery-charging-high",
        value_fn=lambda d: d.plan.mode == Mode.CHARGE,
    ),
    PstrykBinaryDescription(
        key="use_battery",
        icon="mdi:home-battery-outline",
        value_fn=lambda d: d.plan.mode == Mode.BATTERY,
    ),
    PstrykBinaryDescription(
        key="pv_surplus",
        icon="mdi:solar-power",
        value_fn=lambda d: d.surplus,
    ),
    PstrykBinaryDescription(
        key="grid_outage",
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_fn=lambda d: bool(d.outage),
        available_fn=lambda d: d.outage is not None,
    ),
    PstrykBinaryDescription(
        key="storm_reserve",
        icon="mdi:weather-lightning",
        value_fn=lambda d: d.storm_active,
    ),
    PstrykBinaryDescription(
        key="deposit_covers_bills",
        icon="mdi:safe-square-outline",
        value_fn=lambda d: bool(d.deposit and d.deposit.covers),
    ),
    PstrykBinaryDescription(
        key="distribution_offpeak",
        icon="mdi:transmission-tower-export",
        value_fn=lambda d: d.offpeak,
    ),
    PstrykBinaryDescription(
        key="tomorrow_available",
        icon="mdi:calendar-check",
        value_fn=lambda d: bool(d.slots_for_day(1)),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PstrykConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Dodanie czujników binarnych."""
    coordinator = entry.runtime_data
    async_add_entities(PstrykBinarySensor(coordinator, d) for d in BINARY_SENSORS)


class PstrykBinarySensor(PstrykEntity, BinarySensorEntity):
    """Czujnik binarny integracji Pstryk."""

    entity_description: PstrykBinaryDescription

    def __init__(self, coordinator, description: PstrykBinaryDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description
        # Stałe identyfikatory niezależne od języka interfejsu
        self.entity_id = f"binary_sensor.pstryk_{description.key}"

    @property
    def available(self) -> bool:
        fn = self.entity_description.available_fn
        return super().available and (fn is None or fn(self.coordinator.data))

    @property
    def is_on(self) -> bool:
        return self.entity_description.value_fn(self.coordinator.data)
