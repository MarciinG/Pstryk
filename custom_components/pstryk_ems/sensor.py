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
from homeassistant.const import EntityCategory, UnitOfEnergy, UnitOfPower
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import PstrykConfigEntry
from .const import PRICE_UNIT
from .coordinator import PstrykData
from .entity import PstrykEntity
from .planner import Mode, PriceSlot, cheapest_window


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


def _components(slot: PriceSlot | None) -> dict[str, Any]:
    if slot is None:
        return {}
    return {
        "price_net": _round(slot.net),
        "tge_price": _round(slot.tge),
        "distribution": _round(slot.dist),
        "service_fee": _round(slot.service),
        "vat": _round(slot.vat),
        "excise": _round(slot.excise),
    }


def _hour_rank(d: PstrykData) -> int | None:
    cur = _current(d)
    if cur is None or cur.buy is None:
        return None
    return 1 + sum(1 for s in d.slots_for_day(0) if s.buy < cur.buy)


def _day_stats(slots: list[PriceSlot]) -> dict[str, Any]:
    if not slots:
        return {"min": None, "max": None, "min_hour": None, "max_hour": None}
    lo = min(slots, key=lambda s: s.buy)
    hi = max(slots, key=lambda s: s.buy)
    return {
        "min": _round(lo.buy),
        "max": _round(hi.buy),
        "min_hour": _iso(lo),
        "max_hour": _iso(hi),
    }


def _avg(slots: list[PriceSlot]) -> float | None:
    vals = [s.buy for s in slots if s.buy is not None]
    return _round(sum(vals) / len(vals)) if vals else None


def _remaining_today(d: PstrykData) -> list[PriceSlot]:
    now = dt_util.utcnow()
    return [s for s in d.slots_for_day(0) if s.end > now]


def _next_change(d: PstrykData) -> PriceSlot | None:
    cur = _current(d)
    if cur is None:
        return None
    for s in d.slots:
        if s.start >= cur.end and s.buy is not None and round(s.buy, 4) != round(cur.buy, 4):
            return s
    return None


def _window(d: PstrykData):
    return cheapest_window(d.slots, dt_util.utcnow(), d.window_hours)


def _buy_attrs(d: PstrykData) -> dict[str, Any]:
    nxt = _next(d)
    today = _today_buy(d)
    return {
        **_components(_current(d)),
        "hour_rank_today": _hour_rank(d),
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
        "planned_mode": d.planned_mode,
        "manual_override": d.override,
        "effective_min_soc": d.effective_min_soc,
        "mode_since": d.mode_since.isoformat() if d.mode_since else None,
        "storm_reserve_active": d.storm_active,
        "grid_outage": d.outage,
        "battery_soc": d.soc,
        "pv_power_kw": None if d.pv.power_kw is None else round(d.pv.power_kw, 1),
        "pv_producing": d.pv.producing,
        "pv_sufficient": d.pv.sufficient,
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
        "strategy": p.strategy,
        "target_soc": None if p.target_soc is None else round(p.target_soc),
        "expected_gain": p.expected_gain,
        "deposit_covers_bills": d.deposit.covers if d.deposit else None,
        "price_source": d.price_source,
        "load_source": p.extra.get("load_source"),
        "pv_source": p.extra.get("pv_source"),
        "reserve_until": d.reserve_until.isoformat() if d.reserve_until else None,
        "winter_reserve": d.winter_reserve,
    }


def _forecast_attrs(d: PstrykData) -> dict[str, Any]:
    p = d.plan
    return {
        "hours": [
            {**f, "start": dt_util.as_local(f["start"]).isoformat(), "price": _round(f["price"])}
            for f in p.forecast
        ],
        "load_source": p.extra.get("load_source"),
        "pv_source": p.extra.get("pv_source"),
    }


def _deposit_attrs(d: PstrykData) -> dict[str, Any]:
    dep = d.deposit
    if dep is None:
        return {}
    return {
        "covers_bills": dep.covers,
        "source": dep.source,
        "months": dep.months,
        "cost": round(dep.cost, 2),
        "billable": round(dep.billable, 2),
        "deposit": round(dep.deposit, 2),
    }


