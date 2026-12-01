"""Konfiguracja testów."""

import pytest

pytest_plugins = "pytest_homeassistant_custom_component"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Włącza ładowanie custom_components w testach."""
    yield


@pytest.fixture
async def warsaw(hass):
    """Strefa czasowa Europe/Warsaw."""
    await hass.config.async_set_time_zone("Europe/Warsaw")
