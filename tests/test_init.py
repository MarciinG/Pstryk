"""Testy integracji w Home Assistancie."""

from datetime import timedelta

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.pstryk_ems.const import (
    API_BASE_URL,
    CONF_SOC_ENTITY,
    CONF_THRESHOLD_MODE,
    DEFAULT_OPTIONS,
    DOMAIN,
    THRESHOLD_ABSOLUTE,
)

from .helpers import api_payload

DAY = [0.40, 0.35, 0.30, 0.32, 0.38, 0.55, 0.90, 1.20, 1.10, 0.70,
       0.60, 0.50, 0.45, 0.50, 0.60, 0.75, 0.95, 1.40, 1.60, 1.50,
       1.10, 0.80, 0.60, 0.45]


def _mock_api(aioclient_mock, freezer, local_hour):
    freezer.move_to("2026-12-01T00:00:00+01:00")
    start = dt_util.start_of_local_day()
    aioclient_mock.get(API_BASE_URL, json=api_payload(DAY * 2, start=start))
    freezer.move_to(f"2026-12-01T{local_hour:02d}:10:00+01:00")


def _calls(aioclient_mock, metrics="pricing"):
    return sum(1 for c in aioclient_mock.mock_calls if c[1].query.get("metrics") == metrics)


async def _setup(hass, options=None):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"api_key": "secret-key-123456"},
        options={**DEFAULT_OPTIONS, CONF_THRESHOLD_MODE: THRESHOLD_ABSOLUTE,
                 **(options or {})},
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_setup_and_sensors(hass, warsaw, aioclient_mock, freezer):
    _mock_api(aioclient_mock, freezer, 2)
    entry = await _setup(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert _calls(aioclient_mock) == 1
    assert _calls(aioclient_mock, "meter_values,cost") == 1
    _, url, _, headers = aioclient_mock.mock_calls[0]
    assert headers["Authorization"] == "secret-key-123456"
    assert url.query["metrics"] == "pricing"

    assert hass.states.get("sensor.pstryk_buy_price").state == "0.3"
    assert hass.states.get("sensor.pstryk_next_buy_price").state == "0.32"
    assert hass.states.get("sensor.pstryk_today_max_price").state == "1.6"
    mode = hass.states.get("sensor.pstryk_battery_mode")
    assert mode.state == "charge"
    assert mode.attributes["schedule"]
    assert hass.states.get("binary_sensor.pstryk_charge_from_grid").state == "on"
    assert hass.states.get("binary_sensor.pstryk_tomorrow_available").state == "on"
    buy = hass.states.get("sensor.pstryk_buy_price")
    assert len(buy.attributes["today"]) == 24


async def test_mode_changes_with_time_and_soc(
    hass, warsaw, aioclient_mock, freezer: FrozenDateTimeFactory
):
    hass.states.async_set("sensor.battery_soc", "80")
    _mock_api(aioclient_mock, freezer, 17)
    await _setup(hass, {CONF_SOC_ENTITY: "sensor.battery_soc"})
    # 17:00 lokalnie = 1.40 zł -> drogo
    assert hass.states.get("sensor.pstryk_battery_mode").state == "battery"

    hass.states.async_set("sensor.battery_soc", "10")
    await hass.async_block_till_done()
    assert hass.states.get("sensor.pstryk_battery_mode").state == "hold"

    hass.states.async_set("sensor.battery_soc", "60")
    freezer.move_to("2026-12-01T23:00:01+01:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.pstryk_battery_mode").state == "charge"
    # Ceny już były w pamięci – bez dodatkowych zapytań o ceny
    assert _calls(aioclient_mock) == 1


async def test_auth_error_starts_reauth(hass, warsaw, aioclient_mock, freezer):
    aioclient_mock.get(API_BASE_URL, status=401)
    entry = await _setup(hass)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert any(f["context"]["source"] == "reauth" for f in flows)


async def test_config_flow(hass, warsaw, aioclient_mock, freezer):
    aioclient_mock.get(API_BASE_URL, json=api_payload([0.5, 0.6]))
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"api_key": " abcdef123456 "}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {"api_key": "abcdef123456"}


async def test_config_flow_bad_key(hass, warsaw, aioclient_mock):
    aioclient_mock.get(API_BASE_URL, status=403)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"api_key": "zly"}
    )
    assert result["errors"] == {"base": "invalid_auth"}


