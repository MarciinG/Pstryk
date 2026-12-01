"""Test blueprintu automatyzacji."""

from pathlib import Path
import shutil

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from .test_init import _mock_api, _setup, warsaw  # noqa: F401

BP = Path(__file__).parent.parent / "blueprints/automation/pstryk_ems/battery_control.yaml"


async def test_blueprint_runs_actions(hass: HomeAssistant, warsaw, aioclient_mock, freezer):  # noqa: F811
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
