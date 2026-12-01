"""Testy funkcji: licznik, limity API, pamięć podręczna, tryb ręczny, przycisk."""

from datetime import date, timedelta

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.pstryk_ems.api import PstrykRateLimitError
from custom_components.pstryk_ems.const import API_BASE_URL, CONF_SOC_ENTITY
from custom_components.pstryk_ems.planner import (
    Mode,
    PlannerConfig,
    apply_override,
    cheapest_window,
    make_plan,
)
from custom_components.pstryk_ems.usage import (
    DayUsage,
    parse_daily_usage,
    summarize,
    summarize_year,
)

from .helpers import at, slots
from .test_init import DAY, _calls, _setup, api_payload


def usage_payload(start, days):
    frames = []
    for i, (kwh, cost) in enumerate(days):
        s = (start + timedelta(days=i)).astimezone(dt_util.UTC)
        frames.append({
            "start": s.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "end": (s + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "metrics": {
                "meter_values": {"energy_active_import_register": kwh,
                                 "energy_active_export_register": 0.0},
                "cost": {"energy_import_cost": cost, "energy_sold_value": 0.0},
            },
        })
    return {"frames": frames}


def test_parse_and_summarize_usage():
    tz = dt_util.get_time_zone("Europe/Warsaw")
    start = dt_util.as_utc(dt_util.parse_datetime("2026-12-01T00:00:00+01:00"))
    days = parse_daily_usage(usage_payload(start.astimezone(tz), [(10, 8.0), (12, 9.0), (4, 3.0)]), tz)
    assert [d.day for d in days] == [date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 3)]
    u = summarize(days, date(2026, 12, 3), 31)
    assert u.today.import_kwh == 4 and u.yesterday.cost == 9.0
    assert u.month_import_kwh == 26 and u.month_cost == 20.0
    assert u.month_cost_forecast == pytest.approx(8.5 * 31)
    assert u.month_avg_price == pytest.approx(20 / 26)


def test_cheapest_window():
    w, avg = cheapest_window(slots(DAY), at(0), 3)
    assert [s.start.hour for s in w] == [2, 3, 4] or [s.start.hour for s in w] == [1, 2, 3]
    assert avg == pytest.approx(min(sum(DAY[i:i + 3]) / 3 for i in range(22)))
    assert cheapest_window(slots(DAY), at(23), 3) is None


def test_apply_override_respects_soc():
    cfg = PlannerConfig(min_soc=25)
    plan = make_plan(slots(DAY), at(10), 50, cfg)
    assert apply_override(plan, "battery", 50, cfg).mode == Mode.BATTERY
    blocked = apply_override(plan, "battery", 20, cfg)
    assert blocked.mode == Mode.HOLD and "zablokowane" in blocked.reason
    assert apply_override(plan, "battery", None, cfg).mode == Mode.HOLD
    assert apply_override(plan, "charge", 100, cfg).mode == Mode.HOLD
    assert apply_override(plan, "plan", 50, cfg) is plan


async def test_api_budget_blocks_fourth_request(hass, warsaw, aioclient_mock, freezer):
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    from custom_components.pstryk_ems.api import PstrykApi

    aioclient_mock.get(API_BASE_URL, json=api_payload([0.5]))
    api = PstrykApi(async_get_clientsession(hass), "k")
    now = dt_util.utcnow()
    for _ in range(3):
        await api.async_get_prices(now, now + timedelta(hours=1))
    with pytest.raises(PstrykRateLimitError):
        await api.async_get_prices(now, now + timedelta(hours=1))
    assert aioclient_mock.call_count == 3
    assert not api.budget_left()


async def _mock_both(aioclient_mock, freezer, hour):
    freezer.move_to("2026-12-01T00:00:00+01:00")
    start = dt_util.start_of_local_day()
    aioclient_mock.get(API_BASE_URL, params={"metrics": "pricing"},
                       json=api_payload(DAY * 2, start=start))
    aioclient_mock.get(API_BASE_URL,
                       params={"metrics": "meter_values,cost", "resolution": "day"},
                       json=usage_payload(start, [(7.5, 6.25)]))
    year_start = dt_util.start_of_local_day(date(2026, 1, 1))
    months = [{"start": dt_util.as_utc(dt_util.start_of_local_day(date(2026, m, 1)))
               .strftime("%Y-%m-%dT%H:%M:%SZ"),
               "end": "x",
               "metrics": {"meter_values": {"energy_active_import_register": 300.0},
                           "cost": {"energy_import_cost": 240.0}}}
              for m in range(1, 13)]
    del year_start
    aioclient_mock.get(API_BASE_URL,
                       params={"metrics": "meter_values,cost", "resolution": "month"},
                       json={"frames": months})
    freezer.move_to(f"2026-12-01T{hour:02d}:10:00+01:00")


