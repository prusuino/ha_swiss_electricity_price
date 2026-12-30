"""The actions `get_price` and `get_price_schedule`: the price at a moment
and until when it holds, the hourly curve with its cheapest hours, for an
entry on the operator's file and one with manual rates, and the errors
for an entry that cannot answer or a period that makes no sense."""
from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.elcom_tariffs.const import CONF_ENERGY_PRODUCT, CONF_MANUAL_LOW_RP, DOMAIN

from custom_components.elcom_tariffs.price_schedule import cheapest_window

from .common import automatic_entry, manual_entry, setup_entry

TITLE = "Musterwerk AG Electricity Prices (Musterwil, Basic Energie)"


async def _call(hass: HomeAssistant, action: str, entry_id: str, **fields) -> dict:
    return await hass.services.async_call(DOMAIN, action, {"config_entry": entry_id, **fields}, blocking=True, return_response=True)


async def test_the_price_now_comes_with_the_time_it_holds_until(hass: HomeAssistant, wednesday_morning, operator_host) -> None:
    entry = await setup_entry(hass, automatic_entry())
    # high: 12 + 10 + 0.5 + 1.5 = 24 Rp, x 1.081 = 25.944 Rp; low: 9 + 6 + 0.5 + 1.5 = 17 Rp, x 1.081 = 18.377 Rp
    assert await _call(hass, "get_price", entry.entry_id) == {
        "entry": TITLE,
        "at": "2026-11-18T10:00:00+01:00",
        "price_chf_kwh": 0.25944,
        "tariff_level_key": "high",
        "tariff_level": "High tariff",
        "valid_until": "2026-11-18T22:00:00+01:00",
        "next_price_chf_kwh": 0.18377,
        "next_tariff_level_key": "low",
        "next_tariff_level": "Low tariff",
    }


async def test_the_price_at_a_given_moment_is_read_in_local_time(hass: HomeAssistant, wednesday_morning, operator_host) -> None:
    entry = await setup_entry(hass, automatic_entry())
    # a Saturday noon without a time zone: low tariff until Monday morning
    weekend = await _call(hass, "get_price", entry.entry_id, datetime="2026-11-21 12:00:00")
    assert weekend["at"] == "2026-11-21T12:00:00+01:00"
    assert weekend["price_chf_kwh"] == 0.18377
    assert weekend["tariff_level_key"] == "low"
    assert weekend["valid_until"] == "2026-11-23T06:00:00+01:00"
    assert weekend["next_price_chf_kwh"] == 0.25944
    # a moment given in UTC is 22:30 in Switzerland
    evening = await _call(hass, "get_price", entry.entry_id, datetime="2026-11-18T21:30:00+00:00")
    assert evening["at"] == "2026-11-18T22:30:00+01:00"
    assert evening["tariff_level"] == "Low tariff"
    assert evening["valid_until"] == "2026-11-19T06:00:00+01:00"


async def test_a_flat_manual_rate_never_changes(hass: HomeAssistant, wednesday_morning, operator_host) -> None:
    entry = await setup_entry(hass, manual_entry({CONF_MANUAL_LOW_RP: None}))
    # 25 + 3 = 28 Rp, x 1.081 = 30.268 Rp
    assert await _call(hass, "get_price", entry.entry_id) == {
        "entry": "Musterwerk AG Electricity Prices (manual)",
        "at": "2026-11-18T10:00:00+01:00",
        "price_chf_kwh": 0.30268,
        "tariff_level_key": "flat",
        "tariff_level": "Flat tariff",
        "valid_until": None,
        "next_price_chf_kwh": None,
        "next_tariff_level_key": None,
        "next_tariff_level": None,
    }


async def test_the_schedule_runs_from_this_hour_to_the_end_of_tomorrow(hass: HomeAssistant, wednesday_morning, operator_host) -> None:
    entry = await setup_entry(hass, automatic_entry())
    wednesday_morning.move_to("2026-11-18 10:20:00+01:00")
    schedule = await _call(hass, "get_price_schedule", entry.entry_id)
    assert schedule["entry"] == TITLE
    assert schedule["start"] == "2026-11-18T10:00:00+01:00"
    assert schedule["end"] == "2026-11-20T00:00:00+01:00"
    slots = schedule["slots"]
    assert len(slots) == 38
    assert slots[0] == {"start": "2026-11-18T10:00:00+01:00", "end": "2026-11-18T11:00:00+01:00", "value": 0.25944, "tariff_level_key": "high"}
    assert slots[12] == {"start": "2026-11-18T22:00:00+01:00", "end": "2026-11-18T23:00:00+01:00", "value": 0.18377, "tariff_level_key": "low"}
    assert schedule["min_chf_kwh"] == 0.18377
    assert schedule["max_chf_kwh"] == 0.25944
    # 28 hours at 0.25944 and 10 at 0.18377
    assert schedule["avg_chf_kwh"] == 0.23953
    assert "cheapest" not in schedule


