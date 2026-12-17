"""Koordynator: pobiera ceny z Pstryka i wylicza plan pracy magazynu."""

from __future__ import annotations

import calendar
import logging
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_change,
)
from homeassistant.helpers.storage import Store
from homeassistant.loader import async_get_integration
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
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
    DEFAULT_LOAD_KW,
    DEFAULT_OPTIONS,
    DEPOSIT_MONTHS,
    DOMAIN,
    FORECAST_INTERVAL_MINUTES,
    LOAD_PROFILE_INTERVAL_HOURS,
    MAX_DATA_AGE_HOURS,
    MIN_FETCH_INTERVAL_MINUTES,
    OUTAGE_VOLTAGE,
    OVERRIDE_PLAN,
    SETTLEMENT_PSTRYK,
    SOURCE_PSE,
    SOURCE_PSTRYK,
    THRESHOLD_ENERGY,
    STORAGE_VERSION,
    TOMORROW_PRICES_HOUR,
    UPDATE_INTERVAL_MINUTES,
    USAGE_INTERVAL_MINUTES,
    WINTER_MONTHS,
    YEAR_INTERVAL_HOURS,
)
from .energy import (
    GridLimit,
    Savings,
    grid_charge_limit,
    grid_outage,
    surplus_power,
    throttle_limit,
    to_amps,
    update_surplus,
)
from .forecast import (
    LoadProfile,
    build_profile,
    merge_wh_hours,
    parse_correction,
    spread_daily,
)
from .planner import (
    EnergyContext,
    Mode,
    Plan,
    PlannerConfig,
    PriceSlot,
    PvState,
    apply_dwell,
    apply_override,
    make_plan,
    outage_plan,
    update_discharge_lock,
    update_pv_flag,
    update_pv_sufficient,
)
from .pse import PseError, async_fetch_rce, build_slots
from .settlement import DepositStatus, cash_prices, deposit_status
from .tariff import Tariff, apply_tariff, is_offpeak
from .usage import DayUsage, UsageSummary, YearSummary, summarize, summarize_year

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
    planned_mode: str = ""
    override: str = OVERRIDE_PLAN
    usage: UsageSummary | None = None
    year: YearSummary | None = None
    last_usage_fetch: datetime | None = None
    api_requests_last_hour: int = 0
    window_hours: int = 3
    grid_limit: GridLimit | None = None
    battery_voltage: float = 51.2
    surplus: bool = False
    surplus_kw: float | None = None
    outage: bool | None = None
    storm_active: bool = False
    effective_min_soc: float = 25
    savings: Savings | None = None
    mode_since: datetime | None = None
    deposit: DepositStatus | None = None
    reserve: float | None = None  # rezerwa ustawiona usługą set_reserve
    reserve_until: datetime | None = None
    winter_reserve: bool = False
    offpeak: bool = False  # tańsza strefa dystrybucji (G12/G12w)
    price_source: str = SOURCE_PSTRYK  # skąd pochodzi bieżąca cena
    load_profile: LoadProfile | None = None
    pv_forecast_kwh: dict = field(default_factory=dict)
    extra: dict = field(default_factory=dict)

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
        pv_sufficient_margin_kw=float(opts[CONF_PV_SUFFICIENT_MARGIN]),
        export_allowed=bool(opts[CONF_EXPORT_ALLOWED]),
        cycle_cost=float(opts[CONF_CYCLE_COST]),
        discharge_power_kw=float(opts[CONF_DISCHARGE_POWER_KW]),
    )


