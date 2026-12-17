"""Konfiguracja integracji z poziomu interfejsu."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import timedelta
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers import selector as sel
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

from .api import PstrykApi, PstrykAuthError, PstrykError, PstrykRateLimitError
from .const import (
    CONF_API_KEY,
    CONF_AVG_LOAD_KW,
    CONF_BATTERY_POWER_ENTITY,
    CONF_BATTERY_VOLTAGE,
    CONF_CAPACITY_KWH,
    CONF_CHARGE_POWER_KW,
    CONF_CHEAP_PERCENT,
    CONF_CHEAP_PRICE,
    CONF_CYCLE_COST,
    CONF_DEPOSIT_COVERS,
    CONF_DEPOSIT_MARGIN,
    CONF_DISCHARGE_POWER_KW,
    CONF_DIST_BASE,
    CONF_DIST_OFF,
    CONF_DIST_PEAK,
    CONF_DIST_TARIFF,
    CONF_HP_KW_PER_DEG,
    CONF_LOAD_HISTORY_DAYS,
    CONF_OUTDOOR_TEMP_ENTITY,
    CONF_PRICE_SOURCE,
    CONF_PSE_ADDER,
    CONF_PSE_FALLBACK,
    CONF_PSE_SELL_FACTOR,
    CONF_PV_CORRECTION,
    CONF_PV_FORECAST_ENERGY,
    CONF_SETTLEMENT,
    CONF_VAT,
    CONF_WEATHER_ENTITY,
    CONF_WINTER_MIN_SOC,
    CONF_EFFICIENCY,
    CONF_EXPENSIVE_PERCENT,
    CONF_EXPENSIVE_PRICE,
    CONF_EXPORT_ALLOWED,
    CONF_FUSE_AMPS,
    CONF_FUSE_MARGIN,
    CONF_GRID_ENERGY_ENTITY,
    CONF_GRID_VOLTAGE,
    CONF_GRID_VOLTAGE_ENTITIES,
    CONF_IDLE_MODE,
    CONF_LIMIT_INTERVAL_MIN,
    CONF_LIMIT_STEP_W,
    CONF_LOAD_ENERGY_ENTITY,
    CONF_LOAD_POWER_ENTITY,
    CONF_MAX_SOC,
    CONF_MIN_SOC,
    CONF_MIN_SPREAD,
    CONF_MODE_MIN_MINUTES,
    CONF_PHASE_ENTITIES,
    CONF_PV_BATTERY_SHARE,
    CONF_PV_FORECAST_TODAY_ENTITY,
    CONF_PV_FORECAST_TOMORROW_ENTITY,
    CONF_PV_MIN_POWER_KW,
    CONF_PV_POWER_ENTITY,
    CONF_PV_SUFFICIENT_MARGIN,
    CONF_SOC_ENTITY,
    CONF_SOC_HYSTERESIS,
    CONF_STORM_ENTITY,
    CONF_STORM_RESERVE,
    CONF_SURPLUS_OFF_SOC,
    CONF_SURPLUS_ON_SOC,
    CONF_THRESHOLD_MODE,
    CONF_WINDOW_HOURS,
    DEFAULT_OPTIONS,
    DEPOSIT_AUTO,
    DEPOSIT_NO,
    DEPOSIT_YES,
    DOMAIN,
    ENTITY_OPTIONS,
    IDLE_AUTO,
    IDLE_HOLD,
    IDLE_SMART,
    MULTI_ENTITY_OPTIONS,
    SETTLEMENT_NET_BILLING,
    SETTLEMENT_NONE,
    SETTLEMENT_PSTRYK,
    SOURCE_PSE,
    TARIFF_API,
    TARIFF_G11,
    TARIFF_G12,
    TARIFF_G12W,
    THRESHOLD_ABSOLUTE,
    THRESHOLD_ENERGY,
    THRESHOLD_FLAGS,
    THRESHOLD_RELATIVE,
)

API_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_API_KEY): sel.TextSelector(
            sel.TextSelectorConfig(type=sel.TextSelectorType.PASSWORD)
        )
    }
)
# Klucz jest opcjonalny: bez niego ceny liczone są z RCE PSE (np. przed umową z Pstrykiem)
USER_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_API_KEY): sel.TextSelector(
            sel.TextSelectorConfig(type=sel.TextSelectorType.PASSWORD)
        )
    }
)


async def _validate_key(hass, api_key: str) -> str | None:
    """Zwraca kod błędu albo None, gdy klucz działa."""
    api = PstrykApi(async_get_clientsession(hass), api_key)
    start = dt_util.start_of_local_day()
    try:
        await api.async_get_prices(start, start + timedelta(hours=2))
    except PstrykAuthError:
        return "invalid_auth"
    except PstrykRateLimitError:
        return None  # klucz rozpoznany, tylko limit – pozwalamy kontynuować
    except PstrykError:
        return "cannot_connect"
    return None


def _correction_ok(text: Any) -> bool:
    """1–12 liczb (procenty) oddzielonych przecinkami."""
    parts = [p.strip() for p in str(text or "").replace(";", ",").split(",") if p.strip()]
    if not 1 <= len(parts) <= 12:
        return False
    try:
        return all(0 <= float(p.replace("%", "")) <= 200 for p in parts)
    except ValueError:
        return False


def _number(min_v: float, max_v: float, step: float, unit: str | None = None):
    return sel.NumberSelector(
        sel.NumberSelectorConfig(
            min=min_v,
            max=max_v,
            step=step,
            unit_of_measurement=unit,
            mode=sel.NumberSelectorMode.BOX,
        )
    )


def _opt_entity(key: str, o: Mapping[str, Any]) -> vol.Optional:
    return vol.Optional(key, description={"suggested_value": o.get(key)})


def _entity(key: str, o: Mapping[str, Any], **cfg: Any):
    return {
        _opt_entity(key, o): sel.EntitySelector(
            sel.EntitySelectorConfig(domain="sensor", **cfg)
        )
    }


def _req(key: str, o: Mapping[str, Any], selector: Any) -> dict:
    return {vol.Required(key, default=o[key]): selector}


def _select(options: list[str], key: str):
    return sel.SelectSelector(
        sel.SelectSelectorConfig(
            options=options, translation_key=key, mode=sel.SelectSelectorMode.LIST
        )
    )


def _schema_prices(o: Mapping[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            **_req(CONF_THRESHOLD_MODE, o, _select(
                [THRESHOLD_ENERGY, THRESHOLD_FLAGS, THRESHOLD_ABSOLUTE, THRESHOLD_RELATIVE],
                CONF_THRESHOLD_MODE,
            )),
            **_req(CONF_CHEAP_PRICE, o, _number(-5, 10, 0.01, "PLN/kWh")),
            **_req(CONF_EXPENSIVE_PRICE, o, _number(-5, 10, 0.01, "PLN/kWh")),
            **_req(CONF_CHEAP_PERCENT, o, _number(0, 100, 1, "%")),
            **_req(CONF_EXPENSIVE_PERCENT, o, _number(0, 100, 1, "%")),
            **_req(CONF_WINDOW_HOURS, o, _number(1, 8, 1, "h")),
        }
    )


def _schema_battery(o: Mapping[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            **_entity(CONF_SOC_ENTITY, o),
            **_req(CONF_MIN_SOC, o, _number(0, 100, 1, "%")),
            **_req(CONF_SOC_HYSTERESIS, o, _number(0, 30, 1, "%")),
            **_req(CONF_MAX_SOC, o, _number(0, 100, 1, "%")),
            **_req(CONF_CAPACITY_KWH, o, _number(0, 500, 0.1, "kWh")),
            **_req(CONF_CHARGE_POWER_KW, o, _number(0, 100, 0.1, "kW")),
            **_req(CONF_DISCHARGE_POWER_KW, o, _number(0, 100, 0.1, "kW")),
            **_req(CONF_AVG_LOAD_KW, o, _number(0, 100, 0.1, "kW")),
            **_req(CONF_EFFICIENCY, o, _number(50, 100, 1, "%")),
            **_req(CONF_MIN_SPREAD, o, _number(0, 5, 0.01, "PLN/kWh")),
            **_req(CONF_CYCLE_COST, o, _number(0, 2, 0.01, "PLN/kWh")),
            **_req(CONF_IDLE_MODE, o, _select([IDLE_SMART, IDLE_HOLD, IDLE_AUTO], CONF_IDLE_MODE)),
            **_req(CONF_MODE_MIN_MINUTES, o, _number(0, 180, 1, "min")),
        }
    )


def _schema_pv(o: Mapping[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            **_entity(CONF_PV_POWER_ENTITY, o, device_class="power"),
            **_req(CONF_PV_MIN_POWER_KW, o, _number(0, 50, 0.05, "kW")),
            **_entity(CONF_PV_FORECAST_TODAY_ENTITY, o),
            **_entity(CONF_PV_FORECAST_TOMORROW_ENTITY, o),
            **_req(CONF_PV_BATTERY_SHARE, o, _number(0, 100, 5, "%")),
            **_req(CONF_EXPORT_ALLOWED, o, sel.BooleanSelector()),
            **_entity(CONF_LOAD_POWER_ENTITY, o, device_class="power"),
            **_req(CONF_PV_SUFFICIENT_MARGIN, o, _number(0, 20, 0.1, "kW")),
            **_req(CONF_SURPLUS_ON_SOC, o, _number(0, 100, 1, "%")),
            **_req(CONF_SURPLUS_OFF_SOC, o, _number(0, 100, 1, "%")),
        }
    )


def _schema_grid(o: Mapping[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Optional(
                CONF_PHASE_ENTITIES, description={"suggested_value": o.get(CONF_PHASE_ENTITIES)}
            ): sel.EntitySelector(sel.EntitySelectorConfig(domain="sensor", multiple=True)),
            **_req(CONF_FUSE_AMPS, o, _number(6, 100, 1, "A")),
            **_req(CONF_FUSE_MARGIN, o, _number(0, 50, 1, "%")),
            **_req(CONF_GRID_VOLTAGE, o, _number(200, 250, 1, "V")),
            **_entity(CONF_BATTERY_POWER_ENTITY, o, device_class="power"),
            **_req(CONF_BATTERY_VOLTAGE, o, _number(12, 1000, 0.1, "V")),
            **_req(CONF_LIMIT_STEP_W, o, _number(0, 5000, 50, "W")),
            **_req(CONF_LIMIT_INTERVAL_MIN, o, _number(0, 60, 1, "min")),
        }
    )


def _schema_savings(o: Mapping[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            **_entity(CONF_LOAD_ENERGY_ENTITY, o, device_class="energy"),
            **_entity(CONF_GRID_ENERGY_ENTITY, o, device_class="energy"),
        }
    )


def _schema_outage(o: Mapping[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Optional(
                CONF_GRID_VOLTAGE_ENTITIES,
                description={"suggested_value": o.get(CONF_GRID_VOLTAGE_ENTITIES)},
            ): sel.EntitySelector(sel.EntitySelectorConfig(domain="sensor", multiple=True)),
            vol.Optional(
                CONF_STORM_ENTITY, description={"suggested_value": o.get(CONF_STORM_ENTITY)}
            ): sel.EntitySelector(sel.EntitySelectorConfig()),
            **_req(CONF_STORM_RESERVE, o, _number(0, 100, 1, "%")),
            **_req(CONF_WINTER_MIN_SOC, o, _number(0, 100, 1, "%")),
        }
    )


def _schema_tariff(o: Mapping[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            **_req(CONF_SETTLEMENT, o, _select(
                [SETTLEMENT_PSTRYK, SETTLEMENT_NET_BILLING, SETTLEMENT_NONE], CONF_SETTLEMENT
            )),
            **_req(CONF_DEPOSIT_COVERS, o, _select(
                [DEPOSIT_AUTO, DEPOSIT_YES, DEPOSIT_NO], CONF_DEPOSIT_COVERS
            )),
            **_req(CONF_DEPOSIT_MARGIN, o, _number(0, 100, 1, "%")),
            **_req(CONF_DIST_TARIFF, o, _select(
                [TARIFF_API, TARIFF_G11, TARIFF_G12, TARIFF_G12W], CONF_DIST_TARIFF
            )),
            **_req(CONF_DIST_PEAK, o, _number(0, 5, 0.0001, "PLN/kWh")),
            **_req(CONF_DIST_OFF, o, _number(0, 5, 0.0001, "PLN/kWh")),
            **_req(CONF_DIST_BASE, o, _number(0, 5, 0.0001, "PLN/kWh")),
            **_req(CONF_VAT, o, _number(0, 50, 1, "%")),
            **_req(CONF_PSE_ADDER, o, _number(-1, 5, 0.001, "PLN/kWh")),
            **_req(CONF_PSE_SELL_FACTOR, o, _number(0, 5, 0.01)),
            **_req(CONF_PSE_FALLBACK, o, sel.BooleanSelector()),
        }
    )


def _schema_forecast(o: Mapping[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Optional(
                CONF_WEATHER_ENTITY, description={"suggested_value": o.get(CONF_WEATHER_ENTITY)}
            ): sel.EntitySelector(sel.EntitySelectorConfig(domain="weather")),
            **_entity(CONF_OUTDOOR_TEMP_ENTITY, o, device_class="temperature"),
            **_req(CONF_HP_KW_PER_DEG, o, _number(0, 2, 0.01, "kW/°C")),
            **_req(CONF_LOAD_HISTORY_DAYS, o, _number(3, 60, 1, "d")),
            **_req(CONF_PV_FORECAST_ENERGY, o, sel.BooleanSelector()),
            **_req(CONF_PV_CORRECTION, o, sel.TextSelector()),
        }
    )


OPTION_STEPS = {
    "prices": _schema_prices,
    "tariff": _schema_tariff,
    "battery": _schema_battery,
    "pv": _schema_pv,
    "forecast": _schema_forecast,
    "grid": _schema_grid,
    "savings": _schema_savings,
    "outage": _schema_outage,
}


class PstrykConfigFlow(ConfigFlow, domain=DOMAIN):
    """Kreator konfiguracji."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            key = (user_input.get(CONF_API_KEY) or "").strip()
            if not key:
                # Bez klucza: ceny z RCE PSE + marża, dystrybucja i VAT z ustawień
                await self.async_set_unique_id("pstryk_pse")
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title="Ceny RCE (PSE)",
                    data={CONF_PRICE_SOURCE: SOURCE_PSE},
                    options=dict(DEFAULT_OPTIONS),
                )
            await self.async_set_unique_id(f"pstryk_{key[-8:]}")
            self._abort_if_unique_id_configured()
            if (err := await _validate_key(self.hass, key)) is None:
                return self.async_create_entry(
                    title="Pstryk", data={CONF_API_KEY: key}, options=dict(DEFAULT_OPTIONS)
                )
            errors["base"] = err
        return self.async_show_form(step_id="user", data_schema=USER_SCHEMA, errors=errors)

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            key = user_input[CONF_API_KEY].strip()
            if (err := await _validate_key(self.hass, key)) is None:
                return self.async_update_reload_and_abort(
                    self._get_reauth_entry(), data_updates={CONF_API_KEY: key}
                )
            errors["base"] = err
        return self.async_show_form(
            step_id="reauth_confirm", data_schema=API_SCHEMA, errors=errors
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return PstrykOptionsFlow()


class PstrykOptionsFlow(OptionsFlow):
    """Ustawienia w kategoriach (menu)."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self.async_show_menu(step_id="init", menu_options=list(OPTION_STEPS))

    def _current(self) -> dict[str, Any]:
        return {**DEFAULT_OPTIONS, **self.config_entry.options}

    def _validate(self, data: dict[str, Any]) -> str | None:
        if data[CONF_MIN_SOC] >= data[CONF_MAX_SOC]:
            return "soc_range"
        if (
            data[CONF_THRESHOLD_MODE] == THRESHOLD_ABSOLUTE
            and data[CONF_CHEAP_PRICE] >= data[CONF_EXPENSIVE_PRICE]
        ):
            return "price_range"
        if data[CONF_SURPLUS_OFF_SOC] >= data[CONF_SURPLUS_ON_SOC]:
            return "surplus_range"
        if not _correction_ok(data.get(CONF_PV_CORRECTION)):
            return "pv_correction"
        return None

    async def _step(
        self, step: str, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        current = self._current()
        if user_input is not None:
            # Puste pola encji usuwamy z ustawień
            for key in (*ENTITY_OPTIONS, *MULTI_ENTITY_OPTIONS):
                if key in OPTION_STEPS[step](current).schema and key not in user_input:
                    user_input[key] = [] if key in MULTI_ENTITY_OPTIONS else None
            merged = {**current, **user_input}
            if (err := self._validate(merged)) is None:
                return self.async_create_entry(data=merged)
            errors["base"] = err
        return self.async_show_form(
            step_id=step,
            data_schema=OPTION_STEPS[step]({**current, **(user_input or {})}),
            errors=errors,
        )

    async def async_step_prices(self, user_input=None) -> ConfigFlowResult:
        return await self._step("prices", user_input)

    async def async_step_battery(self, user_input=None) -> ConfigFlowResult:
        return await self._step("battery", user_input)

    async def async_step_pv(self, user_input=None) -> ConfigFlowResult:
        return await self._step("pv", user_input)

    async def async_step_grid(self, user_input=None) -> ConfigFlowResult:
        return await self._step("grid", user_input)

    async def async_step_savings(self, user_input=None) -> ConfigFlowResult:
        return await self._step("savings", user_input)

    async def async_step_outage(self, user_input=None) -> ConfigFlowResult:
        return await self._step("outage", user_input)

    async def async_step_tariff(self, user_input=None) -> ConfigFlowResult:
        return await self._step("tariff", user_input)

    async def async_step_forecast(self, user_input=None) -> ConfigFlowResult:
        return await self._step("forecast", user_input)
