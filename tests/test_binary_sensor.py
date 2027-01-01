"""The high-tariff binary sensor: on during the high-tariff window of the
chosen energy product, switched at the window boundary, and only there
for a tariff with two levels."""
from __future__ import annotations

from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.elcom_tariffs.const import CONF_ENERGY_PRODUCT, CONF_GRID_PRODUCT

from .common import PREFIX, automatic_entry, name_of, setup_entry, state_of, travel

HIGH_TARIFF = f"binary_sensor.{PREFIX}_high_tariff"


async def test_on_during_the_high_tariff_window(hass: HomeAssistant, wednesday_morning, operator_host) -> None:
    await setup_entry(hass, automatic_entry())
    state = state_of(hass, HIGH_TARIFF)
    assert state.state == STATE_ON
    assert name_of(hass, HIGH_TARIFF) == "High Tariff Active"
    assert "icon" not in state.attributes  # from icons.json: trending-up while on
    assert state.attributes["next_change"] == "2026-11-18T22:00:00+01:00"
    assert state.attributes["next_level"] == "Low tariff"


async def test_off_from_22_00_and_over_the_weekend(hass: HomeAssistant, wednesday_morning, operator_host) -> None:
    await setup_entry(hass, automatic_entry())
    await travel(hass, wednesday_morning, "2026-11-18 22:00:01+01:00")
    state = state_of(hass, HIGH_TARIFF)
    assert state.state == STATE_OFF
    assert "icon" not in state.attributes  # from icons.json: trending-down otherwise
    assert state.attributes["next_change"] == "2026-11-19T06:00:00+01:00"
    assert state.attributes["next_level"] == "High tariff"

    # Saturday 10:00: the high window is for weekdays, the next one starts on Monday
    await travel(hass, wednesday_morning, "2026-11-21 10:00:00+01:00")
    state = state_of(hass, HIGH_TARIFF)
    assert state.state == STATE_OFF
    assert state.attributes["next_change"] == "2026-11-23T06:00:00+01:00"


async def test_one_energy_rate_follows_the_two_rates_of_the_grid(hass: HomeAssistant, wednesday_morning, operator_host) -> None:
    # the price still changes at 06:00 and 22:00, with the grid tariff
    await setup_entry(hass, automatic_entry({CONF_ENERGY_PRODUCT: "Green Energie"}))
    assert state_of(hass, HIGH_TARIFF).state == STATE_ON
    assert state_of(hass, f"sensor.{PREFIX}_tariff_level").state == "High tariff"
    assert state_of(hass, f"sensor.{PREFIX}_tariff_level").attributes["next_change"] == "2026-11-18T22:00:00+01:00"
    await travel(hass, wednesday_morning, "2026-11-18 22:00:05+01:00")
    assert state_of(hass, HIGH_TARIFF).state == STATE_OFF
    assert state_of(hass, f"sensor.{PREFIX}_tariff_level").state == "Low tariff"


async def test_not_created_for_one_rate_in_both_products(hass: HomeAssistant, wednesday_morning, operator_host) -> None:
    await setup_entry(hass, automatic_entry({CONF_ENERGY_PRODUCT: "Green Energie", CONF_GRID_PRODUCT: "Basic Netz"}))
    assert er.async_get(hass).async_get(HIGH_TARIFF) is None
    assert state_of(hass, f"sensor.{PREFIX}_tariff_level").state == "Flat tariff"
    assert state_of(hass, f"sensor.{PREFIX}_tariff_level").attributes["next_change"] is None
    assert state_of(hass, f"sensor.{PREFIX}_tariff_level").attributes["next_level"] is None
