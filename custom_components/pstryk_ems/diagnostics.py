"""Diagnostyka (Ustawienia → Urządzenia → Pstryk → Pobierz diagnostykę)."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from . import PstrykConfigEntry
from .const import CONF_API_KEY

TO_REDACT = {CONF_API_KEY}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: PstrykConfigEntry
) -> dict[str, Any]:
    """Dane diagnostyczne bez klucza API."""
    coordinator = entry.runtime_data
    data = coordinator.data
    plan = data.plan if data else None
    return {
        "entry": {
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": dict(entry.options),
        },
        "planner_config": asdict(coordinator.cfg),
        "tariff": asdict(coordinator.tariff),
        "price_source": coordinator.price_source,
        "deposit": asdict(data.deposit) if data and data.deposit else None,
        "load_profile": asdict(data.load_profile) if data and data.load_profile else None,
        "pv_forecast_hours": len(coordinator._pv_hourly),  # noqa: SLF001
        "temperature_forecast_hours": len(coordinator._temps),  # noqa: SLF001
        "api_requests_last_hour": coordinator.api.requests_last_hour(),
        "last_price_fetch": data.last_fetch.isoformat() if data and data.last_fetch else None,
        "price_slots": len(data.slots) if data else 0,
        "usage_days": len(data.usage.month_days) if data and data.usage else 0,
        "plan": {
            "mode": plan.mode.value,
            "planned_mode": data.planned_mode,
            "override": data.override,
            "reason": plan.reason,
            "strategy": plan.strategy,
            "target_soc": plan.target_soc,
            "expected_gain": plan.expected_gain,
            "soc": data.soc,
            "pv": {
                "power_kw": data.pv.power_kw,
                "producing": data.pv.producing,
                "forecast_today_kwh": data.pv.forecast_today_kwh,
                "forecast_tomorrow_kwh": data.pv.forecast_tomorrow_kwh,
            },
            "schedule": [
                {"start": s.start.isoformat(), "price": s.buy, "mode": m.value}
                for s, m in plan.schedule
            ],
        }
        if plan
        else None,
    }