async def test_the_cheapest_hours_come_earliest_first(hass: HomeAssistant, wednesday_morning, operator_host) -> None:
    entry = await setup_entry(hass, manual_entry())
    schedule = await _call(
        hass, "get_price_schedule", entry.entry_id, start="2026-11-18 19:30:00", end="2026-11-19 02:00:00", cheapest_hours=3
    )
    # the slots follow the given start, the last one ends with the period
    assert [slot["start"][11:16] for slot in schedule["slots"]] == ["19:30", "20:30", "21:30", "22:30", "23:30", "00:30", "01:30"]
    assert schedule["slots"][-1]["end"] == "2026-11-19T02:00:00+01:00"
    # 25 + 3 = 28 Rp, x 1.081 = 30.268 Rp until 22:00; 18 + 3 = 21 Rp, x 1.081 = 22.701 Rp after
    assert [slot["value"] for slot in schedule["slots"]] == [0.30268] * 3 + [0.22701] * 4
    assert [slot["start"] for slot in schedule["cheapest"]] == [
        "2026-11-18T22:30:00+01:00", "2026-11-18T23:30:00+01:00", "2026-11-19T00:30:00+01:00",
    ]
    assert all(slot["tariff_level_key"] == "low" for slot in schedule["cheapest"])


@pytest.mark.parametrize(
    ("fields", "error"),
    [
        ({"start": "2026-11-19 00:00:00", "end": "2026-11-18 00:00:00"}, "end_before_start"),
        ({"start": "2026-11-19 00:00:00", "end": "2026-11-19 00:00:00"}, "end_before_start"),
        ({"start": "2026-11-18 00:00:00", "end": "2026-12-02 01:00:00"}, "period_too_long"),
    ],
)
async def test_a_period_that_makes_no_sense_is_refused(hass: HomeAssistant, wednesday_morning, operator_host, fields, error) -> None:
    entry = await setup_entry(hass, automatic_entry())
    with pytest.raises(ServiceValidationError) as raised:
        await _call(hass, "get_price_schedule", entry.entry_id, **fields)
    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == error


async def test_fourteen_days_are_the_longest_period(hass: HomeAssistant, wednesday_morning, operator_host) -> None:
    entry = await setup_entry(hass, automatic_entry())
    schedule = await _call(hass, "get_price_schedule", entry.entry_id, start="2026-11-18 00:00:00", end="2026-12-02 00:00:00")
    assert len(schedule["slots"]) == 14 * 24
    with pytest.raises(vol.Invalid):
        await _call(hass, "get_price_schedule", entry.entry_id, cheapest_hours=0)


async def test_an_unknown_entry_is_refused(hass: HomeAssistant, wednesday_morning, operator_host) -> None:
    await setup_entry(hass, automatic_entry())
    other = MockConfigEntry(domain="another_integration")
    other.add_to_hass(hass)
    for entry_id in ("no-such-entry", other.entry_id):
        with pytest.raises(ServiceValidationError) as raised:
            await _call(hass, "get_price", entry_id)
        assert raised.value.translation_key == "entry_not_found"


async def test_an_entry_that_is_not_loaded_is_refused(hass: HomeAssistant, wednesday_morning, operator_host) -> None:
    entry = await setup_entry(hass, automatic_entry())
    assert await hass.config_entries.async_unload(entry.entry_id)
    with pytest.raises(ServiceValidationError) as raised:
        await _call(hass, "get_price_schedule", entry.entry_id)
    assert raised.value.translation_key == "entry_not_loaded"
    assert raised.value.translation_placeholders == {"title": TITLE}


