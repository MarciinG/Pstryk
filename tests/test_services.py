"""Testy usług, źródła cen PSE, taryfy G12w i depozytu w Home Assistancie."""

from datetime import datetime, timedelta, timezone

from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.pstryk_ems.const import (
    API_BASE_URL,
    CONF_PRICE_SOURCE,
    DEFAULT_OPTIONS,
    DOMAIN,
    PSE_API_URL,
    SOURCE_PSE,
    THRESHOLD_ENERGY,
)

from .test_init import DAY, _mock_api, _setup

ENERGY = {
    "threshold_mode": THRESHOLD_ENERGY,
    "soc_entity": "sensor.battery_soc",
    "capacity_kwh": 10,
    "charge_power_kw": 5,
    "avg_load_kw": 1.0,
    "min_soc": 20,
    "cycle_cost": 0.10,
    "min_spread": 0.05,
}


def _pse_payload(day_start_utc: datetime, hourly_mwh: list[float]) -> dict:
    values = []
    for h, price in enumerate(hourly_mwh):
        for q in range(4):
            end = day_start_utc + timedelta(hours=h, minutes=15 * (q + 1))
            values.append({"dtime_utc": end.strftime("%Y-%m-%d %H:%M:%S"),
                           "period": "x", "rce_pln": price, "business_date": "x"})
    return {"value": values}


async def test_energy_plan_services(hass, warsaw, aioclient_mock, freezer):
    hass.states.async_set("sensor.battery_soc", "30")
    _mock_api(aioclient_mock, freezer, 2)  # 02:10 – najtańsza noc
    await _setup(hass, ENERGY)
    mode = hass.states.get("sensor.pstryk_battery_mode")
    assert mode.state == "charge"
    assert mode.attributes["strategy"] == "energy"
    target = int(hass.states.get("sensor.pstryk_target_soc").state)
    assert 30 < target <= 100
    assert hass.states.get("sensor.pstryk_reserve_soc").state == "20"

    plan = await hass.services.async_call(
        DOMAIN, "get_plan", {}, blocking=True, return_response=True
    )
    assert plan["mode"] == "charge" and plan["strategy"] == "energy"
    assert plan["hours"] and "soc" in plan["hours"][0]
    assert plan["grid_charge_kwh"] > 0

    # Rezerwa na 2 h: magazyn nie zasila domu poniżej 90%
    await hass.services.async_call(
        DOMAIN, "set_reserve", {"reserve": 90, "duration": {"hours": 2}}, blocking=True
    )
    await hass.async_block_till_done()
    assert hass.states.get("sensor.pstryk_reserve_soc").state == "90"
    assert hass.states.get("sensor.pstryk_battery_mode").attributes["reserve_until"]
    freezer.tick(timedelta(hours=2, minutes=5))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.pstryk_reserve_soc").state == "20"

    await hass.services.async_call(DOMAIN, "set_reserve", {"reserve": 50}, blocking=True)
    await hass.services.async_call(DOMAIN, "clear_reserve", {}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.pstryk_reserve_soc").state == "20"

    window = await hass.services.async_call(
        DOMAIN, "cheapest_window", {"hours": 2}, blocking=True, return_response=True
    )
    assert window["found"] and window["average_price"] < 0.5
    late = await hass.services.async_call(
        DOMAIN, "cheapest_window",
        {"hours": 2, "start_after": "2026-12-01 12:00:00", "end_before": "2026-12-01 16:00:00"},
        blocking=True, return_response=True,
    )
    assert late["found"] and late["start"].startswith("2026-12-01T12:00")


async def test_deposit_covered_blocks_grid_charging(hass, warsaw, aioclient_mock, freezer):
    hass.states.async_set("sensor.battery_soc", "30")
    _mock_api(aioclient_mock, freezer, 2)
    await _setup(hass, {**ENERGY, "deposit_covers": "yes"})
    mode = hass.states.get("sensor.pstryk_battery_mode")
    assert mode.state == "auto"
    assert "Depozyt" in mode.attributes["reason"]
    assert hass.states.get("binary_sensor.pstryk_deposit_covers_bills").state == "on"
    assert hass.states.get("binary_sensor.pstryk_charge_from_grid").state == "off"


async def test_g12w_adjusts_prices(hass, warsaw, aioclient_mock, freezer):
    _mock_api(aioclient_mock, freezer, 2)  # wtorek 1 XII, 02:10 – strefa pozaszczytowa
    await _setup(hass, {"dist_tariff": "g12w", "dist_peak": 0.40, "dist_off": 0.08,
                        "dist_base": 0.35, "vat": 23})
    price = float(hass.states.get("sensor.pstryk_buy_price").state)
    assert round(price, 4) == round(DAY[2] + (0.08 - 0.35) * 1.23, 4)
    assert hass.states.get("binary_sensor.pstryk_distribution_offpeak").state == "on"


async def test_pse_only_entry(hass, warsaw, aioclient_mock, freezer):
    freezer.move_to("2026-12-01T10:10:00+01:00")
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    aioclient_mock.get(
        PSE_API_URL,
        json=_pse_payload(datetime(2026, 11, 30, 23, tzinfo=timezone.utc), [500.0] * 48),
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_PRICE_SOURCE: SOURCE_PSE}
    await hass.async_block_till_done()
    # 10:00 we wtorek – szczyt G11: (0,50 + 0,08 + 0,3485) × 1,23
    price = float(hass.states.get("sensor.pstryk_buy_price").state)
    assert round(price, 4) == round((0.5 + 0.08 + 0.3485) * 1.23, 4)
    assert not any(c[1].host == "api.pstryk.pl" for c in aioclient_mock.mock_calls)
    assert hass.states.get("sensor.pstryk_battery_mode").attributes["price_source"] == "pse"


async def test_pstryk_failure_falls_back_to_pse(hass, warsaw, aioclient_mock, freezer):
    freezer.move_to("2026-12-01T10:10:00+01:00")
    # 400 = błąd bez ponawiania (ponowienie czeka 5 s, a czas w teście jest zamrożony)
    aioclient_mock.get(API_BASE_URL, status=400)
    aioclient_mock.get(
        PSE_API_URL,
        json=_pse_payload(datetime(2026, 11, 30, 23, tzinfo=timezone.utc), [400.0] * 48),
    )
    entry = MockConfigEntry(domain=DOMAIN, data={"api_key": "secret-key-123456"},
                            options=dict(DEFAULT_OPTIONS))
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    mode = hass.states.get("sensor.pstryk_battery_mode")
    assert mode is not None and mode.attributes["price_source"] == "pse"
    assert float(hass.states.get("sensor.pstryk_buy_price").state) > 0