async def test_usage_sensors_and_cache(hass, warsaw, aioclient_mock, freezer):
    await _mock_both(aioclient_mock, freezer, 2)
    entry = await _setup(hass)
    assert hass.states.get("sensor.pstryk_consumption_today").state == "7.5"
    assert hass.states.get("sensor.pstryk_cost_today").state == "6.25"
    assert hass.states.get("sensor.pstryk_cost_month").state == "6.25"
    # ceny + dane dobowe; dane roczne czekają, aż zwolni się zapas na ceny
    assert hass.states.get("sensor.pstryk_api_requests").state == "2"
    assert hass.states.get("sensor.pstryk_cost_year").state == "6.25"
    freezer.tick(timedelta(minutes=61))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    # 11 zamkniętych miesięcy z danych miesięcznych + grudzień z danych dobowych
    assert float(hass.states.get("sensor.pstryk_consumption_year").state) == 11 * 300 + 7.5
    assert float(hass.states.get("sensor.pstryk_cost_year").state) == 11 * 240 + 6.25
    assert float(hass.states.get("sensor.pstryk_balance_year").state) == 11 * 240 + 6.25
    assert float(hass.states.get("sensor.pstryk_balance_month").state) == 6.25
    assert float(hass.states.get("sensor.pstryk_avg_price_paid_year").state) == round(
        (11 * 240 + 6.25) / (11 * 300 + 7.5), 4)
    monthly = hass.states.get("sensor.pstryk_cost_year").attributes["monthly"]
    assert len(monthly) == 12 and monthly[0]["month"] == "2026-01"
    assert hass.states.get("sensor.pstryk_cheapest_window_price").state not in ("unknown", None)
    assert hass.states.get("sensor.pstryk_tomorrow_avg_price").state != "unknown"

    # Restart integracji: dane z pamięci, bez nowych zapytań
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert _calls(aioclient_mock) == 1
    assert _calls(aioclient_mock, "meter_values,cost") == 3  # dobowe ×2 (po godzinie) + roczne
    assert hass.states.get("sensor.pstryk_buy_price").state == "0.32"  # 03:11
    assert float(hass.states.get("sensor.pstryk_cost_year").state) == 11 * 240 + 6.25


async def test_override_select_and_switch(hass, warsaw, aioclient_mock, freezer):
    hass.states.async_set("sensor.battery_soc", "60")
    await _mock_both(aioclient_mock, freezer, 2)
    await _setup(hass, {CONF_SOC_ENTITY: "sensor.battery_soc"})
    assert hass.states.get("sensor.pstryk_battery_mode").state == "charge"
    await hass.services.async_call("select", "select_option",
        {"entity_id": "select.pstryk_mode_override", "option": "battery"}, blocking=True)
    mode = hass.states.get("sensor.pstryk_battery_mode")
    assert mode.state == "battery"
    assert mode.attributes["planned_mode"] == "charge"
    assert mode.attributes["manual_override"] == "battery"
    await hass.services.async_call("select", "select_option",
        {"entity_id": "select.pstryk_mode_override", "option": "plan"}, blocking=True)
    assert hass.states.get("sensor.pstryk_battery_mode").state == "charge"

    assert hass.states.get("switch.pstryk_automatic_control").state == "on"
    await hass.services.async_call("switch", "turn_off",
        {"entity_id": "switch.pstryk_automatic_control"}, blocking=True)
    assert hass.states.get("switch.pstryk_automatic_control").state == "off"


async def test_refresh_button_respects_limit(hass, warsaw, aioclient_mock, freezer):
    await _mock_both(aioclient_mock, freezer, 2)
    await _setup(hass)
    await hass.services.async_call("button", "press",
        {"entity_id": "button.pstryk_refresh_prices"}, blocking=True)
    assert _calls(aioclient_mock) == 2
    with pytest.raises(HomeAssistantError, match="limit"):
        await hass.services.async_call("button", "press",
            {"entity_id": "button.pstryk_refresh_prices"}, blocking=True)
    assert _calls(aioclient_mock) == 2


async def test_diagnostics_redacts_key(hass, warsaw, aioclient_mock, freezer):
    from custom_components.pstryk_ems.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    await _mock_both(aioclient_mock, freezer, 2)
    entry = await _setup(hass)
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["entry"]["data"]["api_key"] == "**REDACTED**"
    assert diag["plan"]["mode"] in ("charge", "hold", "battery", "auto")