async def test_options_flow(hass, warsaw, aioclient_mock, freezer):
    _mock_api(aioclient_mock, freezer, 2)
    entry = await _setup(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    assert set(result["menu_options"]) == {
        "prices", "tariff", "battery", "pv", "forecast", "grid", "savings", "outage"
    }

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "battery"}
    )
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "battery"
    data = {k: DEFAULT_OPTIONS[k] for k in (
        "min_soc", "soc_hysteresis", "max_soc", "capacity_kwh", "charge_power_kw",
        "avg_load_kw", "efficiency", "min_spread", "cycle_cost", "idle_mode")}
    data.update(min_soc=50, max_soc=40)
    result = await hass.config_entries.options.async_configure(result["flow_id"], data)
    assert result["errors"] == {"base": "soc_range"}
    data.update(max_soc=90, capacity_kwh=30)
    result = await hass.config_entries.options.async_configure(result["flow_id"], data)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options["max_soc"] == 90 and entry.options["capacity_kwh"] == 30
    # Pozostałe opcje zostają
    assert entry.options["threshold_mode"] == THRESHOLD_ABSOLUTE

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "grid"}
    )
    result = await hass.config_entries.options.async_configure(result["flow_id"], {
        "phase_entities": ["sensor.l1", "sensor.l2", "sensor.l3"],
        "fuse_amps": 20, "fuse_margin": 10, "grid_voltage": 230, "battery_voltage": 51.2,
    })
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options["phase_entities"] == ["sensor.l1", "sensor.l2", "sensor.l3"]
    assert entry.options["battery_power_entity"] is None
    assert entry.options["max_soc"] == 90


async def test_rate_limit_keeps_cached_prices(hass, warsaw, aioclient_mock, freezer):
    _mock_api(aioclient_mock, freezer, 2)
    await _setup(hass)
    aioclient_mock.clear_requests()
    aioclient_mock.get(API_BASE_URL, status=429, headers={"Retry-After": "120"})
    freezer.tick(timedelta(hours=7))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.pstryk_buy_price").state not in ("unavailable", "unknown")


async def test_pv_power_blocks_grid_charging(hass, warsaw, aioclient_mock, freezer):
    hass.states.async_set("sensor.battery_soc", "40")
    hass.states.async_set("sensor.pv_power", "0", {"unit_of_measurement": "W"})
    _mock_api(aioclient_mock, freezer, 2)
    await _setup(hass, {CONF_SOC_ENTITY: "sensor.battery_soc",
                        "pv_power_entity": "sensor.pv_power"})
    assert hass.states.get("sensor.pstryk_battery_mode").state == "charge"
    hass.states.async_set("sensor.pv_power", "1500", {"unit_of_measurement": "W"})
    await hass.async_block_till_done()
    mode = hass.states.get("sensor.pstryk_battery_mode")
    assert mode.state == "hold"
    assert mode.attributes["pv_power_kw"] == 1.5
    hass.states.async_set("sensor.pv_power", "50", {"unit_of_measurement": "W"})
    await hass.async_block_till_done()
    assert hass.states.get("sensor.pstryk_battery_mode").state == "charge"


async def test_pv_vs_load_decides_grid_charging(hass, warsaw, aioclient_mock, freezer):
    hass.states.async_set("sensor.battery_soc", "40")
    hass.states.async_set("sensor.pv_power", "1500", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.load_power", "2000", {"unit_of_measurement": "W"})
    _mock_api(aioclient_mock, freezer, 2)
    await _setup(hass, {CONF_SOC_ENTITY: "sensor.battery_soc",
                        "pv_power_entity": "sensor.pv_power",
                        "load_power_entity": "sensor.load_power"})
    # Panele produkują, ale mniej niż zużycie -> tani prąd z sieci ładuje magazyn
    assert hass.states.get("sensor.pstryk_battery_mode").state == "charge"
    # Panele 3 kW > dom 2 kW + 0.5 kW -> bez ładowania z sieci
    hass.states.async_set("sensor.pv_power", "3000", {"unit_of_measurement": "W"})
    await hass.async_block_till_done()
    mode = hass.states.get("sensor.pstryk_battery_mode")
    assert mode.state == "hold" and mode.attributes["pv_sufficient"] is True
    # Dom zaczyna zużywać więcej -> znowu ładowanie z sieci
    hass.states.async_set("sensor.load_power", "2900", {"unit_of_measurement": "W"})
    await hass.async_block_till_done()
    assert hass.states.get("sensor.pstryk_battery_mode").state == "charge"
