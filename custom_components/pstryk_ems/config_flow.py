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
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers import selector as sel
from homeassistant.util import dt as dt_util

from .api import PstrykApi, PstrykAuthError, PstrykError, PstrykRateLimitError
from .const import (
    CONF_API_KEY,
    CONF_AVG_LOAD_KW,
    CONF_CAPACITY_KWH,
    CONF_CHARGE_POWER_KW,
    CONF_CHEAP_PERCENT,
    CONF_CHEAP_PRICE,
    CONF_EFFICIENCY,
    CONF_EXPENSIVE_PERCENT,
    CONF_EXPENSIVE_PRICE,
    CONF_IDLE_MODE,
    CONF_MAX_SOC,
    CONF_MIN_SOC,
    CONF_MIN_SPREAD,
    CONF_SOC_ENTITY,
    CONF_SOC_HYSTERESIS,
    CONF_PV_BATTERY_SHARE,
    CONF_EXPORT_ALLOWED,
    CONF_WINDOW_HOURS,
    CONF_PV_FORECAST_TODAY_ENTITY,
    CONF_PV_FORECAST_TOMORROW_ENTITY,
    CONF_PV_MIN_POWER_KW,
    CONF_PV_POWER_ENTITY,
    ENTITY_OPTIONS,
    CONF_THRESHOLD_MODE,
    DEFAULT_OPTIONS,
    DOMAIN,
    IDLE_AUTO,
    IDLE_HOLD,
    IDLE_SMART,
    THRESHOLD_ABSOLUTE,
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


def _options_schema(opts: Mapping[str, Any]) -> vol.Schema:
    o = {**DEFAULT_OPTIONS, **opts}
    soc_key = _opt_entity(CONF_SOC_ENTITY, o)
    return vol.Schema(
        {
            vol.Required(CONF_THRESHOLD_MODE, default=o[CONF_THRESHOLD_MODE]): sel.SelectSelector(
                sel.SelectSelectorConfig(
                    options=[THRESHOLD_FLAGS, THRESHOLD_ABSOLUTE, THRESHOLD_RELATIVE],
                    translation_key=CONF_THRESHOLD_MODE,
                    mode=sel.SelectSelectorMode.LIST,
                )
            ),
            vol.Required(CONF_CHEAP_PRICE, default=o[CONF_CHEAP_PRICE]): _number(-5, 10, 0.01, "PLN/kWh"),
            vol.Required(CONF_EXPENSIVE_PRICE, default=o[CONF_EXPENSIVE_PRICE]): _number(-5, 10, 0.01, "PLN/kWh"),
            vol.Required(CONF_CHEAP_PERCENT, default=o[CONF_CHEAP_PERCENT]): _number(0, 100, 1, "%"),
            vol.Required(CONF_EXPENSIVE_PERCENT, default=o[CONF_EXPENSIVE_PERCENT]): _number(0, 100, 1, "%"),
            soc_key: sel.EntitySelector(sel.EntitySelectorConfig(domain="sensor")),
            vol.Required(CONF_MIN_SOC, default=o[CONF_MIN_SOC]): _number(0, 100, 1, "%"),
            vol.Required(CONF_SOC_HYSTERESIS, default=o[CONF_SOC_HYSTERESIS]): _number(0, 30, 1, "%"),
            vol.Required(CONF_MAX_SOC, default=o[CONF_MAX_SOC]): _number(0, 100, 1, "%"),
            vol.Required(CONF_CAPACITY_KWH, default=o[CONF_CAPACITY_KWH]): _number(0, 500, 0.1, "kWh"),
            vol.Required(CONF_CHARGE_POWER_KW, default=o[CONF_CHARGE_POWER_KW]): _number(0, 100, 0.1, "kW"),
            vol.Required(CONF_AVG_LOAD_KW, default=o[CONF_AVG_LOAD_KW]): _number(0, 100, 0.1, "kW"),
            vol.Required(CONF_EFFICIENCY, default=o[CONF_EFFICIENCY]): _number(50, 100, 1, "%"),
            vol.Required(CONF_MIN_SPREAD, default=o[CONF_MIN_SPREAD]): _number(0, 5, 0.01, "PLN/kWh"),
            _opt_entity(CONF_PV_POWER_ENTITY, o): sel.EntitySelector(
                sel.EntitySelectorConfig(domain="sensor", device_class="power")
            ),
            vol.Required(CONF_PV_MIN_POWER_KW, default=o[CONF_PV_MIN_POWER_KW]): _number(0, 50, 0.05, "kW"),
            _opt_entity(CONF_PV_FORECAST_TODAY_ENTITY, o): sel.EntitySelector(
                sel.EntitySelectorConfig(domain="sensor")
            ),
            _opt_entity(CONF_PV_FORECAST_TOMORROW_ENTITY, o): sel.EntitySelector(
                sel.EntitySelectorConfig(domain="sensor")
            ),
            vol.Required(CONF_PV_BATTERY_SHARE, default=o[CONF_PV_BATTERY_SHARE]): _number(0, 100, 5, "%"),
            vol.Required(CONF_EXPORT_ALLOWED, default=o[CONF_EXPORT_ALLOWED]): sel.BooleanSelector(),
            vol.Required(CONF_WINDOW_HOURS, default=o[CONF_WINDOW_HOURS]): _number(1, 8, 1, "h"),
            vol.Required(CONF_IDLE_MODE, default=o[CONF_IDLE_MODE]): sel.SelectSelector(
                sel.SelectSelectorConfig(
                    options=[IDLE_SMART, IDLE_HOLD, IDLE_AUTO],
                    translation_key=CONF_IDLE_MODE,
                    mode=sel.SelectSelectorMode.LIST,
                )
            ),
        }
    )


class PstrykConfigFlow(ConfigFlow, domain=DOMAIN):
    """Kreator konfiguracji."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            key = user_input[CONF_API_KEY].strip()
            await self.async_set_unique_id(f"pstryk_{key[-8:]}")
            self._abort_if_unique_id_configured()
            if (err := await _validate_key(self.hass, key)) is None:
                return self.async_create_entry(
                    title="Pstryk", data={CONF_API_KEY: key}, options=dict(DEFAULT_OPTIONS)
                )
            errors["base"] = err
        return self.async_show_form(step_id="user", data_schema=API_SCHEMA, errors=errors)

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
    """Ustawienia strategii magazynu."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input[CONF_MIN_SOC] >= user_input[CONF_MAX_SOC]:
                errors["base"] = "soc_range"
            elif (
                user_input[CONF_THRESHOLD_MODE] == THRESHOLD_ABSOLUTE
                and user_input[CONF_CHEAP_PRICE] >= user_input[CONF_EXPENSIVE_PRICE]
            ):
                errors["base"] = "price_range"
            else:
                for key in ENTITY_OPTIONS:
                    user_input.setdefault(key, None)
                return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=_options_schema(user_input or self.config_entry.options),
            errors=errors,
        )