async def test_an_entry_whose_product_left_the_file_has_no_price(hass: HomeAssistant, wednesday_morning, operator_host) -> None:
    entry = await setup_entry(hass, automatic_entry({CONF_ENERGY_PRODUCT: "Renamed away"}))
    with pytest.raises(ServiceValidationError) as raised:
        await _call(hass, "get_price", entry.entry_id)
    assert raised.value.translation_key == "no_price"
    assert raised.value.translation_placeholders == {"title": TITLE}


async def test_the_cheapest_window_is_one_unbroken_stretch(hass: HomeAssistant, wednesday_morning, operator_host) -> None:
    entry = await setup_entry(hass, automatic_entry())
    wednesday_morning.move_to("2026-11-18 20:10:30+01:00")
    # low tariff from 22:00 to 06:00: the first 90 minutes of it
    assert await _call(hass, "get_cheapest_window", entry.entry_id, duration="01:30:00") == {
        "entry": TITLE,
        "duration_minutes": 90,
        "start": "2026-11-18T22:00:00+01:00",
        "end": "2026-11-18T23:30:00+01:00",
        "avg_chf_kwh": 0.18377,
        "avg_at_once_chf_kwh": 0.25944,
    }
    # ten hours do not fit into the low tariff: eight at 0.18377, two at 0.25944
    night = await _call(hass, "get_cheapest_window", entry.entry_id, duration={"hours": 10})
    assert night["avg_chf_kwh"] == 0.1989
    assert (night["start"], night["end"]) == ("2026-11-18T20:11:00+01:00", "2026-11-19T06:11:00+01:00")


async def test_a_window_never_starts_in_the_past_and_ends_in_time(hass: HomeAssistant, wednesday_morning, operator_host) -> None:
    entry = await setup_entry(hass, automatic_entry())
    wednesday_morning.move_to("2026-11-18 23:10:30+01:00")
    plan = await _call(hass, "get_cheapest_window", entry.entry_id, duration="00:20:00", start="2026-11-18 20:00:00")
    assert plan["start"] == "2026-11-18T23:11:00+01:00"
    plan = await _call(hass, "get_cheapest_window", entry.entry_id, duration="02:00:00", end="2026-11-19 01:00:00")
    assert plan["start"] is None and plan["end"] is None and plan["avg_chf_kwh"] is None
    assert plan["avg_at_once_chf_kwh"] == 0.18377
    with pytest.raises(ServiceValidationError) as raised:
        await _call(hass, "get_cheapest_window", entry.entry_id, duration="02:00:00", end="2026-11-18 12:00:00")
    assert raised.value.translation_key == "end_before_start"
    for duration in ("00:00:00", "49:00:00"):
        with pytest.raises(vol.Invalid):
            await _call(hass, "get_cheapest_window", entry.entry_id, duration=duration)


def _by_the_minute(prices, start, end, duration):
    """The answer the slow way: every start minute, every minute of the run."""
    minutes = int(duration.total_seconds() / 60)
    best = None
    for offset in range(int((end - start).total_seconds() / 60) - minutes + 1):
        begin = start + timedelta(minutes=offset)
        run = [prices(begin + timedelta(minutes=m)) for m in range(minutes)]
        if None not in run and (best is None or round(sum(run) / minutes, 5) < best):
            best = round(sum(run) / minutes, 5)
    return best


@pytest.mark.parametrize("minutes", [7, 15, 50, 90, 185])
@pytest.mark.parametrize("seed", range(6))
def test_the_window_matches_trying_every_minute(minutes: int, seed: int) -> None:
    draw = random.Random(seed)
    zone = ZoneInfo("Europe/Zurich")
    # across the hour that comes twice in autumn
    start = datetime(2026, 10, 24, 22, 7, tzinfo=zone).astimezone(timezone.utc)
    table = {}

    def price(when):
        slot = int(when.timestamp() // 900)
        if slot not in table:
            table[slot] = None if draw.random() < 0.04 else round(draw.uniform(-0.05, 0.4), 4)
        return table[slot]

    end = start + timedelta(hours=9, minutes=20)
    duration = timedelta(minutes=minutes)
    found = cheapest_window(lambda when: (price(when), None), start.astimezone(zone), end.astimezone(zone), duration)
    expected = _by_the_minute(price, start, end, duration)
    assert (found["value"] if found else None) == expected
    if found:
        assert found["end"].astimezone(timezone.utc) - found["start"].astimezone(timezone.utc) == duration
        assert start <= found["start"] and found["end"] <= end
