"""Stałe integracji Pstryk Energy Manager."""

from __future__ import annotations

DOMAIN = "pstryk_ems"
MANUFACTURER = "Pstryk"

API_BASE_URL = "https://api.pstryk.pl/integrations/meter-data/unified-metrics/"
API_TIMEOUT = 30
# Regulamin API Pstryk: maksymalnie 3 zapytania na godzinę
API_MAX_REQUESTS_PER_HOUR = 3

PRICE_UNIT = "PLN/kWh"

# --- Klucze konfiguracji -------------------------------------------------------
CONF_API_KEY = "api_key"

CONF_THRESHOLD_MODE = "threshold_mode"
CONF_CHEAP_PRICE = "cheap_price"
CONF_EXPENSIVE_PRICE = "expensive_price"
CONF_CHEAP_PERCENT = "cheap_percent"
CONF_EXPENSIVE_PERCENT = "expensive_percent"
CONF_SOC_ENTITY = "soc_entity"
CONF_MIN_SOC = "min_soc"
CONF_MAX_SOC = "max_soc"
CONF_SOC_HYSTERESIS = "soc_hysteresis"
CONF_CAPACITY_KWH = "capacity_kwh"
CONF_CHARGE_POWER_KW = "charge_power_kw"
CONF_AVG_LOAD_KW = "avg_load_kw"
CONF_EFFICIENCY = "efficiency"
CONF_MIN_SPREAD = "min_spread"
CONF_IDLE_MODE = "idle_mode"
CONF_PV_POWER_ENTITY = "pv_power_entity"
CONF_PV_FORECAST_TODAY_ENTITY = "pv_forecast_today_entity"
CONF_PV_FORECAST_TOMORROW_ENTITY = "pv_forecast_tomorrow_entity"
CONF_PV_MIN_POWER_KW = "pv_min_power_kw"
CONF_PV_BATTERY_SHARE = "pv_battery_share"
CONF_PV_SUFFICIENT_MARGIN = "pv_sufficient_margin_kw"
CONF_EXPORT_ALLOWED = "export_allowed"
CONF_WINDOW_HOURS = "window_hours"
# Koszt zużycia magazynu
CONF_CYCLE_COST = "cycle_cost"
# Przyłącze i licznik
CONF_PHASE_ENTITIES = "phase_entities"
CONF_FUSE_AMPS = "fuse_amps"
CONF_GRID_VOLTAGE = "grid_voltage"
CONF_FUSE_MARGIN = "fuse_margin"
CONF_BATTERY_POWER_ENTITY = "battery_power_entity"
CONF_BATTERY_VOLTAGE = "battery_voltage"
CONF_GRID_VOLTAGE_ENTITIES = "grid_voltage_entities"
# Nadwyżka PV
CONF_LOAD_POWER_ENTITY = "load_power_entity"
CONF_SURPLUS_ON_SOC = "surplus_on_soc"
CONF_SURPLUS_OFF_SOC = "surplus_off_soc"
# Oszczędności
CONF_LOAD_ENERGY_ENTITY = "load_energy_entity"
CONF_GRID_ENERGY_ENTITY = "grid_energy_entity"
# Rezerwa awaryjna
CONF_STORM_ENTITY = "storm_entity"
CONF_STORM_RESERVE = "storm_reserve"
# Ochrona falownika (pamięć ustawień, przełączenia przekaźnika)
CONF_MODE_MIN_MINUTES = "mode_min_minutes"
CONF_LIMIT_STEP_W = "limit_step_w"
CONF_LIMIT_INTERVAL_MIN = "limit_interval_min"
# Źródło cen (wpis integracji)
CONF_PRICE_SOURCE = "price_source"
SOURCE_PSTRYK = "pstryk"  # API Pstryka (z awaryjnym wyliczeniem z RCE PSE)
SOURCE_PSE = "pse"  # cena liczona z RCE PSE + marża sprzedawcy + dystrybucja + VAT
# Taryfa dystrybucyjna i rozliczenie
CONF_DIST_TARIFF = "dist_tariff"
CONF_DIST_PEAK = "dist_peak"
CONF_DIST_OFF = "dist_off"
CONF_DIST_BASE = "dist_base"
CONF_VAT = "vat"
CONF_PSE_ADDER = "pse_adder"
CONF_PSE_SELL_FACTOR = "pse_sell_factor"
CONF_PSE_FALLBACK = "pse_fallback"
CONF_SETTLEMENT = "settlement"
CONF_DEPOSIT_COVERS = "deposit_covers"
CONF_DEPOSIT_MARGIN = "deposit_margin"
# Prognozy zużycia i produkcji
CONF_WEATHER_ENTITY = "weather_entity"
CONF_OUTDOOR_TEMP_ENTITY = "outdoor_temp_entity"
CONF_HP_KW_PER_DEG = "hp_kw_per_deg"
CONF_LOAD_HISTORY_DAYS = "load_history_days"
CONF_PV_FORECAST_ENERGY = "pv_forecast_energy"
CONF_PV_CORRECTION = "pv_correction"
CONF_DISCHARGE_POWER_KW = "discharge_power_kw"
CONF_WINTER_MIN_SOC = "winter_min_soc"