def tariff_config(options: dict) -> Tariff:
    """Taryfa dystrybucyjna z opcji wpisu."""
    opts = {**DEFAULT_OPTIONS, **options}
    return Tariff(
        kind=opts[CONF_DIST_TARIFF],
        peak=float(opts[CONF_DIST_PEAK]),
        off=float(opts[CONF_DIST_OFF]),
        base=float(opts[CONF_DIST_BASE]),
        vat=float(opts[CONF_VAT]),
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
        self.session = async_get_clientsession(hass)
        self.price_source: str = entry.data.get(CONF_PRICE_SOURCE, SOURCE_PSTRYK)
        self.api = PstrykApi(self.session, entry.data.get(CONF_API_KEY) or "")
        self.has_api = self.price_source == SOURCE_PSTRYK and bool(entry.data.get(CONF_API_KEY))
        self.cfg = planner_config(dict(entry.options))
        self.tariff = tariff_config(dict(entry.options))
        opts = {**DEFAULT_OPTIONS, **entry.options}
        self.pse_adder = float(opts[CONF_PSE_ADDER])
        self.pse_sell_factor = float(opts[CONF_PSE_SELL_FACTOR])
        self.pse_fallback = bool(opts[CONF_PSE_FALLBACK])
        self.settlement: str = opts[CONF_SETTLEMENT]
        self.deposit_mode: str = opts[CONF_DEPOSIT_COVERS]
        self.deposit_margin = float(opts[CONF_DEPOSIT_MARGIN])
        self.weather_entity: str | None = opts.get(CONF_WEATHER_ENTITY)
        self.outdoor_temp_entity: str | None = opts.get(CONF_OUTDOOR_TEMP_ENTITY)
        self.hp_kw_per_deg = float(opts[CONF_HP_KW_PER_DEG])
        self.load_history_days = int(opts[CONF_LOAD_HISTORY_DAYS])
        self.pv_forecast_energy = bool(opts[CONF_PV_FORECAST_ENERGY])
        self.pv_correction = parse_correction(opts[CONF_PV_CORRECTION])
        self.winter_min_soc = float(opts[CONF_WINTER_MIN_SOC])
        self._profile: LoadProfile | None = None
        self._profile_at: datetime | None = None
        self._temps: dict[datetime, float] = {}
        self._pv_hourly: dict[datetime, float] = {}
        self._forecast_at: datetime | None = None
        self.reserve: float | None = None
        self.reserve_until: datetime | None = None
        self.reserve_charge = False  # doładuj z sieci do rezerwy (bezpieczeństwo > ekonomia)
        self._last_pse_attempt: datetime | None = None
        self.soc_entity: str | None = opts.get(CONF_SOC_ENTITY)
        self.pv_power_entity: str | None = opts.get(CONF_PV_POWER_ENTITY)
        self.pv_today_entity: str | None = opts.get(CONF_PV_FORECAST_TODAY_ENTITY)
        self.pv_tomorrow_entity: str | None = opts.get(CONF_PV_FORECAST_TOMORROW_ENTITY)
        self._pv_producing = False
        self._pv_sufficient = False
        self.phase_entities: list[str] = list(opts.get(CONF_PHASE_ENTITIES) or [])
        self.voltage_entities: list[str] = list(opts.get(CONF_GRID_VOLTAGE_ENTITIES) or [])
        self.battery_power_entity: str | None = opts.get(CONF_BATTERY_POWER_ENTITY)
        self.load_power_entity: str | None = opts.get(CONF_LOAD_POWER_ENTITY)
        self.load_energy_entity: str | None = opts.get(CONF_LOAD_ENERGY_ENTITY)
        self.grid_energy_entity: str | None = opts.get(CONF_GRID_ENERGY_ENTITY)
        self.storm_entity: str | None = opts.get(CONF_STORM_ENTITY)
        self.storm_reserve = float(opts[CONF_STORM_RESERVE])
        self.fuse_amps = float(opts[CONF_FUSE_AMPS])
        self.grid_voltage = float(opts[CONF_GRID_VOLTAGE])
        self.fuse_margin = float(opts[CONF_FUSE_MARGIN])
        self.battery_voltage = float(opts[CONF_BATTERY_VOLTAGE])
        self.surplus_on = float(opts[CONF_SURPLUS_ON_SOC])
        self.surplus_off = float(opts[CONF_SURPLUS_OFF_SOC])
        self._surplus = False
        self._outage: bool | None = None
        self._limit_bucket: int | None = None
        self.savings = Savings()
        self.mode_min_minutes = float(opts[CONF_MODE_MIN_MINUTES])
        self.limit_step_w = float(opts[CONF_LIMIT_STEP_W])
        self.limit_interval_min = float(opts[CONF_LIMIT_INTERVAL_MIN])
        self._last_mode: Mode | None = None
        self._last_mode_change: datetime | None = None
        self._published_limit: float | None = None
        self._published_at: datetime | None = None
        self._slots: list[PriceSlot] = []
        self._last_fetch: datetime | None = None
        self._last_attempt: datetime | None = None
        self._blocked_until: datetime | None = None
        self._discharge_locked = False
        self.window_hours = int(opts.get(CONF_WINDOW_HOURS, 3))
        self.override: str = OVERRIDE_PLAN
        self._usage_days: list[DayUsage] = []
        self._last_usage_fetch: datetime | None = None
        self._last_usage_attempt: datetime | None = None
        self._year_months: list[DayUsage] = []
        self._last_year_fetch: datetime | None = None
        self._last_year_attempt: datetime | None = None
        self._store: Store = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}")

    # ------------------------------------------------------------ persistence
    async def async_load(self) -> None:
        """Wczytuje ceny i dane licznika zapisane przed restartem (oszczędza limit API)."""
        try:
            data = await self._store.async_load()
        except Exception:  # noqa: BLE001 – uszkodzony plik nie może blokować startu
            _LOGGER.warning("Nie udało się wczytać zapisanych danych Pstryk")
            return
        if not data:
            return
        try:
            self._slots = [_slot_from_dict(d) for d in data.get("slots", [])]
            self._last_fetch = _dt(data.get("last_fetch"))
            self._usage_days = [DayUsage.from_dict(d) for d in data.get("usage", [])]
            self._last_usage_fetch = _dt(data.get("last_usage_fetch"))
            self._year_months = [DayUsage.from_dict(d) for d in data.get("months", [])]
            self._last_year_fetch = _dt(data.get("last_year_fetch"))
            if data.get("savings"):
                self.savings = Savings.from_dict(data["savings"])
            if reserve := data.get("reserve"):
                self.reserve = float(reserve["value"])
                self.reserve_until = _dt(reserve.get("until"))
                self.reserve_charge = bool(reserve.get("charge"))
            if self.price_source == SOURCE_PSE:
                self._last_fetch = None  # ceny PSE zależą od ustawień taryfy – liczymy na nowo
            now = dt_util.utcnow()
            for ts in data.get("requests", []):
                moment = _dt(ts)
                if moment and now - moment < timedelta(hours=1):
                    self.api.request_log.append(moment)
        except (KeyError, TypeError, ValueError) as err:
            _LOGGER.warning("Pomijam niepoprawne zapisane dane Pstryk: %s", err)
            self._slots, self._usage_days = [], []

    async def async_flush(self) -> None:
        """Natychmiastowy zapis (przy wyładowaniu integracji)."""
        await self._store.async_save(self._data_to_store())

    def _save(self) -> None:
        self._store.async_delay_save(self._data_to_store, 10)

    def _data_to_store(self) -> dict:
        return {
            "slots": [_slot_to_dict(s) for s in self._slots],
            "last_fetch": self._last_fetch.isoformat() if self._last_fetch else None,
            "usage": [d.as_dict() for d in self._usage_days],
            "last_usage_fetch": (
                self._last_usage_fetch.isoformat() if self._last_usage_fetch else None
            ),
            "requests": [t.isoformat() for t in self.api.request_log],
            "months": [d.as_dict() for d in self._year_months],
            "savings": self.savings.as_dict(),
            "last_year_fetch": (
                self._last_year_fetch.isoformat() if self._last_year_fetch else None
            ),
            "reserve": (
                {
                    "value": self.reserve,
                    "until": self.reserve_until.isoformat() if self.reserve_until else None,
                    "charge": self.reserve_charge,
                }
                if self.reserve is not None
                else None
            ),
        }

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

    def _state_unit(self, entity_id: str) -> tuple[float | None, str | None]:
        state = self.hass.states.get(entity_id)
        if state is None or state.state in (STATE_UNKNOWN, STATE_UNAVAILABLE):
            return None, None
        try:
            return float(state.state), state.attributes.get("unit_of_measurement")
        except ValueError:
            return None, None

    def read_phase_amps(self) -> list[float | None]:
        """Prądy faz z licznika (czujniki prądu A albo mocy W/kW)."""
        return [
            to_amps(*self._state_unit(e), self.grid_voltage) for e in self.phase_entities
        ]

    def read_voltages(self) -> list[float | None]:
        return [self._read_number(e) for e in self.voltage_entities]

    def storm_active(self) -> bool:
        """Czy aktywne jest ostrzeżenie (np. burzowe) podnoszące rezerwę."""
        if not self.storm_entity:
            return False
        state = self.hass.states.get(self.storm_entity)
        if state is None:
            return False
        value = str(state.state).lower()
        if value in ("off", "0", "0.0", "unknown", "unavailable", "none", "", "false", "brak"):
            return False
        return True

    def compute_grid_limit(self, mode: Mode | None) -> GridLimit:
        charging_w = 0.0
        if mode == Mode.CHARGE and self.battery_power_entity:
            power = self._read_number(self.battery_power_entity, "kW")
            if power is not None:
                charging_w = abs(power) * 1000
        return grid_charge_limit(
            self.read_phase_amps(),
            self.fuse_amps,
            self.grid_voltage,
            self.fuse_margin,
            charging_w,
            self.cfg.charge_power_kw * 1000,
        )

    def _pv_surplus_kw(self, pv_kw: float | None) -> float | None:
        """Produkcja PV − zużycie domu (kW); None bez obu pomiarów."""
        load = self._read_number(self.load_power_entity, "kW")
        if pv_kw is None or load is None:
            return None
        return pv_kw - load

    def _pv_flags_changed(self) -> bool:
        power = self._read_number(self.pv_power_entity, "kW")
        if update_pv_flag(self._pv_producing, power, self.cfg) != self._pv_producing:
            return True
        sufficient = update_pv_sufficient(
            self._pv_sufficient, self._pv_surplus_kw(power), self.cfg
        )
        return sufficient is not None and sufficient != self._pv_sufficient

    def read_pv(self) -> PvState:
        """Bieżąca produkcja i prognoza PV."""
        power = self._read_number(self.pv_power_entity, "kW")
        self._pv_producing = update_pv_flag(self._pv_producing, power, self.cfg)
        surplus = self._pv_surplus_kw(power)
        sufficient = update_pv_sufficient(self._pv_sufficient, surplus, self.cfg)
        self._pv_sufficient = bool(sufficient)
        return PvState(
            power_kw=power,
            producing=self._pv_producing,
            sufficient=sufficient,
            surplus_kw=surplus,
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
        own = [s for s in self._slots if s.source == self.price_source]
        if not own or self._last_fetch is None:
            return True
        if not any(s.contains(now) and s.buy is not None for s in own):
            return True
        if now - self._last_fetch > timedelta(hours=MAX_DATA_AGE_HOURS):
            return True
        local = dt_util.as_local(now)
        if local.hour >= TOMORROW_PRICES_HOUR:
            tomorrow = local.date() + timedelta(days=1)
            has_tomorrow = any(
                dt_util.as_local(s.start).date() == tomorrow and s.buy is not None
                for s in own
            )
            return not has_tomorrow
        return False

    # ------------------------------------------------------------- planowanie
    def _effective_cfg(self, now: datetime) -> tuple[PlannerConfig, bool, bool]:
        """Konfiguracja z podniesioną rezerwą (burza, zima, usługa set_reserve)."""
        cfg = self.cfg
        reserve = cfg.min_soc
        storm = self.storm_active()
        if storm:
            reserve = max(reserve, self.storm_reserve)
        winter = (
            self.winter_min_soc > cfg.min_soc
            and dt_util.as_local(now).month in WINTER_MONTHS
        )
        if winter:
            reserve = max(reserve, self.winter_min_soc)
        if self.reserve is not None:
            if self.reserve_until is not None and now >= self.reserve_until:
                self.reserve = None
                self.reserve_until = None
                self.reserve_charge = False
                self._save()
            else:
                reserve = max(reserve, self.reserve)
        reserve = min(reserve, cfg.max_soc - 1)
        if reserve != cfg.min_soc:
            cfg = replace(cfg, min_soc=reserve)
        return cfg, storm, winter

    def _current_month(self, usage: UsageSummary | None) -> DayUsage | None:
        if usage is None:
            return None
        today = dt_util.now().date()
        return DayUsage(
            day=today.replace(day=1),
            import_kwh=usage.month_import_kwh,
            export_kwh=usage.month_export_kwh,
            cost=usage.month_cost,
            export_value=usage.month_export_value,
        )

    def _deposit(self, usage: UsageSummary | None) -> DepositStatus:
        return deposit_status(
            self._year_months,
            self._current_month(usage),
            dt_util.now().date(),
            self.settlement,
            self.deposit_mode,
            self.deposit_margin,
            self.tariff,
        )

    def _pv_kwh(self, horizon: list[PriceSlot], now: datetime, pv: PvState) -> tuple[dict, str]:
        """Prognoza PV (kWh) dla przedziałów planu i jej źródło."""
        tz = dt_util.get_default_time_zone()
        out: dict[datetime, float] = {}
        if self._pv_hourly:
            for s in horizon:
                total = 0.0
                hour = s.start.replace(minute=0, second=0, microsecond=0)
                while hour < s.end:
                    total += self._pv_hourly.get(hour, 0.0)
                    hour += timedelta(hours=1)
                factor = self.pv_correction[dt_util.as_local(s.start).month - 1]
                out[s.start] = total * min(1.0, s.hours) * factor
            return out, "energy_forecast"
        today = dt_util.as_local(now).date()
        hourly: dict[datetime, float] = {}
        lat, lon = self.hass.config.latitude, self.hass.config.longitude
        for offset, total in ((0, pv.forecast_today_kwh), (1, pv.forecast_tomorrow_kwh)):
            if not total or total <= 0:
                continue
            day = today + timedelta(days=offset)
            shape = spread_daily(day, 1.0, lat, lon)
            if offset == 0:
                # Prognoza „na dziś” to produkcja pozostała do końca dnia
                shape = {t: w for t, w in shape.items() if t + timedelta(hours=1) > now}
            norm = sum(shape.values())
            if norm <= 0:
                continue
            for t, w in shape.items():
                hourly[t] = hourly.get(t, 0.0) + total * w / norm
        if not hourly:
            return out, "none"
        for s in horizon:
            hour = s.start.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
            factor = self.pv_correction[s.start.astimezone(tz).month - 1]
            out[s.start] = hourly.get(hour, 0.0) * min(1.0, s.hours) * factor
        return out, "daily_sensors"

    def _energy_context(
        self, slots: list[PriceSlot], now: datetime, pv: PvState, deposit: DepositStatus
    ) -> EnergyContext:
        tz = dt_util.get_default_time_zone()
        horizon = [s for s in slots if s.end > now and s.buy is not None]
        buy, sell = cash_prices(
            horizon,
            self.settlement,
            deposit.covers,
            self.cfg.export_allowed,
            self.tariff,
            tz,
        )
        load: dict[datetime, float] = {}
        if self._profile is not None:
            for s in horizon:
                temp = self._temps.get(s.start.replace(minute=0, second=0, microsecond=0))
                load[s.start] = self._profile.kwh(s.start.astimezone(tz), s.hours, temp)
            load_source = "history"
        elif self.cfg.avg_load_kw > 0:
            load_source = "average"
        else:
            load_source = "default"
        pv_kwh, pv_source = self._pv_kwh(horizon, now, pv)
        return EnergyContext(
            load_kwh=load,
            pv_kwh=pv_kwh,
            cash_buy={s.start: b for s, b in zip(horizon, buy, strict=True)},
            cash_sell={s.start: v for s, v in zip(horizon, sell, strict=True)},
            default_load_kw=DEFAULT_LOAD_KW,
            deposit_covered=deposit.covers,
            full_coverage=deposit.covers and self.settlement == SETTLEMENT_PSTRYK,
            load_source=load_source,
            pv_source=pv_source,
        )

    def priced_slots(self) -> list[PriceSlot]:
        """Ceny z poprawką na strefową taryfę dystrybucyjną."""
        return apply_tariff(self._slots, self.tariff, dt_util.get_default_time_zone())

    def _build(self) -> PstrykData:
        now = dt_util.utcnow()
        soc = self.read_soc()
        pv = self.read_pv()
        cfg, storm, winter = self._effective_cfg(now)
        self._discharge_locked = update_discharge_lock(self._discharge_locked, soc, cfg)
        slots = self.priced_slots()
        usage = None
        year = None
        today = dt_util.now().date()
        if self._usage_days:
            usage = summarize(
                self._usage_days,
                today,
                calendar.monthrange(today.year, today.month)[1],
            )
        if self._year_months or usage is not None:
            year = summarize_year(self._year_months, today, usage)
        deposit = self._deposit(usage)
        energy = None
        if cfg.threshold_mode == THRESHOLD_ENERGY:
            energy = self._energy_context(slots, now, pv, deposit)
        planned = make_plan(slots, now, soc, cfg, self._discharge_locked, pv, energy)
        if (
            self.reserve is not None
            and self.reserve_charge
            and soc is not None
            and soc < min(self.reserve, cfg.max_soc) - 1
            and not pv.sufficient
            and planned.current is not None
        ):
            planned = replace(
                planned,
                mode=Mode.CHARGE,
                target_soc=min(self.reserve, cfg.max_soc),
                reason=(
                    f"Rezerwa awaryjna: doładowanie z sieci do {self.reserve:.0f}% "
                    f"(SoC {soc:.0f}%)"
                ),
            )
        if energy is not None:
            planned.extra = {
                "load_source": energy.load_source,
                "pv_source": energy.pv_source,
            }
        plan = apply_override(planned, self.override, soc, cfg, self._discharge_locked)
        self._outage = grid_outage(self.read_voltages(), OUTAGE_VOLTAGE)
        if self._outage:
            plan = outage_plan(plan, soc)
        plan = apply_dwell(
            plan,
            self._last_mode,
            self._last_mode_change,
            now,
            self.mode_min_minutes,
            soc,
            cfg,
            urgent=self.override not in (None, "", "plan") or self._discharge_locked,
        )
        if plan.mode != self._last_mode:
            self._last_mode = plan.mode
            self._last_mode_change = now
        current = plan.current
        price = current.buy if current else None
        self._surplus = update_surplus(
            self._surplus, soc, pv.producing, price, self.surplus_on, self.surplus_off
        )
        grid_limit = self._throttled_limit(plan.mode, now)
        self._update_savings(price)
        return PstrykData(
            slots=slots,
            plan=plan,
            soc=soc,
            last_fetch=self._last_fetch,
            plan_config=self.cfg,
            pv=pv,
            planned_mode=planned.mode.value,
            override=self.override,
            usage=usage,
            year=year,
            last_usage_fetch=self._last_usage_fetch,
            api_requests_last_hour=self.api.requests_last_hour(),
            window_hours=self.window_hours,
            grid_limit=grid_limit,
            battery_voltage=self.battery_voltage,
            surplus=self._surplus,
            surplus_kw=surplus_power(
                pv.power_kw, self._read_number(self.load_power_entity, "kW")
            ),
            outage=self._outage,
            storm_active=storm,
            effective_min_soc=cfg.min_soc,
            savings=replace(self.savings),
            mode_since=self._last_mode_change,
            deposit=deposit,
            reserve=self.reserve,
            reserve_until=self.reserve_until,
            winter_reserve=winter,
            offpeak=is_offpeak(self.tariff.kind, dt_util.now()),
            price_source=current.source if current else self.price_source,
            load_profile=self._profile,
            pv_forecast_kwh=energy.pv_kwh if energy else {},
        )

    def _throttled_limit(self, mode: Mode | None, now: datetime) -> GridLimit:
        raw = self.compute_grid_limit(mode)
        value = throttle_limit(
            self._published_limit,
            self._published_at,
            raw.limit_w,
            now,
            self.limit_step_w,
            self.limit_interval_min,
        )
        if value != self._published_limit:
            self._published_limit = value
            self._published_at = now
        return GridLimit(limit_w=value, headroom_w=raw.headroom_w, measured=raw.measured)

    def _update_savings(self, price: float | None) -> None:
        if not (self.load_energy_entity and self.grid_energy_entity):
            return
        self.savings.add(
            self._read_number(self.load_energy_entity, "kWh"),
            self._read_number(self.grid_energy_entity, "kWh"),
            price,
            dt_util.now().date(),
        )
        self._save()

    def _needs_usage(self, now: datetime) -> bool:
        if self._last_usage_attempt and now - self._last_usage_attempt < timedelta(
            minutes=USAGE_INTERVAL_MINUTES - 5
        ):
            return False
        if self._last_usage_fetch is None:
            return True
        if dt_util.as_local(self._last_usage_fetch).date() != dt_util.now().date():
            return True
        return now - self._last_usage_fetch >= timedelta(minutes=USAGE_INTERVAL_MINUTES - 5)

    def _needs_year(self, now: datetime) -> bool:
        if self._last_year_attempt and now - self._last_year_attempt < timedelta(hours=1):
            return False
        if self._last_year_fetch is None:
            return True
        last = dt_util.as_local(self._last_year_fetch)
        local = dt_util.as_local(now)
        if (last.year, last.month) != (local.year, local.month):
            return True  # nowy miesiąc – zamknięty miesiąc ma już pełne dane
        return now - self._last_year_fetch >= timedelta(hours=YEAR_INTERVAL_HOURS)

    async def _fetch_year(self, now: datetime) -> None:
        self._last_year_attempt = now
        today = dt_util.now().date()
        # 12 miesięcy wstecz: podsumowanie roku i bilans depozytu prosumenckiego
        first = today.replace(day=1)
        for _ in range(DEPOSIT_MONTHS - 1):
            first = (first - timedelta(days=1)).replace(day=1)
        start = dt_util.start_of_local_day(min(first, today.replace(month=1, day=1)))
        nxt = (today.replace(day=28) + timedelta(days=4)).replace(day=1)
        end = dt_util.start_of_local_day(nxt)
        months = await self.api.async_get_monthly_usage(
            start, end, dt_util.get_default_time_zone()
        )
        if months:
            self._year_months = months
            self._last_year_fetch = now

    async def _fetch_pse(self, now: datetime) -> bool:
        """Ceny z RCE PSE (źródło podstawowe albo awaryjne). Zwraca True, gdy pobrano."""
        self._last_pse_attempt = now
        today = dt_util.now().date()
        tz = dt_util.get_default_time_zone()
        rce = await async_fetch_rce(self.session, [today, today + timedelta(days=1)])
        slots = build_slots(rce, self.tariff, self.pse_adder, self.pse_sell_factor, tz)
        if not slots:
            return False
        self._merge_slots(slots, prefer_existing=self.price_source != SOURCE_PSE)
        if self.price_source == SOURCE_PSE:
            self._last_fetch = now
        return True

    def _merge_slots(self, slots: list[PriceSlot], prefer_existing: bool = False) -> None:
        """Łączy nowe przedziały z zapisanymi (np. wczorajszymi), nadpisując stare dane.

        `prefer_existing` – nie nadpisuje cen Pstryka cenami awaryjnymi z PSE.
        """
        start = dt_util.start_of_local_day()
        merged = {s.start: s for s in self._slots if s.end > start}
        for slot in slots:
            old = merged.get(slot.start)
            if prefer_existing and old is not None and old.buy is not None and old.source != "pse":
                continue
            merged[slot.start] = slot
        self._slots = sorted(merged.values(), key=lambda s: s.start)

    def _pse_due(self, now: datetime) -> bool:
        return self._last_pse_attempt is None or now - self._last_pse_attempt >= timedelta(
            minutes=MIN_FETCH_INTERVAL_MINUTES
        )

    async def _fetch_prices(self, now: datetime) -> None:
        self._last_attempt = now
        if self.price_source == SOURCE_PSE:
            try:
                ok = await self._fetch_pse(now)
            except PseError as err:
                if not self._slots:
                    raise UpdateFailed(str(err)) from err
                _LOGGER.warning("%s – używam zapisanych cen", err)
                return
            if not ok and not self._slots:
                raise UpdateFailed("API PSE nie zwróciło cen")
            self._blocked_until = None
            return
        start = dt_util.start_of_local_day()
        end = dt_util.start_of_local_day(start.date() + timedelta(days=2))
        slots = await self.api.async_get_prices(start, end)
        if not slots:
            if not self._slots:
                raise UpdateFailed("API Pstryk zwróciło pustą listę cen")
            return
        self._merge_slots(slots)
        self._last_fetch = now
        self._blocked_until = None

    async def _fetch_usage(self, now: datetime) -> None:
        self._last_usage_attempt = now
        today = dt_util.now().date()
        yesterday = today - timedelta(days=1)
        first = min(today.replace(day=1), yesterday)
        start = dt_util.start_of_local_day(first)
        end = dt_util.start_of_local_day(today + timedelta(days=1))
        days = await self.api.async_get_daily_usage(
            start, end, dt_util.get_default_time_zone()
        )
        if days:
            self._usage_days = days
            self._last_usage_fetch = now

    async def async_refresh_prices(self) -> None:
        """Ręczne odświeżenie cen (przycisk) – z poszanowaniem limitu API."""
        if self.price_source == SOURCE_PSE:
            try:
                await self._fetch_pse(dt_util.utcnow())
            except PseError as err:
                raise HomeAssistantError(str(err)) from err
            self._save()
            self.async_recompute()
            return
        if not self.api.budget_left():
            raise HomeAssistantError(
                "Wykorzystano limit 3 zapytań na godzinę do API Pstryk – spróbuj później"
            )
        try:
            await self._fetch_prices(dt_util.utcnow())
        except PstrykAuthError as err:
            self.config_entry.async_start_reauth(self.hass)
            raise HomeAssistantError(str(err)) from err
        except PstrykError as err:
            raise HomeAssistantError(f"Nie udało się pobrać cen: {err}") from err
        self._save()
        self.async_recompute()

    @callback
    def async_set_override(self, value: str) -> None:
        """Ustawia tryb ręczny (select)."""
        self.override = value
        self.async_recompute()

    # --------------------------------------------------------------- lifecycle
    async def _async_update_data(self) -> PstrykData:
        now = dt_util.utcnow()
        changed = False
        if self._needs_fetch(now):
            try:
                await self._fetch_prices(now)
                changed = True
            except PstrykAuthError as err:
                raise ConfigEntryAuthFailed(str(err)) from err
            except PstrykRateLimitError as err:
                self._blocked_until = now + timedelta(seconds=err.retry_after)
                if not self._slots and not self.pse_fallback:
                    raise UpdateFailed(str(err)) from err
                _LOGGER.warning("%s – używam zapisanych cen", err)
            except PstrykError as err:
                if not self._slots and not self.pse_fallback:
                    raise UpdateFailed(str(err)) from err
                _LOGGER.warning("Nie udało się pobrać cen (%s) – używam zapisanych", err)
        if await self._async_fallback(now):
            changed = True
        if not self._slots:
            raise UpdateFailed("Brak cen energii (API Pstryk i PSE niedostępne)")
        await self._async_refresh_forecasts(now)
        if not self.has_api:
            if changed:
                self._save()
            return self._build()
        # Dane z licznika mają niższy priorytet: zostawiamy 1 wolne zapytanie na ceny
        if self._needs_usage(now) and self.api.budget_left(reserve=1):
            try:
                await self._fetch_usage(now)
                changed = True
            except PstrykAuthError as err:
                raise ConfigEntryAuthFailed(str(err)) from err
            except PstrykError as err:
                _LOGGER.warning("Nie udało się pobrać danych z licznika: %s", err)
        # Podsumowanie roczne – najniższy priorytet, raz na 12 h
        if (
            not self._needs_usage(now)
            and self._needs_year(now)
            # Zawsze zostawiamy 1 wolne zapytanie na ceny (np. ceny na jutro)
            and self.api.budget_left(reserve=1)
        ):
            try:
                await self._fetch_year(now)
                changed = True
            except PstrykAuthError as err:
                raise ConfigEntryAuthFailed(str(err)) from err
            except PstrykError as err:
                _LOGGER.warning("Nie udało się pobrać danych rocznych: %s", err)
        if changed:
            self._save()
        return self._build()

    def _missing_prices(self, now: datetime) -> bool:
        """Brak ceny na teraz albo (po 13:00) brak cen na jutro."""
        if not any(s.contains(now) and s.buy is not None for s in self._slots):
            return True
        local = dt_util.as_local(now)
        if local.hour < TOMORROW_PRICES_HOUR + 1:
            return False
        tomorrow = local.date() + timedelta(days=1)
        return not any(
            dt_util.as_local(s.start).date() == tomorrow and s.buy is not None
            for s in self._slots
        )

    async def _async_fallback(self, now: datetime) -> bool:
        """Awaryjne ceny z RCE PSE, gdy API Pstryka nie dostarczyło cen."""
        if (
            self.price_source != SOURCE_PSTRYK
            or not self.pse_fallback
            or not self._missing_prices(now)
            or not self._pse_due(now)
        ):
            return False
        try:
            ok = await self._fetch_pse(now)
        except PseError as err:
            _LOGGER.debug("Awaryjne ceny PSE niedostępne: %s", err)
            return False
        if ok:
            _LOGGER.info("Brak cen z API Pstryk – używam cen wyliczonych z RCE PSE")
        return ok

    # --------------------------------------------------------------- prognozy
    async def _async_refresh_forecasts(self, now: datetime) -> None:
        """Profil zużycia (co kilka godzin), prognoza pogody i PV (co godzinę)."""
        if self.cfg.threshold_mode != THRESHOLD_ENERGY:
            return
        if self._profile_at is None or now - self._profile_at >= timedelta(
            hours=LOAD_PROFILE_INTERVAL_HOURS
        ):
            self._profile_at = now
            try:
                self._profile = await self._async_load_profile(now) or self._profile
            except Exception as err:  # noqa: BLE001 – brak historii nie może blokować planu
                _LOGGER.debug("Nie udało się zbudować profilu zużycia: %s", err)
        if self._forecast_at is not None and now - self._forecast_at < timedelta(
            minutes=FORECAST_INTERVAL_MINUTES
        ):
            return
        self._forecast_at = now
        if self.weather_entity:
            try:
                self._temps = await self._async_weather_temps()
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("Brak prognozy temperatury: %s", err)
        if self.pv_forecast_energy:
            try:
                self._pv_hourly = await self._async_pv_forecast()
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("Brak godzinowej prognozy PV: %s", err)

    async def _async_load_profile(self, now: datetime) -> LoadProfile | None:
        """Godzinowy profil zużycia domu ze statystyk (recorder)."""
        energy_id = self.load_energy_entity
        power_id = self.load_power_entity
        source = energy_id or power_id
        if not source or "recorder" not in self.hass.config.components:
            return None
        from homeassistant.components.recorder import get_instance  # noqa: PLC0415
        from homeassistant.components.recorder.statistics import (  # noqa: PLC0415
            statistics_during_period,
        )

        ids = {source}
        if self.outdoor_temp_entity:
            ids.add(self.outdoor_temp_entity)
        start = now - timedelta(days=self.load_history_days)
        stats = await get_instance(self.hass).async_add_executor_job(
            statistics_during_period,
            self.hass,
            start,
            now,
            ids,
            "hour",
            {"energy": "kWh", "power": "kW", "temperature": "°C"},
            {"change", "mean"},
        )
        tz = dt_util.get_default_time_zone()

        def rows(entity: str, key: str) -> list[tuple[datetime, float]]:
            out = []
            for row in stats.get(entity, []):
                value = row.get(key)
                begin = row.get("start")
                if value is None or begin is None:
                    continue
                if isinstance(begin, (int, float)):
                    begin = dt_util.utc_from_timestamp(begin)
                out.append((begin.astimezone(tz), float(value)))
            return out

        energy = rows(source, "change" if energy_id else "mean")
        temps = rows(self.outdoor_temp_entity, "mean") if self.outdoor_temp_entity else None
        return build_profile(energy, temps, self.hp_kw_per_deg)

    async def _async_weather_temps(self) -> dict[datetime, float]:
        """Godzinowa prognoza temperatury (weather.get_forecasts)."""
        response = await self.hass.services.async_call(
            "weather",
            "get_forecasts",
            {"entity_id": self.weather_entity, "type": "hourly"},
            blocking=True,
            return_response=True,
        )
        out: dict[datetime, float] = {}
        for item in (response or {}).get(self.weather_entity, {}).get("forecast", []):
            moment = dt_util.parse_datetime(str(item.get("datetime")))
            temp = item.get("temperature")
            if moment is None or temp is None:
                continue
            out[dt_util.as_utc(moment).replace(minute=0, second=0, microsecond=0)] = float(temp)
        return out

    async def _async_pv_forecast(self) -> dict[datetime, float]:
        """Godzinowa prognoza PV z integracji prognoz ustawionych w panelu Energia."""
        from homeassistant.components.energy.data import (  # noqa: PLC0415
            async_get_manager,
        )

        manager = await async_get_manager(self.hass)
        ids: set[str] = set()
        for src in (manager.data or {}).get("energy_sources", []):
            if src.get("type") == "solar":
                ids.update(src.get("config_entry_solar_forecast") or [])
        forecasts = []
        for entry_id in ids:
            entry = self.hass.config_entries.async_get_entry(entry_id)
            if entry is None:
                continue
            integration = await async_get_integration(self.hass, entry.domain)
            platform = await integration.async_get_platform("energy")
            fc = await platform.async_get_solar_forecast(self.hass, entry_id)
            if fc:
                forecasts.append(fc.get("wh_hours") or {})
        return merge_wh_hours(forecasts)

    # ---------------------------------------------------------------- usługi
    @callback
    def async_set_reserve(
        self, value: float, until: datetime | None, charge: bool = False
    ) -> None:
        """Tymczasowa rezerwa magazynu (np. przed burzą)."""
        self.reserve = max(0.0, min(100.0, float(value)))
        self.reserve_until = until
        self.reserve_charge = charge
        self._save()
        self.async_recompute()

    @callback
    def async_clear_reserve(self) -> None:
        self.reserve = None
        self.reserve_until = None
        self.reserve_charge = False
        self._save()
        self.async_recompute()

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

        if self.storm_entity:
            watched_extra = [self.storm_entity]
        else:
            watched_extra = []
        if watched_extra:

            @callback
            def _storm_changed(event: Event[EventStateChangedData]) -> None:
                self.async_recompute()

            entry.async_on_unload(
                async_track_state_change_event(self.hass, watched_extra, _storm_changed)
            )

        if self.phase_entities:

            @callback
            def _phase_changed(event: Event[EventStateChangedData]) -> None:
                # Pomiary faz zmieniają się co sekundę – przeliczamy tylko, gdy limit
                # ładowania zmieni się o co najmniej 100 W.
                if self.data is None:
                    return
                before = self._published_limit
                self._throttled_limit(self.data.plan.mode, dt_util.utcnow())
                if self._published_limit != before:
                    self.async_recompute()

            entry.async_on_unload(
                async_track_state_change_event(
                    self.hass, self.phase_entities, _phase_changed
                )
            )

        if self.voltage_entities:

            @callback
            def _voltage_changed(event: Event[EventStateChangedData]) -> None:
                if grid_outage(self.read_voltages(), OUTAGE_VOLTAGE) != self._outage:
                    self.async_recompute()

            entry.async_on_unload(
                async_track_state_change_event(
                    self.hass, self.voltage_entities, _voltage_changed
                )
            )

        energy = [e for e in (self.load_energy_entity, self.grid_energy_entity) if e]
        if len(energy) == 2:

            @callback
            def _energy_changed(event: Event[EventStateChangedData]) -> None:
                cur = self.data.plan.current if self.data else None
                self._update_savings(cur.buy if cur else None)

            entry.async_on_unload(
                async_track_state_change_event(self.hass, energy, _energy_changed)
            )

        if self.pv_power_entity:

            @callback
            def _pv_changed(event: Event[EventStateChangedData]) -> None:
                # Moc PV zmienia się co kilka sekund – przeliczamy tylko, gdy panele
                # zaczynają lub przestają produkować.
                if self._pv_flags_changed():
                    self.async_recompute()

            pv_watch = [self.pv_power_entity]
            if self.load_power_entity:
                pv_watch.append(self.load_power_entity)
            entry.async_on_unload(
                async_track_state_change_event(self.hass, pv_watch, _pv_changed)
            )


def _dt(value: str | None) -> datetime | None:
    return dt_util.parse_datetime(value) if value else None


_SLOT_FIELDS = (
    "buy",
    "sell",
    "is_cheap",
    "is_expensive",
    "net",
    "tge",
    "dist",
    "service",
    "vat",
    "excise",
    "source",
)


def _slot_to_dict(slot: PriceSlot) -> dict:
    data = {f: getattr(slot, f) for f in _SLOT_FIELDS}
    data["start"] = slot.start.isoformat()
    data["end"] = slot.end.isoformat()
    return data


def _slot_from_dict(data: dict) -> PriceSlot:
    return PriceSlot(
        start=dt_util.parse_datetime(data["start"]),
        end=dt_util.parse_datetime(data["end"]),
        **{f: data[f] for f in _SLOT_FIELDS if data.get(f) is not None},
    )
