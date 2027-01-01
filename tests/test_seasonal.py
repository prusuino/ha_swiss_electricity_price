"""Rates that change with the season (#15): high and low tariff in winter
and one rate in summer for energy, two rates all year for the grid."""
from __future__ import annotations

import pytest
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant

from custom_components.elcom_tariffs.const import CONF_ENERGY_PRODUCT

from .common import PREFIX, TARIFF_URL, TARIFFS_2026, automatic_entry, sample_file, setup_entry, state_of, travel, value_of
from .test_tariffs import ENERGY

WINTER = ["Jan", "Feb", "Mar", "Oct", "Nov", "Dec"]
SUMMER = ["Apr", "May", "Jun", "Jul", "Aug", "Sep"]
SEASONAL = {**ENERGY, "tariffName": "Saison Energie", "prices": {"base": {}, "energy": [
    {"from": "06:00", "to": "21:00", "months": WINTER, "price": 0.117},
    {"from": "21:00", "to": "23:59", "months": WINTER, "price": 0.109},
    {"from": "00:00", "to": "23:59", "months": SUMMER, "price": 0.083},
    {"from": "00:00", "to": "06:00", "months": WINTER, "price": 0.109},
]}}
LEVEL = f"sensor.{PREFIX}_tariff_level"
HIGH_TARIFF = f"binary_sensor.{PREFIX}_high_tariff"
CALENDAR = f"calendar.{PREFIX}_tariff"
RATE_HIGH = f"sensor.{PREFIX}_energy_saison_energie_high"
RATE_LOW = f"sensor.{PREFIX}_energy_saison_energie_low"
PRICE_HIGH = f"sensor.{PREFIX}_price_high"
PRICE_LOW = f"sensor.{PREFIX}_price_low"


async def _setup(hass: HomeAssistant, operator_host) -> None:
    operator_host.files[TARIFF_URL] = sample_file(*TARIFFS_2026, SEASONAL)
    await setup_entry(hass, automatic_entry({CONF_ENERGY_PRODUCT: "Saison Energie"}))


async def test_winter_has_the_high_and_low_rate_of_winter(hass: HomeAssistant, wednesday_morning, operator_host) -> None:
    await _setup(hass, operator_host)
    assert state_of(hass, LEVEL).state == "High tariff"
    assert state_of(hass, HIGH_TARIFF).state == STATE_ON
    assert value_of(hass, RATE_HIGH) == 0.117
    # not the rate of summer, which is the lowest of the year
    assert value_of(hass, RATE_LOW) == 0.109
    # 11.7 + 10 (grid, high) + 0.5 + 1.5 = 23.7 Rp, 10.9 + 6 + 0.5 + 1.5 = 18.9 Rp, x 1.081
    assert value_of(hass, PRICE_HIGH) == pytest.approx(0.2562, abs=1e-4)
    assert value_of(hass, PRICE_LOW) == pytest.approx(0.20431, abs=1e-4)

    # 21:30: low tariff for energy, while the grid is on its high rate until 22:00
    await travel(hass, wednesday_morning, "2026-11-18 21:30:00+01:00")
    assert state_of(hass, LEVEL).state == "Low tariff"
    assert state_of(hass, HIGH_TARIFF).state == STATE_OFF


async def test_summer_has_one_energy_rate_and_the_level_of_the_grid(hass: HomeAssistant, wednesday_morning, operator_host) -> None:
    wednesday_morning.move_to("2026-07-15 10:00:00+02:00")
    await _setup(hass, operator_host)
    # the price still changes at 06:00 and 22:00, with the grid tariff
    assert state_of(hass, LEVEL).state == "High tariff"
    assert state_of(hass, LEVEL).attributes["next_change"] == "2026-07-15T22:00:00+02:00"
    assert state_of(hass, HIGH_TARIFF).state == STATE_ON
    assert value_of(hass, RATE_HIGH) == value_of(hass, RATE_LOW) == 0.083
    # 8.3 + 10 + 0.5 + 1.5 = 20.3 Rp, 8.3 + 6 + 0.5 + 1.5 = 16.3 Rp, x 1.081
    assert value_of(hass, PRICE_HIGH) == pytest.approx(0.21944, abs=1e-4)
    assert value_of(hass, PRICE_LOW) == pytest.approx(0.1762, abs=1e-4)
    response = await hass.services.async_call(
        "calendar", "get_events",
        {"entity_id": CALENDAR, "start_date_time": "2026-07-15 12:00:00", "end_date_time": "2026-07-15 13:00:00"},
        blocking=True, return_response=True,
    )
    assert [(event["start"], event["end"], event["summary"]) for event in response[CALENDAR]["events"]] == [
        ("2026-07-15T06:00:00+02:00", "2026-07-15T22:00:00+02:00", "High tariff")
    ]

    await travel(hass, wednesday_morning, "2026-07-15 22:00:05+02:00")
    assert state_of(hass, LEVEL).state == "Low tariff"
    assert state_of(hass, HIGH_TARIFF).state == STATE_OFF


async def test_the_season_changes_at_midnight(hass: HomeAssistant, wednesday_morning, operator_host) -> None:
    wednesday_morning.move_to("2026-09-30 23:30:00+02:00")
    await _setup(hass, operator_host)
    assert value_of(hass, RATE_HIGH) == 0.083
    await travel(hass, wednesday_morning, "2026-10-01 00:00:05+02:00")
    assert value_of(hass, RATE_HIGH) == 0.117
    assert value_of(hass, RATE_LOW) == 0.109
    assert state_of(hass, LEVEL).state == "Low tariff"