TARIFF_API = "api"  # ceny z API zawierają już właściwą dystrybucję
TARIFF_G11 = "g11"
TARIFF_G12 = "g12"
TARIFF_G12W = "g12w"

SETTLEMENT_NONE = "none"  # bez rozliczania nadwyżek (oddana energia nic nie daje)
SETTLEMENT_NET_BILLING = "net_billing"  # depozyt pokrywa tylko część energetyczną
SETTLEMENT_PSTRYK = "pstryk"  # depozyt pokrywa cały rachunek, nadwyżka nie jest wypłacana

DEPOSIT_AUTO = "auto"
DEPOSIT_YES = "yes"
DEPOSIT_NO = "no"

# Sposoby wyznaczania progów taniej/drogiej energii
THRESHOLD_FLAGS = "flags"  # flagi is_cheap / is_expensive od Pstryka
THRESHOLD_ABSOLUTE = "absolute"  # stałe progi w PLN/kWh
THRESHOLD_RELATIVE = "relative"  # X% najtańszych / najdroższych godzin
# Planer energetyczny: ile kWh potrzeba na droższe godziny i skąd je najtaniej wziąć
THRESHOLD_ENERGY = "energy"

# Zachowanie w godzinach "pośrednich" (ani tanio, ani drogo)
IDLE_HOLD = "hold"  # dom z sieci, magazyn czeka na drogie godziny
IDLE_AUTO = "auto"  # normalna praca falownika (autokonsumpcja)
IDLE_SMART = "smart"  # magazyn w pośrednich tylko nadwyżką energii, gdy się opłaca

DEFAULT_OPTIONS: dict = {
    CONF_THRESHOLD_MODE: THRESHOLD_ENERGY,
    CONF_CHEAP_PRICE: 0.50,
    CONF_EXPENSIVE_PRICE: 1.00,
    CONF_CHEAP_PERCENT: 25,
    CONF_EXPENSIVE_PERCENT: 25,
    CONF_SOC_ENTITY: None,
    CONF_MIN_SOC: 25,
    CONF_SOC_HYSTERESIS: 5,
    CONF_MAX_SOC: 100,
    CONF_CAPACITY_KWH: 0.0,
    CONF_CHARGE_POWER_KW: 0.0,
    CONF_AVG_LOAD_KW: 0.0,
    CONF_EFFICIENCY: 90,
    CONF_MIN_SPREAD: 0.10,
    CONF_IDLE_MODE: IDLE_SMART,
    CONF_PV_POWER_ENTITY: None,
    CONF_PV_FORECAST_TODAY_ENTITY: None,
    CONF_PV_FORECAST_TOMORROW_ENTITY: None,
    CONF_PV_MIN_POWER_KW: 0.3,
    CONF_PV_BATTERY_SHARE: 50,
    CONF_PV_SUFFICIENT_MARGIN: 0.5,
    CONF_EXPORT_ALLOWED: True,
    CONF_WINDOW_HOURS: 3,
    CONF_CYCLE_COST: 0.15,
    CONF_PHASE_ENTITIES: [],
    CONF_FUSE_AMPS: 20,
    CONF_GRID_VOLTAGE: 230,
    CONF_FUSE_MARGIN: 10,
    CONF_BATTERY_POWER_ENTITY: None,
    CONF_BATTERY_VOLTAGE: 51.2,
    CONF_GRID_VOLTAGE_ENTITIES: [],
    CONF_LOAD_POWER_ENTITY: None,
    CONF_SURPLUS_ON_SOC: 95,
    CONF_SURPLUS_OFF_SOC: 90,
    CONF_LOAD_ENERGY_ENTITY: None,
    CONF_GRID_ENERGY_ENTITY: None,
    CONF_STORM_ENTITY: None,
    CONF_STORM_RESERVE: 50,
    CONF_MODE_MIN_MINUTES: 0,
    CONF_LIMIT_STEP_W: 250,
    CONF_LIMIT_INTERVAL_MIN: 5,
    # Energa-Operator 2026, netto, wszystkie składniki zmienne (sieciowa, jakościowa,
    # OZE, kogeneracyjna, mocowa w strefach jej poboru uśredniona)
    CONF_DIST_TARIFF: TARIFF_API,
    CONF_DIST_PEAK: 0.4017,
    CONF_DIST_OFF: 0.0851,
    CONF_DIST_BASE: 0.3485,
    CONF_VAT: 23,
    CONF_PSE_ADDER: 0.08,
    CONF_PSE_SELL_FACTOR: 1.23,
    CONF_PSE_FALLBACK: True,
    CONF_SETTLEMENT: SETTLEMENT_PSTRYK,
    CONF_DEPOSIT_COVERS: DEPOSIT_AUTO,
    CONF_DEPOSIT_MARGIN: 10,
    CONF_WEATHER_ENTITY: None,
    CONF_OUTDOOR_TEMP_ENTITY: None,
    CONF_HP_KW_PER_DEG: 0.0,
    CONF_LOAD_HISTORY_DAYS: 21,
    CONF_PV_FORECAST_ENERGY: True,
    CONF_PV_CORRECTION: "100,100,100,100,100,100,100,100,100,100,100,100",
    CONF_DISCHARGE_POWER_KW: 0.0,
    CONF_WINTER_MIN_SOC: 0,
}