def test_summarize_year_with_export():
    months = [DayUsage(date(2026, m, 1), 100.0, 40.0, 80.0, 10.0) for m in (1, 2, 3)]
    y = summarize_year(months, date(2026, 3, 15), None)
    assert y.import_kwh == 300 and y.cost == 240 and y.export_value == 30
    assert y.balance == 210 and y.energy_balance == 180
    assert y.avg_buy_price == 0.8 and y.avg_sell_price == 0.25
    # Bieżący miesiąc z danych dobowych zastępuje miesięczny
    cur = summarize([DayUsage(date(2026, 3, 1), 5.0, 0.0, 4.0, 0.0)], date(2026, 3, 15), 31)
    y = summarize_year(months, date(2026, 3, 15), cur)
    assert y.import_kwh == 205 and y.cost == 164
    # Miesiące z poprzedniego roku są pomijane
    old = [DayUsage(date(2025, 12, 1), 999.0, 0.0, 999.0, 0.0)]
    assert summarize_year(old, date(2026, 1, 5), None).cost == 0


async def test_grid_outage_storm_limit_and_savings(hass, warsaw, aioclient_mock, freezer):
    for i, v in enumerate((230, 231, 229), 1):
        hass.states.async_set(f"sensor.v{i}", str(v), {"unit_of_measurement": "V"})
    for i, a in enumerate((10, 2, 2), 1):
        hass.states.async_set(f"sensor.i{i}", str(a), {"unit_of_measurement": "A"})
    hass.states.async_set("sensor.battery_soc", "60")
    hass.states.async_set("sensor.load_kwh", "100", {"unit_of_measurement": "kWh"})
    hass.states.async_set("sensor.grid_kwh", "40", {"unit_of_measurement": "kWh"})
    hass.states.async_set("input_boolean.storm", "off")
    await _mock_both(aioclient_mock, freezer, 18)  # 18:10 – drogo
    await _setup(hass, {
        CONF_SOC_ENTITY: "sensor.battery_soc",
        "grid_voltage_entities": ["sensor.v1", "sensor.v2", "sensor.v3"],
        "phase_entities": ["sensor.i1", "sensor.i2", "sensor.i3"],
        "charge_power_kw": 10,
        "load_energy_entity": "sensor.load_kwh",
        "grid_energy_entity": "sensor.grid_kwh",
        "storm_entity": "input_boolean.storm",
        "storm_reserve": 70,
    })
    assert hass.states.get("sensor.pstryk_battery_mode").state == "battery"
    assert hass.states.get("binary_sensor.pstryk_grid_outage").state == "off"
    # 20 A × 230 V × 0.9 = 4140 W; L1 = 2300 W -> zapas 1840 W × 3
    assert hass.states.get("sensor.pstryk_grid_charge_limit").state == str(3 * 1840)

    # Ostrzeżenie: rezerwa 70% > SoC 60% -> magazyn nie zasila domu
    hass.states.async_set("input_boolean.storm", "on")
    await hass.async_block_till_done()
    mode = hass.states.get("sensor.pstryk_battery_mode")
    assert mode.state == "hold" and mode.attributes["effective_min_soc"] == 70
    assert hass.states.get("binary_sensor.pstryk_storm_reserve").state == "on"
    hass.states.async_set("input_boolean.storm", "off")
    await hass.async_block_till_done()

    # Większe obciążenie L1 -> niższy limit
    hass.states.async_set("sensor.i1", "16", {"unit_of_measurement": "A"})
    await hass.async_block_till_done()
    assert hass.states.get("sensor.pstryk_grid_charge_limit").state == str(3 * (4140 - 3680))

    # Awaria sieci
    for i in (1, 2, 3):
        hass.states.async_set(f"sensor.v{i}", "0", {"unit_of_measurement": "V"})
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.pstryk_grid_outage").state == "on"
    assert hass.states.get("sensor.pstryk_battery_mode").state == "outage"

    # Oszczędności: dom +5 kWh, sieć +1 kWh przy cenie 1.60 zł (18:00)
    hass.states.async_set("sensor.load_kwh", "105", {"unit_of_measurement": "kWh"})
    hass.states.async_set("sensor.grid_kwh", "41", {"unit_of_measurement": "kWh"})
    await hass.async_block_till_done()
    freezer.tick(timedelta(minutes=15))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert float(hass.states.get("sensor.pstryk_savings_today").state) == pytest.approx(4 * 1.6)
    assert float(hass.states.get("sensor.pstryk_own_energy_today").state) == pytest.approx(4)
