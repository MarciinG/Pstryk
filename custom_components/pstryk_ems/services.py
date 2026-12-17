"""Usługi (akcje) integracji: plan, rezerwa magazynu, najtańsze okno."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from .const import (
    DOMAIN,
    SERVICE_CHEAPEST_WINDOW,
    SERVICE_CLEAR_RESERVE,
    SERVICE_GET_PLAN,
    SERVICE_SET_RESERVE,
)
from .coordinator import PstrykCoordinator
from .planner import cheapest_window

ATTR_ENTRY = "config_entry_id"

_ENTRY = {vol.Optional(ATTR_ENTRY): cv.string}

SET_RESERVE_SCHEMA = vol.Schema(
    {
        **_ENTRY,
        vol.Required("reserve"): vol.All(vol.Coerce(float), vol.Range(min=0, max=100)),
        vol.Exclusive("duration", "end"): cv.positive_time_period,
        vol.Exclusive("until", "end"): cv.datetime,
        vol.Optional("charge", default=False): cv.boolean,
    }
)
WINDOW_SCHEMA = vol.Schema(
    {
        **_ENTRY,
        vol.Required("hours"): vol.All(vol.Coerce(float), vol.Range(min=0.25, max=24)),
        vol.Optional("start_after"): cv.datetime,
        vol.Optional("end_before"): cv.datetime,
    }
)


def _coordinator(hass: HomeAssistant, call: ServiceCall) -> PstrykCoordinator:
    entry_id = call.data.get(ATTR_ENTRY)
    entries = [
        e
        for e in hass.config_entries.async_entries(DOMAIN)
        if e.state is ConfigEntryState.LOADED and (entry_id is None or e.entry_id == entry_id)
    ]
    if not entries:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="not_loaded"
        )
    return entries[0].runtime_data


def _local(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=dt_util.get_default_time_zone())
    return moment


def _iso(moment: datetime) -> str:
    return dt_util.as_local(moment).isoformat()


def plan_response(coordinator: PstrykCoordinator) -> dict[str, Any]:
    """Plan w formie do odpowiedzi usługi (i do powiadomień)."""
    data = coordinator.data
    if data is None:
        return {}
    plan = data.plan
    forecast = plan.forecast or [
        {"start": s.start, "price": s.buy, "mode": m.value} for s, m in plan.schedule
    ]
    hours = [{**f, "start": _iso(f["start"])} for f in forecast]
    charge = [f for f in forecast if f["mode"] == "charge"]
    dis = [f for f in forecast if f["mode"] == "battery"]
    deposit = data.deposit
    return {
        "mode": plan.mode.value,
        "reason": plan.reason,
        "strategy": plan.strategy,
        "target_soc": plan.target_soc,
        "soc": data.soc,
        "reserve_soc": data.effective_min_soc,
        "expected_gain": plan.expected_gain,
        "grid_charge_kwh": round(sum(f.get("grid_charge_kwh", 0) for f in charge), 2),
        "charge_hours": [_iso(f["start"]) for f in charge],
        "discharge_hours": [_iso(f["start"]) for f in dis],
        "deposit_covers_bills": deposit.covers if deposit else None,
        "price_source": data.price_source,
        "hours": hours,
    }


async def async_setup_services(hass: HomeAssistant) -> None:
    """Rejestracja usług (raz dla domeny)."""

    async def get_plan(call: ServiceCall) -> ServiceResponse:
        return plan_response(_coordinator(hass, call))

    async def set_reserve(call: ServiceCall) -> None:
        coordinator = _coordinator(hass, call)
        until: datetime | None = None
        if (duration := call.data.get("duration")) is not None:
            until = dt_util.utcnow() + duration
        elif (moment := call.data.get("until")) is not None:
            until = dt_util.as_utc(_local(moment))
        coordinator.async_set_reserve(call.data["reserve"], until, call.data["charge"])

    async def clear_reserve(call: ServiceCall) -> None:
        _coordinator(hass, call).async_clear_reserve()

    async def find_window(call: ServiceCall) -> ServiceResponse:
        coordinator = _coordinator(hass, call)
        hours = call.data["hours"]
        now = dt_util.utcnow()
        start_after = call.data.get("start_after")
        end_before = call.data.get("end_before")
        lower = max(now, dt_util.as_utc(_local(start_after))) if start_after else now
        upper = dt_util.as_utc(_local(end_before)) if end_before else None
        slots = [
            s
            for s in (coordinator.data.slots if coordinator.data else [])
            if s.end > lower and (upper is None or s.end <= upper)
        ]
        found = cheapest_window(slots, lower, hours)
        if found is None:
            return {"found": False}
        window, price = found
        start = max(window[0].start, lower)
        return {
            "found": True,
            "start": _iso(start),
            "end": _iso(start + timedelta(hours=hours)),
            "average_price": round(price, 4),
            "delay_seconds": max(0, int((start - now).total_seconds())),
        }

    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_PLAN,
        get_plan,
        schema=vol.Schema(_ENTRY),
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_SET_RESERVE, set_reserve, schema=SET_RESERVE_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_CLEAR_RESERVE, clear_reserve, schema=vol.Schema(_ENTRY)
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_CHEAPEST_WINDOW,
        find_window,
        schema=WINDOW_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