ENTITY_OPTIONS = (
    "soc_entity",
    "pv_power_entity",
    "pv_forecast_today_entity",
    "pv_forecast_tomorrow_entity",
    "battery_power_entity",
    "load_power_entity",
    "load_energy_entity",
    "grid_energy_entity",
    "storm_entity",
    "weather_entity",
    "outdoor_temp_entity",
)
MULTI_ENTITY_OPTIONS = ("phase_entities", "grid_voltage_entities")

# Napięcie (V), poniżej którego uznajemy, że w fazie nie ma sieci
OUTAGE_VOLTAGE = 150

# Jak często koordynator "budzi się" (przeliczenie planu, ewentualne pobranie cen)
UPDATE_INTERVAL_MINUTES = 15
# Po której godzinie (czasu lokalnego) spodziewamy się cen na jutro
TOMORROW_PRICES_HOUR = 13
# Maksymalny wiek danych, po którym i tak odświeżamy ceny (korekty po stronie Pstryka)
MAX_DATA_AGE_HOURS = 6
# Minimalny odstęp między zapytaniami do API (ochrona przed limitami)
MIN_FETCH_INTERVAL_MINUTES = 30
# Jak często pobierać dane z licznika (zużycie, koszty)
USAGE_INTERVAL_MINUTES = 60
# Dane miesięczne (podsumowania roczne) – zamknięte miesiące się nie zmieniają
YEAR_INTERVAL_HOURS = 12

# Ręczne sterowanie trybem magazynu
OVERRIDE_PLAN = "plan"
OVERRIDE_OPTIONS = [OVERRIDE_PLAN, "charge", "battery", "hold", "auto"]

STORAGE_VERSION = 1

# Miesiące, w których obowiązuje zimowa rezerwa magazynu
WINTER_MONTHS = (11, 12, 1, 2, 3)
# Jak często odświeżać profil zużycia z historii (recorder)
LOAD_PROFILE_INTERVAL_HOURS = 6
# Jak często odświeżać prognozę pogody i produkcji PV
FORECAST_INTERVAL_MINUTES = 60
# Ile miesięcy wstecz liczyć bilans depozytu prosumenckiego
DEPOSIT_MONTHS = 12
# Minimalna liczba miesięcy danych, by automatycznie ocenić depozyt
DEPOSIT_MIN_MONTHS = 6
# Domyślne zużycie domu, gdy nie ma historii ani ustawionej średniej (kW)
DEFAULT_LOAD_KW = 0.5

PSE_API_URL = "https://api.raporty.pse.pl/api/rce-pln"

SERVICE_GET_PLAN = "get_plan"
SERVICE_SET_RESERVE = "set_reserve"
SERVICE_CLEAR_RESERVE = "clear_reserve"
SERVICE_CHEAPEST_WINDOW = "cheapest_window"
