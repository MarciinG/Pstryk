"""Czujniki: ceny energii i zalecany tryb pracy magazynu."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import PstrykConfigEntry
from .const import PRICE_UNIT
from .coordinator import PstrykData
from .entity import PstrykEntity
from .planner import Mode, PriceSlot


def _iso(slot: PriceSlot) -> str:
    return dt_util.as_local(slot.start).isoformat()


def _price_list(slots: list[PriceSlot], attr: str = "buy") -> list[dict[str, Any]]:
    return [
        {
            "start": _iso(s),
            "end": dt_util.as_local(s.end).isoformat(),
            "price": getattr(s, attr),
            "is_cheap": s.is_cheap,
            "is_expensive": s.is_expensive,
        }
        for s in slots
        if getattr(s, attr) is not None
    ]


def _current(d: PstrykData) -> PriceSlot | None:
    return d.slot_at(dt_util.utcnow())


def _next(d: PstrykData) -> PriceSlot | None:
    cur = _current(d)
    if cur is None:
        return None
    return d.slot_at(cur.end)


def _today_buy(d: PstrykData) -> list[float]:
    return [s.buy for s in d.slots_for_day(0) if s.buy is not None]


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 4)


@dataclass(frozen=True, kw_only=True)
class PstrykSensorDescription(SensorEntityDescription):
    """Opis czujnika."""

    value_fn: Callable[[PstrykData], Any]
    attrs_fn: Callable[[PstrykData], dict[str, Any]] | None = None


def _buy_attrs(d: PstrykData) -> dict[str, Any]:
    nxt = _next(d)
    today = _today_buy(d)
    return {
        "next_price": _round(nxt.buy) if nxt else None,
        "today_min": _round(min(today)) if today else None,
        "today_max": _round(max(today)) if today else None,
        "today_avg": _round(sum(today) / len(today)) if today else None,
        "tomorrow_available": bool(d.slots_for_day(1)),
        "today": _price_list(d.slots_for_day(0)),
        "tomorrow": _price_list(d.slots_for_day(1)),
        "last_fetch": d.last_fetch.isoformat() if d.last_fetch else None,
    }


def _sell_attrs(d: PstrykData) -> dict[str, Any]:
    return {
        "today": _price_list(d.slots_for_day(0), "sell"),
        "tomorrow": _price_list(d.slots_for_day(1), "sell"),
    }


def _mode_attrs(d: PstrykData) -> dict[str, Any]:
    p = d.plan
    nc, nd = p.next_charge, p.next_discharge
    return {
        "reason": p.reason,
        "battery_soc": d.soc,
        "pv_power_kw": None if d.pv.power_kw is None else round(d.pv.power_kw, 1),
        "pv_producing": d.pv.producing,
        "pv_to_battery_kwh": round(p.pv_to_battery_kwh, 1),
        "pv_overflow_kwh": round(p.pv_overflow_kwh, 1),
        "current_price": _round(p.current.buy) if p.current else None,
        "cheap_threshold": _round(p.cheap_threshold),
        "expensive_threshold": _round(p.expensive_threshold),
        "avoided_price": _round(p.target_price),
        "next_charge_start": _iso(nc) if nc else None,
        "next_discharge_start": _iso(nd) if nd else None,
        "charge_hours": [_iso(s) for s in sorted(p.charge_slots, key=lambda s: s.start)],
        "discharge_hours": [
            _iso(s) for s in sorted(p.discharge_slots, key=lambda s: s.start)
        ],
        "schedule": [
            {"start": _iso(s), "price": _round(s.buy), "mode": m.value}
            for s, m in p.schedule
        ],
    }


def _price_sensor(key: str, **kwargs: Any) -> PstrykSensorDescription:
    return PstrykSensorDescription(
        key=key,
        native_unit_of_measurement=PRICE_UNIT,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        icon="mdi:cash",
        **kwargs,
    )


SENSORS: tuple[PstrykSensorDescription, ...] = (
    _price_sensor(
        "buy_price",
        value_fn=lambda d: _round(c.buy) if (c := _current(d)) else None,
        attrs_fn=_buy_attrs,
    ),
    _price_sensor(
        "sell_price",
        value_fn=lambda d: _round(c.sell) if (c := _current(d)) else None,
        attrs_fn=_sell_attrs,
    ),
    _price_sensor(
        "next_buy_price",
        value_fn=lambda d: _round(n.buy) if (n := _next(d)) else None,
    ),
    _price_sensor(
        "today_min_price",
        value_fn=lambda d: _round(min(t)) if (t := _today_buy(d)) else None,
    ),
    _price_sensor(
        "today_max_price",
        value_fn=lambda d: _round(max(t)) if (t := _today_buy(d)) else None,
    ),
    _price_sensor(
        "today_avg_price",
        value_fn=lambda d: _round(sum(t) / len(t)) if (t := _today_buy(d)) else None,
    ),
    PstrykSensorDescription(
        key="battery_mode",
        device_class=SensorDeviceClass.ENUM,
        options=[m.value for m in Mode],
        icon="mdi:home-battery",
        value_fn=lambda d: d.plan.mode.value,
        attrs_fn=_mode_attrs,
    ),
    PstrykSensorDescription(
        key="next_charge",
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:battery-charging",
        value_fn=lambda d: n.start if (n := d.plan.next_charge) else None,
    ),
    PstrykSensorDescription(
        key="next_discharge",
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:battery-arrow-down",
        value_fn=lambda d: n.start if (n := d.plan.next_discharge) else None,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PstrykConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Dodanie czujników."""
    coordinator = entry.runtime_data
    async_add_entities(PstrykSensor(coordinator, desc) for desc in SENSORS)


class PstrykSensor(PstrykEntity, SensorEntity):
    """Czujnik integracji Pstryk."""

    entity_description: PstrykSensorDescription
    # Duże listy nie trafiają do bazy historii (recorder)
    _unrecorded_attributes = frozenset(
        {"today", "tomorrow", "schedule", "charge_hours", "discharge_hours"}
    )

    def __init__(self, coordinator, description: PstrykSensorDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description
        # Stałe identyfikatory niezależne od języka interfejsu
        self.entity_id = f"sensor.pstryk_{description.key}"

    @property
    def native_value(self) -> Any:
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(self.coordinator.data)

