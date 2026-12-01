"""Koordynator: pobiera ceny z Pstryka i wylicza plan pracy magazynu."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_change,
)
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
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
    CONF_PV_FORECAST_TODAY_ENTITY,
    CONF_PV_FORECAST_TOMORROW_ENTITY,
    CONF_PV_MIN_POWER_KW,
    CONF_PV_POWER_ENTITY,
    CONF_THRESHOLD_MODE,
    DEFAULT_OPTIONS,
    DOMAIN,
    MAX_DATA_AGE_HOURS,
    MIN_FETCH_INTERVAL_MINUTES,
    TOMORROW_PRICES_HOUR,
    UPDATE_INTERVAL_MINUTES,
)
from .planner import (
    Plan,
    PlannerConfig,
    PriceSlot,
    PvState,
    make_plan,
    update_discharge_lock,
    update_pv_flag,
)

_LOGGER = logging.getLogger(__name__)


@dataclass
class PstrykData:
    """Dane udostępniane encjom."""

    slots: list[PriceSlot]
    plan: Plan
    soc: float | None
    last_fetch: datetime | None
    plan_config: PlannerConfig
    pv: PvState

    def slots_for_day(self, day_offset: int) -> list[PriceSlot]:
        """Przedziały z danego dnia (0 = dziś, 1 = jutro) wg czasu lokalnego."""
        day = dt_util.now().date() + timedelta(days=day_offset)
        return [
            s for s in self.slots if dt_util.as_local(s.start).date() == day and s.buy is not None
        ]

    def slot_at(self, moment: datetime) -> PriceSlot | None:
        """Przedział obejmujący wskazaną chwilę."""
        return next((s for s in self.slots if s.contains(moment)), None)


def planner_config(options: dict) -> PlannerConfig:
    """Buduje konfigurację planera z opcji wpisu."""
    opts = {**DEFAULT_OPTIONS, **options}
    return PlannerConfig(
        threshold_mode=opts[CONF_THRESHOLD_MODE],
        cheap_price=float(opts[CONF_CHEAP_PRICE]),
        expensive_price=float(opts[CONF_EXPENSIVE_PRICE]),
        cheap_percent=float(opts[CONF_CHEAP_PERCENT]),
        expensive_percent=float(opts[CONF_EXPENSIVE_PERCENT]),
        min_soc=float(opts[CONF_MIN_SOC]),
        soc_hysteresis=float(opts[CONF_SOC_HYSTERESIS]),
        max_soc=float(opts[CONF_MAX_SOC]),
        capacity_kwh=float(opts[CONF_CAPACITY_KWH]),
        charge_power_kw=float(opts[CONF_CHARGE_POWER_KW]),
        avg_load_kw=float(opts[CONF_AVG_LOAD_KW]),
        efficiency=float(opts[CONF_EFFICIENCY]),
        min_spread=float(opts[CONF_MIN_SPREAD]),
        idle_mode=opts[CONF_IDLE_MODE],
        pv_min_power_kw=float(opts[CONF_PV_MIN_POWER_KW]),
        pv_battery_share=float(opts[CONF_PV_BATTERY_SHARE]),
        export_allowed=bool(opts[CONF_EXPORT_ALLOWED]),
    )


class PstrykCoordinator(DataUpdateCoordinator[PstrykData]):
    """Pobiera ceny rzadko (oszczędzając limity API), a plan przelicza często."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(minutes=UPDATE_INTERVAL_MINUTES),
        )
        self.api = PstrykApi(async_get_clientsession(hass), entry.data[CONF_API_KEY])
        self.cfg = planner_config(dict(entry.options))
        opts = {**DEFAULT_OPTIONS, **entry.options}
        self.soc_entity: str | None = opts.get(CONF_SOC_ENTITY)
        self.pv_power_entity: str | None = opts.get(CONF_PV_POWER_ENTITY)
        self.pv_today_entity: str | None = opts.get(CONF_PV_FORECAST_TODAY_ENTITY)
        self.pv_tomorrow_entity: str | None = opts.get(CONF_PV_FORECAST_TOMORROW_ENTITY)
        self._pv_producing = False
        self._slots: list[PriceSlot] = []
        self._last_fetch: datetime | None = None
        self._last_attempt: datetime | None = None
        self._blocked_until: datetime | None = None
        self._discharge_locked = False

    # ------------------------------------------------------------------ helpers
    def _read_number(self, entity_id: str | None, base_unit: str | None = None) -> float | None:
        """Liczbowy stan encji; W/Wh przeliczane na kW/kWh."""
        if not entity_id:
            return None
        state = self.hass.states.get(entity_id)
        if state is None or state.state in (STATE_UNKNOWN, STATE_UNAVAILABLE):
            return None
        try:
            value = float(state.state)
        except ValueError:
            return None
        unit = state.attributes.get("unit_of_measurement")
        if base_unit == "kW" and unit == "W":
            value /= 1000
        elif base_unit == "kW" and unit == "MW":
            value *= 1000
        elif base_unit == "kWh" and unit == "Wh":
            value /= 1000
        elif base_unit == "kWh" and unit == "MWh":
            value *= 1000
        return value

    def read_soc(self) -> float | None:
        """Aktualny stan naładowania magazynu (%) lub None."""
        return self._read_number(self.soc_entity)

    def read_pv(self) -> PvState:
        """Bieżąca produkcja i prognoza PV."""
        power = self._read_number(self.pv_power_entity, "kW")
        self._pv_producing = update_pv_flag(self._pv_producing, power, self.cfg)
        return PvState(
            power_kw=power,
            producing=self._pv_producing,
            forecast_today_kwh=self._read_number(self.pv_today_entity, "kWh"),
            forecast_tomorrow_kwh=self._read_number(self.pv_tomorrow_entity, "kWh"),
            tz=dt_util.get_default_time_zone(),
        )

    def _needs_fetch(self, now: datetime) -> bool:
        if self._blocked_until and now < self._blocked_until:
            return False
        if self._last_attempt and now - self._last_attempt < timedelta(
            minutes=MIN_FETCH_INTERVAL_MINUTES
        ):
            return False
        if not self._slots or self._last_fetch is None:
            return True
        if not any(s.contains(now) and s.buy is not None for s in self._slots):
            return True
        if now - self._last_fetch > timedelta(hours=MAX_DATA_AGE_HOURS):
            return True
        local = dt_util.as_local(now)
        if local.hour >= TOMORROW_PRICES_HOUR:
            tomorrow = local.date() + timedelta(days=1)
            has_tomorrow = any(
                dt_util.as_local(s.start).date() == tomorrow and s.buy is not None
                for s in self._slots
            )
            return not has_tomorrow
        return False

    def _build(self) -> PstrykData:
        now = dt_util.utcnow()
        soc = self.read_soc()
        self._discharge_locked = update_discharge_lock(self._discharge_locked, soc, self.cfg)
        pv = self.read_pv()
        plan = make_plan(self._slots, now, soc, self.cfg, self._discharge_locked, pv)
        return PstrykData(
            slots=self._slots,
            plan=plan,
            soc=soc,
            last_fetch=self._last_fetch,
            plan_config=self.cfg,
            pv=pv,
        )

    # --------------------------------------------------------------- lifecycle
    async def _async_update_data(self) -> PstrykData:
        now = dt_util.utcnow()
        if self._needs_fetch(now):
            self._last_attempt = now
            start = dt_util.start_of_local_day()
            end = dt_util.start_of_local_day(start.date() + timedelta(days=2))
            try:
                slots = await self.api.async_get_prices(start, end)
            except PstrykAuthError as err:
                raise ConfigEntryAuthFailed(str(err)) from err
            except PstrykRateLimitError as err:
                self._blocked_until = now + timedelta(seconds=err.retry_after)
                if not self._slots:
                    raise UpdateFailed(str(err)) from err
                _LOGGER.warning("%s – używam zapisanych cen", err)
            except PstrykError as err:
                if not self._slots:
                    raise UpdateFailed(str(err)) from err
                _LOGGER.warning("Nie udało się pobrać cen (%s) – używam zapisanych", err)
            else:
                if slots:
                    # Zachowujemy przedziały z poprzednich pobrań (np. wczorajsze),
                    # nadpisując je świeżymi danymi.
                    merged = {s.start: s for s in self._slots if s.end > start}
                    merged.update({s.start: s for s in slots})
                    self._slots = sorted(merged.values(), key=lambda s: s.start)
                    self._last_fetch = now
                    self._blocked_until = None
                elif not self._slots:
                    raise UpdateFailed("API Pstryk zwróciło pustą listę cen")
        return self._build()

    @callback
    def async_recompute(self, *_: object) -> None:
        """Przelicza plan bez odpytywania API (zmiana godziny lub SoC)."""
        if not self._slots:
            return
        self.data = self._build()
        self.async_update_listeners()

    @callback
    def async_setup_listeners(self) -> None:
        """Nasłuch zmian SoC oraz granic kwadransów."""
        entry = self.config_entry
        entry.async_on_unload(
            async_track_time_change(
                self.hass, self.async_recompute, minute=[0, 15, 30, 45], second=2
            )
        )
        watched = [
            e
            for e in (self.soc_entity, self.pv_today_entity, self.pv_tomorrow_entity)
            if e
        ]
        if watched:

            @callback
            def _state_changed(event: Event[EventStateChangedData]) -> None:
                new = event.data["new_state"]
                old = event.data["old_state"]
                if new is None or (old is not None and old.state == new.state):
                    return
                self.async_recompute()

            entry.async_on_unload(
                async_track_state_change_event(self.hass, watched, _state_changed)
            )

        if self.pv_power_entity:

            @callback
            def _pv_changed(event: Event[EventStateChangedData]) -> None:
                # Moc PV zmienia się co kilka sekund – przeliczamy tylko, gdy panele
                # zaczynają lub przestają produkować.
                power = self._read_number(self.pv_power_entity, "kW")
                if update_pv_flag(self._pv_producing, power, self.cfg) != self._pv_producing:
                    self.async_recompute()

            entry.async_on_unload(
                async_track_state_change_event(
                    self.hass, [self.pv_power_entity], _pv_changed
                )
            )
