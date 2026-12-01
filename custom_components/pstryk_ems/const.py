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
CONF_EXPORT_ALLOWED = "export_allowed"
CONF_WINDOW_HOURS = "window_hours"

# Sposoby wyznaczania progów taniej/drogiej energii
THRESHOLD_FLAGS = "flags"  # flagi is_cheap / is_expensive od Pstryka
THRESHOLD_ABSOLUTE = "absolute"  # stałe progi w PLN/kWh
THRESHOLD_RELATIVE = "relative"  # X% najtańszych / najdroższych godzin

# Zachowanie w godzinach "pośrednich" (ani tanio, ani drogo)
IDLE_HOLD = "hold"  # dom z sieci, magazyn czeka na drogie godziny
IDLE_AUTO = "auto"  # normalna praca falownika (autokonsumpcja)
IDLE_SMART = "smart"  # magazyn w pośrednich tylko nadwyżką energii, gdy się opłaca

DEFAULT_OPTIONS: dict = {
    CONF_THRESHOLD_MODE: THRESHOLD_FLAGS,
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
    CONF_EXPORT_ALLOWED: True,
    CONF_WINDOW_HOURS: 3,
}

ENTITY_OPTIONS = (
    "soc_entity",
    "pv_power_entity",
    "pv_forecast_today_entity",
    "pv_forecast_tomorrow_entity",
)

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