def _load_profile_attrs(d: PstrykData) -> dict[str, Any]:
    prof = d.load_profile
    if prof is None:
        return {}
    return {
        "days": prof.days,
        "workday": list(prof.workday),
        "freeday": list(prof.freeday),
        "reference_temperature": None if prof.ref_temp is None else round(prof.ref_temp, 1),
        "kw_per_deg": prof.kw_per_deg,
    }


def _usage(d: PstrykData, fn: Callable[[Any], Any]) -> Any:
    return fn(d.usage) if d.usage is not None else None


def _day_val(day, attr: str) -> float | None:
    return None if day is None else round(getattr(day, attr), 3)


def _month_cost_attrs(d: PstrykData) -> dict[str, Any]:
    if d.usage is None:
        return {}
    u = d.usage
    return {
        "forecast": None if u.month_cost_forecast is None else round(u.month_cost_forecast, 2),
        "avg_price_paid": _round(u.month_avg_price),
        "daily": [
            {"day": x.day.isoformat(), "cost": round(x.cost, 2), "kwh": round(x.import_kwh, 3)}
            for x in u.month_days
        ],
        "last_update": d.last_usage_fetch.isoformat() if d.last_usage_fetch else None,
    }


def _year(d: PstrykData, fn: Callable[[Any], Any]) -> Any:
    return fn(d.year) if d.year is not None and d.year.months else None


def _year_attrs(d: PstrykData) -> dict[str, Any]:
    if d.year is None:
        return {}
    y = d.year
    return {
        "year": y.year,
        "monthly": [
            {
                "month": m.day.strftime("%Y-%m"),
                "kwh": round(m.import_kwh, 3),
                "cost": round(m.cost, 2),
                "avg_price": round(m.cost / m.import_kwh, 4) if m.import_kwh > 0 else None,
                "export_kwh": round(m.export_kwh, 3),
                "export_value": round(m.export_value, 2),
                "balance": round(m.cost - m.export_value, 2),
            }
            for m in y.months
        ],
    }


def _grid_limit_attrs(d: PstrykData) -> dict[str, Any]:
    g = d.grid_limit
    if g is None:
        return {}
    return {
        "measured": g.measured,
        "charge_current_a": round(g.limit_w / d.battery_voltage, 1) if d.battery_voltage else None,
        "headroom_per_phase_w": [round(h) for h in g.headroom_w],
    }


