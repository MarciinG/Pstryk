"""Test blueprintu automatyzacji."""

import shutil
from pathlib import Path

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from .test_init import _mock_api, _setup

BP = Path(__file__).parent.parent / "blueprints/automation/pstryk_ems/battery_control.yaml"


async def test_blueprint_runs_actions(hass: HomeAssistant, warsaw, aioclient_mock, freezer):
    dest = Path(hass.config.path("blueprints/automation/pstryk_ems"))
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copy(BP, dest / "battery_control.yaml")

    _mock_api(aioclient_mock, freezer, 2)
    await _setup(hass)
    hass.states.async_set("input_boolean.auto", "on")

    def act(mode):
        return [{"action": "input_text.set_value",
                 "target": {"entity_id": "input_text.last"}, "data": {"value": mode}}]

    assert await async_setup_component(hass, "input_text", {"input_text": {"last": {}}})
    assert await async_setup_component(hass, "automation", {"automation": {
        "use_blueprint": {
            "path": "pstryk_ems/battery_control.yaml",
            "input": {
                "mode_sensor": "sensor.pstryk_battery_mode",
                "enable_entity": "input_boolean.auto",
                "charge_actions": act("charge"),
                "battery_actions": act("battery"),
                "hold_actions": act("hold"),
                "auto_actions": act("auto"),
            },
        }
    }})
    await hass.async_block_till_done()
    assert hass.states.get("automation.automation_0") is not None

    await hass.services.async_call(
        "automation", "trigger",
        {"entity_id": "automation.automation_0",
         "skip_condition": False}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get("input_text.last").state == "charge"

    # Wyłączony przełącznik -> automatyzacja nic nie robi
    hass.states.async_set("input_boolean.auto", "off")
    hass.states.async_set("input_text.last", "x")
    await hass.services.async_call(
        "automation", "trigger",
        {"entity_id": "automation.automation_0", "skip_condition": False}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get("input_text.last").state == "x"


BP_DIR = Path(__file__).parent.parent / "blueprints/automation/pstryk_ems"


def _install_blueprints(hass):
    dest = Path(hass.config.path("blueprints/automation/pstryk_ems"))
    dest.mkdir(parents=True, exist_ok=True)
    for f in BP_DIR.glob("*.yaml"):
        shutil.copy(f, dest / f.name)


# Wyzwalacze z „for:” zostawiają timer do końca testu (nowsze wersje HA to zgłaszają)
@pytest.mark.parametrize("expected_lingering_timers", [True])
async def test_blueprints_charge_power_surplus_and_notify(hass, warsaw, aioclient_mock, freezer):
    from homeassistant.core import ServiceCall

    _install_blueprints(hass)
    hass.states.async_set("sensor.battery_soc", "96")
    hass.states.async_set("sensor.pv_power", "3000", {"unit_of_measurement": "W"})
    for i, a in enumerate((10, 2, 2), 1):
        hass.states.async_set(f"sensor.i{i}", str(a), {"unit_of_measurement": "A"})
    for i in (1, 2, 3):
        hass.states.async_set(f"sensor.v{i}", "230", {"unit_of_measurement": "V"})
    hass.states.async_set("sensor.cwu_temp", "50", {"unit_of_measurement": "°C"})
    _mock_api(aioclient_mock, freezer, 2)  # 02:10 – tanio
    await _setup(hass, {
        "soc_entity": "sensor.battery_soc",
        "pv_power_entity": "sensor.pv_power",
        "phase_entities": ["sensor.i1", "sensor.i2", "sensor.i3"],
        "grid_voltage_entities": ["sensor.v1", "sensor.v2", "sensor.v3"],
        "charge_power_kw": 10,
        "max_soc": 100,
    })
    calls: list[ServiceCall] = []
    hass.services.async_register("notify", "test_phone", lambda call: calls.append(call))
    assert await async_setup_component(hass, "input_number", {"input_number": {
        "charge_amps": {"min": 0, "max": 200, "step": 1}}})
    assert await async_setup_component(hass, "input_boolean", {"input_boolean": {"cwu": {}}})
    assert await async_setup_component(hass, "automation", {"automation": [
        {"id": "bat", "use_blueprint": {"path": "pstryk_ems/battery_control.yaml", "input": {
            "mode_sensor": "sensor.pstryk_battery_mode",
            "charge_power_entity": "input_number.charge_amps",
            "charge_power_unit": "A"}}},
        {"id": "cwu", "use_blueprint": {"path": "pstryk_ems/pv_surplus_load.yaml", "input": {
            "soc_sensor": "sensor.battery_soc", "load_switch": "input_boolean.cwu",
            "temp_sensor": "sensor.cwu_temp", "max_temp": 60,
            "min_on_minutes": 0, "min_off_minutes": 0}}},
        {"id": "ntf", "use_blueprint": {"path": "pstryk_ems/notifications.yaml", "input": {
            "notify_service": "notify.test_phone"}}},
    ]})
    await hass.async_block_till_done()
    assert all(s.state == "on" for s in hass.states.async_all("automation"))

    # Tryb ładowania (SoC 96 < 100, ale PV produkuje -> hold). Wyłączamy PV:
    hass.states.async_set("sensor.pv_power", "0", {"unit_of_measurement": "W"})
    await hass.async_block_till_done()
    assert hass.states.get("sensor.pstryk_battery_mode").state == "charge"
    await hass.services.async_call("automation", "trigger",
        {"entity_id": "automation.pstryk_sterowanie_magazynem_energii", "skip_condition": False},
        blocking=True)
    await hass.async_block_till_done()
    limit = hass.states.get("sensor.pstryk_grid_charge_limit")
    expected = int(limit.attributes["charge_current_a"])
    assert float(hass.states.get("input_number.charge_amps").state) == expected

    # Nadwyżka PV: PV produkuje, SoC 96% -> grzałka CWU włączona
    hass.states.async_set("sensor.pv_power", "3000", {"unit_of_measurement": "W"})
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.pstryk_pv_surplus").state == "on"
    await hass.async_block_till_done()
    assert hass.states.get("input_boolean.cwu").state == "on"
    # Bufor nagrzany -> wyłączenie
    hass.states.async_set("sensor.cwu_temp", "61", {"unit_of_measurement": "°C"})
    hass.states.async_set("sensor.battery_soc", "97")
    await hass.async_block_till_done()
    assert hass.states.get("input_boolean.cwu").state == "off"

    # Awaria sieci -> powiadomienie
    for i in (1, 2, 3):
        hass.states.async_set(f"sensor.v{i}", "0", {"unit_of_measurement": "V"})
    await hass.async_block_till_done()
    await hass.async_block_till_done()
    assert any(c.data["title"] == "Awaria sieci" for c in calls)


async def test_srne_example_automation(hass, warsaw, aioclient_mock, freezer):
    import yaml as pyyaml
    from homeassistant.core import ServiceCall

    _install_blueprints(hass)
    example = pyyaml.safe_load(
        (Path(__file__).parent.parent / "examples/srne-spi-h3p/automation-magazyn.yaml").read_text()
    )
    calls: list[ServiceCall] = []
    hass.states.async_set("number.srne_ac_charge_current", "60",
                          {"min": 0, "max": 200, "step": 1, "unit_of_measurement": "A"})
    hass.states.async_set("sensor.srne_battery_soc", "50")
    _mock_api(aioclient_mock, freezer, 2)  # 02:10 – tanio
    entry = await _setup(hass, {"soc_entity": "sensor.srne_battery_soc", "charge_power_kw": 6,
                                "battery_voltage": 51.2})
    # Atrapy akcji falownika (po uruchomieniu integracji, która rejestruje platformę select)
    hass.services.async_register("select", "select_option", calls.append)
    hass.services.async_register("number", "set_value", calls.append)
    assert hass.states.get("sensor.pstryk_battery_mode").state == "charge"
    assert await async_setup_component(hass, "automation", {"automation": [example]})
    await hass.async_block_till_done()
    await hass.services.async_call("automation", "trigger",
        {"entity_id": "automation.pstryk_magazyn_srne", "skip_condition": False}, blocking=True)
    await hass.async_block_till_done()
    opts = {(c.data["entity_id"] if isinstance(c.data.get("entity_id"), str)
             else c.data["entity_id"][0]): c.data.get("option", c.data.get("value"))
            for c in calls}
    assert opts["select.srne_output_priority"] == "Sieć (UTI)"
    assert opts["select.srne_charge_priority"] == "Hybryda (PV + sieć)"
    # 6 kW / 51.2 V ≈ 117 A (brak pomiaru faz -> maksimum z ustawień)
    assert float(opts["number.srne_ac_charge_current"]) == 117

    # Drogo -> SBU + tylko PV
    calls.clear()
    entry.runtime_data.async_set_override("battery")
    await hass.async_block_till_done()
    opts = {(c.data["entity_id"] if isinstance(c.data.get("entity_id"), str)
             else c.data["entity_id"][0]): c.data.get("option") for c in calls}
    assert opts["select.srne_output_priority"] == "SBU"
    assert opts["select.srne_charge_priority"] == "Tylko PV"


async def test_deye_example_script_and_automation(hass, warsaw, aioclient_mock, freezer):
    import yaml as pyyaml
    from homeassistant.core import ServiceCall

    base = Path(__file__).parent.parent / "examples/deye-sg04lp3"
    _install_blueprints(hass)
    script_cfg = pyyaml.safe_load((base / "script-deye-tou.yaml").read_text())
    automation_cfg = pyyaml.safe_load((base / "automation-magazyn.yaml").read_text())
    for n in range(1, 7):
        hass.states.async_set(f"select.deye_program_{n}_charging", "Disabled")
        hass.states.async_set(f"number.deye_program_{n}_soc", "100" if n == 1 else "25")
    hass.states.async_set("number.deye_battery_grid_charging_current", "50",
                          {"min": 0, "max": 350, "step": 1})
    hass.states.async_set("sensor.deye_battery", "50")
    _mock_api(aioclient_mock, freezer, 2)  # 02:10 – tanio
    entry = await _setup(hass, {"soc_entity": "sensor.deye_battery", "charge_power_kw": 6})
    calls: list[ServiceCall] = []
    hass.services.async_register("select", "select_option", calls.append)
    hass.services.async_register("number", "set_value", calls.append)
    assert await async_setup_component(
        hass, "script", {"script": {"deye_ustaw_programy_time_of_use": script_cfg}})
    assert await async_setup_component(hass, "automation", {"automation": [automation_cfg]})
    await hass.async_block_till_done()

    await hass.services.async_call("automation", "trigger",
        {"entity_id": "automation.pstryk_magazyn_deye", "skip_condition": False}, blocking=True)
    await hass.async_block_till_done()

    def writes():
        out = {}
        for c in calls:
            eid = c.data["entity_id"]
            eid = eid if isinstance(eid, str) else eid[0]
            out[eid] = c.data.get("option", c.data.get("value"))
        return out

    w = writes()
    # charge: wszystkie programy Grid + SoC 100 (program 1 już miał 100 -> bez zapisu)
    assert all(w[f"select.deye_program_{n}_charging"] == "Grid" for n in range(1, 7))
    assert "number.deye_program_1_soc" not in w
    assert all(float(w[f"number.deye_program_{n}_soc"]) == 100 for n in range(2, 7))
    assert float(w["number.deye_battery_grid_charging_current"]) == 117  # 6 kW / 51.2 V

    # hold: Disabled + SoC 100
    calls.clear()
    for n in range(1, 7):
        hass.states.async_set(f"select.deye_program_{n}_charging", "Grid")
        hass.states.async_set(f"number.deye_program_{n}_soc", "100")
    entry.runtime_data.async_set_override("hold")
    await hass.async_block_till_done()
    w = writes()
    assert all(w[f"select.deye_program_{n}_charging"] == "Disabled" for n in range(1, 7))
    assert not any(k.endswith("_soc") for k in w)  # SoC już 100 – bez zapisów


@pytest.mark.parametrize("expected_lingering_timers", [True])
async def test_new_blueprints(hass, warsaw, aioclient_mock, freezer):
    """CWU, pompa ciepła, rezerwa przy ostrzeżeniach, okno dla pralki, plan wieczorny."""
    from homeassistant.core import ServiceCall

    _install_blueprints(hass)
    hass.states.async_set("sensor.battery_soc", "30")
    _mock_api(aioclient_mock, freezer, 2)  # 02:10 – tanio
    await _setup(hass, {"soc_entity": "sensor.battery_soc", "threshold_mode": "energy",
                        "capacity_kwh": 10, "charge_power_kw": 5, "avg_load_kw": 1})
    temps: list[ServiceCall] = []
    climate_calls: list[ServiceCall] = []
    notes: list[ServiceCall] = []
    hass.services.async_register("water_heater", "set_temperature", temps.append)
    hass.services.async_register("climate", "set_temperature", climate_calls.append)
    hass.services.async_register("notify", "test_phone", notes.append)
    hass.states.async_set("water_heater.cwu", "heat_pump")
    hass.states.async_set("climate.salon", "heat")
    assert await async_setup_component(hass, "input_boolean", {"input_boolean": {
        "storm": {}, "washer_ready": {}, "washer_started": {}}})
    assert await async_setup_component(hass, "automation", {"automation": [
        {"id": "dhw", "alias": "dhw", "use_blueprint": {"path": "pstryk_ems/dhw_boost.yaml", "input": {
            "water_heater": "water_heater.cwu"}}},
        {"id": "hp", "alias": "hp", "use_blueprint": {"path": "pstryk_ems/heat_pump_smart.yaml", "input": {
            "climates": ["climate.salon"], "comfort_temp": 21}}},
        {"id": "storm", "alias": "storm", "use_blueprint": {"path": "pstryk_ems/storm_reserve.yaml", "input": {
            "warnings": ["input_boolean.storm"], "reserve": 85}}},
        {"id": "washer", "alias": "washer", "use_blueprint": {
            "path": "pstryk_ems/appliance_cheapest_window.yaml", "input": {
                "ready_entity": "input_boolean.washer_ready", "run_hours": 1,
                "deadline": "07:00:00",
                "start_actions": [{"action": "input_boolean.turn_on",
                                   "target": {"entity_id": "input_boolean.washer_started"}}],
            }}},
        {"id": "evening", "alias": "evening", "use_blueprint": {"path": "pstryk_ems/evening_plan.yaml", "input": {
            "notify_service": "notify.test_phone"}}},
    ]})
    await hass.async_block_till_done()
    assert all(s.state == "on" for s in hass.states.async_all("automation"))

    # Tania godzina -> CWU boost, termostat +1°C
    for auto in ("dhw", "hp"):
        await hass.services.async_call(
            "automation", "trigger", {"entity_id": f"automation.{auto}"}, blocking=True
        )
    await hass.async_block_till_done()
    assert temps and temps[-1].data["temperature"] == 55
    assert climate_calls and climate_calls[-1].data["temperature"] == 22

    # Ostrzeżenie -> rezerwa 85%, koniec ostrzeżenia -> powrót
    hass.states.async_set("input_boolean.storm", "on")
    await hass.async_block_till_done()
    assert hass.states.get("sensor.pstryk_reserve_soc").state == "85"
    mode = hass.states.get("sensor.pstryk_battery_mode")
    assert mode.state == "charge" and "Rezerwa awaryjna" in mode.attributes["reason"]
    assert hass.states.get("sensor.pstryk_target_soc").state == "85"
    hass.states.async_set("input_boolean.storm", "off")
    await hass.async_block_till_done()
    assert hass.states.get("sensor.pstryk_reserve_soc").state == "25"

    # Pralka: najtańsza godzina przed 7:00 to 02:00 (trwa) -> start od razu
    await hass.services.async_call("input_boolean", "turn_on",
                                   {"entity_id": "input_boolean.washer_ready"}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get("input_boolean.washer_started").state == "on"

    # Wieczorne podsumowanie
    await hass.services.async_call("automation", "trigger", {
        "entity_id": "automation.evening"}, blocking=True)
    await hass.async_block_till_done()
    assert notes and "Ładowanie z sieci" in notes[-1].data["message"]