def _savings_sensor(key: str, fn: Callable[[Any], float]) -> PstrykSensorDescription:
    return PstrykSensorDescription(
        key=key,
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement="PLN",
        suggested_display_precision=2,
        icon="mdi:piggy-bank-outline",
        value_fn=lambda d: round(fn(d.savings), 2) if d.savings and d.savings.day else None,
    )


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
    _price_sensor(
        "tomorrow_avg_price",
        value_fn=lambda d: _avg(d.slots_for_day(1)),
        attrs_fn=lambda d: _day_stats(d.slots_for_day(1)),
    ),
    _price_sensor(
        "tomorrow_min_price",
        value_fn=lambda d: _day_stats(d.slots_for_day(1))["min"],
    ),
    _price_sensor(
        "tomorrow_max_price",
        value_fn=lambda d: _day_stats(d.slots_for_day(1))["max"],
    ),
    _price_sensor(
        "remaining_avg_price",
        value_fn=lambda d: _avg(_remaining_today(d)),
    ),
    _price_sensor(
        "cheapest_window_price",
        value_fn=lambda d: _round(w[1]) if (w := _window(d)) else None,
        attrs_fn=lambda d: (
            {
                "start": _iso(w[0][0]),
                "end": dt_util.as_local(w[0][-1].end).isoformat(),
                "hours": d.window_hours,
            }
            if (w := _window(d))
            else {"hours": d.window_hours}
        ),
    ),
    PstrykSensorDescription(
        key="cheapest_window_start",
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:clock-start",
        value_fn=lambda d: w[0][0].start if (w := _window(d)) else None,
    ),
    PstrykSensorDescription(
        key="next_price_change",
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:swap-vertical",
        value_fn=lambda d: n.start if (n := _next_change(d)) else None,
        attrs_fn=lambda d: (
            {"new_price": _round(n.buy), "delta": _round(n.buy - c.buy)}
            if (n := _next_change(d)) and (c := _current(d))
            else {}
        ),
    ),
    # ---------------- Planer energetyczny ----------------
    PstrykSensorDescription(
        key="target_soc",
        native_unit_of_measurement="%",
        icon="mdi:battery-arrow-up",
        value_fn=lambda d: None if d.plan.target_soc is None else round(d.plan.target_soc),
    ),
    PstrykSensorDescription(
        key="reserve_soc",
        native_unit_of_measurement="%",
        icon="mdi:battery-lock",
        value_fn=lambda d: round(d.effective_min_soc),
    ),
    PstrykSensorDescription(
        key="plan_gain",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement="PLN",
        suggested_display_precision=2,
        icon="mdi:piggy-bank-outline",
        value_fn=lambda d: d.plan.expected_gain,
        attrs_fn=_forecast_attrs,
    ),
    PstrykSensorDescription(
        key="deposit_balance",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement="PLN",
        suggested_display_precision=0,
        icon="mdi:safe",
        value_fn=lambda d: (
            round(d.deposit.balance, 2)
            if d.deposit and d.deposit.source in ("auto", "no_data") and d.deposit.months
            else None
        ),
        attrs_fn=_deposit_attrs,
    ),
    PstrykSensorDescription(
        key="load_profile_days",
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement="d",
        icon="mdi:chart-bell-curve",
        entity_registry_enabled_default=False,
        value_fn=lambda d: d.load_profile.days if d.load_profile else None,
        attrs_fn=_load_profile_attrs,
    ),
    # ---------------- Licznik: zużycie i koszty ----------------
    PstrykSensorDescription(
        key="consumption_today",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        value_fn=lambda d: _usage(d, lambda u: _day_val(u.today, "import_kwh") or 0.0),
    ),
    PstrykSensorDescription(
        key="consumption_yesterday",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        value_fn=lambda d: _usage(d, lambda u: _day_val(u.yesterday, "import_kwh")),
    ),
    PstrykSensorDescription(
        key="consumption_month",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=1,
        value_fn=lambda d: _usage(d, lambda u: round(u.month_import_kwh, 3)),
    ),
    PstrykSensorDescription(
        key="export_today",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        entity_registry_enabled_default=False,
        value_fn=lambda d: _usage(d, lambda u: _day_val(u.today, "export_kwh") or 0.0),
    ),
    PstrykSensorDescription(
        key="export_month",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=1,
        entity_registry_enabled_default=False,
        value_fn=lambda d: _usage(d, lambda u: round(u.month_export_kwh, 3)),
    ),
    PstrykSensorDescription(
        key="cost_today",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement="PLN",
        suggested_display_precision=2,
        value_fn=lambda d: _usage(d, lambda u: _day_val(u.today, "cost") or 0.0),
    ),
    PstrykSensorDescription(
        key="cost_yesterday",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement="PLN",
        suggested_display_precision=2,
        value_fn=lambda d: _usage(d, lambda u: _day_val(u.yesterday, "cost")),
    ),
    PstrykSensorDescription(
        key="cost_month",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement="PLN",
        suggested_display_precision=2,
        value_fn=lambda d: _usage(d, lambda u: round(u.month_cost, 2)),
        attrs_fn=_month_cost_attrs,
    ),
    PstrykSensorDescription(
        key="export_value_month",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement="PLN",
        suggested_display_precision=2,
        entity_registry_enabled_default=False,
        value_fn=lambda d: _usage(d, lambda u: round(u.month_export_value, 2)),
    ),
    _price_sensor(
        "avg_price_paid_month",
        value_fn=lambda d: _usage(d, lambda u: _round(u.month_avg_price)),
    ),
    # ---------------- Bilanse i średnie: miesiąc ----------------
    PstrykSensorDescription(
        key="balance_month",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement="PLN",
        suggested_display_precision=2,
        icon="mdi:scale-balance",
        value_fn=lambda d: _usage(d, lambda u: round(u.month_balance, 2)),
    ),
    _price_sensor(
        "avg_sell_price_month",
        entity_registry_enabled_default=False,
        value_fn=lambda d: _usage(
            d,
            lambda u: _round(u.month_export_value / u.month_export_kwh)
            if u.month_export_kwh > 0
            else None,
        ),
    ),
    PstrykSensorDescription(
        key="energy_balance_month",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=1,
        entity_registry_enabled_default=False,
        value_fn=lambda d: _usage(
            d, lambda u: round(u.month_import_kwh - u.month_export_kwh, 3)
        ),
    ),
    # ---------------- Rok ----------------
    PstrykSensorDescription(
        key="consumption_year",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=0,
        value_fn=lambda d: _year(d, lambda y: round(y.import_kwh, 3)),
    ),
    PstrykSensorDescription(
        key="cost_year",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement="PLN",
        suggested_display_precision=2,
        value_fn=lambda d: _year(d, lambda y: round(y.cost, 2)),
        attrs_fn=_year_attrs,
    ),
    PstrykSensorDescription(
        key="balance_year",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement="PLN",
        suggested_display_precision=2,
        icon="mdi:scale-balance",
        value_fn=lambda d: _year(d, lambda y: round(y.balance, 2)),
    ),
    _price_sensor(
        "avg_price_paid_year",
        value_fn=lambda d: _year(d, lambda y: _round(y.avg_buy_price)),
    ),
    PstrykSensorDescription(
        key="export_year",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=0,
        entity_registry_enabled_default=False,
        value_fn=lambda d: _year(d, lambda y: round(y.export_kwh, 3)),
    ),
    PstrykSensorDescription(
        key="export_value_year",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement="PLN",
        suggested_display_precision=2,
        entity_registry_enabled_default=False,
        value_fn=lambda d: _year(d, lambda y: round(y.export_value, 2)),
    ),
    _price_sensor(
        "avg_sell_price_year",
        entity_registry_enabled_default=False,
        value_fn=lambda d: _year(d, lambda y: _round(y.avg_sell_price)),
    ),
    PstrykSensorDescription(
        key="energy_balance_year",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=0,
        entity_registry_enabled_default=False,
        value_fn=lambda d: _year(d, lambda y: round(y.energy_balance, 3)),
    ),
    # ---------------- Przyłącze, nadwyżka PV ----------------
    PstrykSensorDescription(
        key="grid_charge_limit",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT,
        suggested_display_precision=0,
        icon="mdi:transmission-tower-import",
        value_fn=lambda d: round(d.grid_limit.limit_w) if d.grid_limit else None,
        attrs_fn=_grid_limit_attrs,
    ),
    PstrykSensorDescription(
        key="pv_surplus_power",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT,
        suggested_display_precision=0,
        icon="mdi:solar-power-variant",
        value_fn=lambda d: None if d.surplus_kw is None else round(d.surplus_kw * 1000),
    ),
    # ---------------- Oszczędności ----------------
    _savings_sensor("savings_today", lambda s: s.today),
    _savings_sensor("savings_month", lambda s: s.month),
    _savings_sensor("savings_year", lambda s: s.year),
    _savings_sensor("savings_total", lambda s: s.total),
    PstrykSensorDescription(
        key="own_energy_today",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        icon="mdi:home-lightning-bolt",
        value_fn=lambda d: round(d.savings.energy_today_kwh, 3)
        if d.savings and d.savings.day
        else None,
    ),
    # ---------------- Diagnostyka ----------------
    PstrykSensorDescription(
        key="last_price_update",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: d.last_fetch,
    ),
    PstrykSensorDescription(
        key="api_requests",
        entity_category=EntityCategory.DIAGNOSTIC,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:api",
        native_unit_of_measurement="req/h",
        value_fn=lambda d: d.api_requests_last_hour,
        attrs_fn=lambda d: {"limit_per_hour": 3},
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
        {"today", "tomorrow", "schedule", "charge_hours", "discharge_hours", "daily", "monthly"}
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

