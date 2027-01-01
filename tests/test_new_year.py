"""The change of the year: next year's tariffs from midnight on, also when
the operator does not answer, publishes a file with a bad record, leaves
out end dates or has not replaced its file yet; the price curve of 31
December; the national levies of the new year. And the hour that comes
twice in autumn."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from homeassistant.const import STATE_OFF, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

from custom_components.elcom_tariffs.const import (
    CONF_ENERGY_PRODUCT,
    CONF_GRID_PRODUCT,
    CONF_NATIONAL_LEVIES_RP,
    CONF_NATIONAL_LEVIES_YEAR,
    DOMAIN,
)
from custom_components.elcom_tariffs.coordinator import current_rate, next_switch_time, shared_issue_id
from custom_components.elcom_tariffs.dynamic_prices import dynamic_url, parse_slots
from custom_components.elcom_tariffs.levies import national_levies_of
from custom_components.elcom_tariffs.levies import Levies
from custom_components.elcom_tariffs.price_schedule import combined_price_at, hour_mean, next_change, schedule_attributes
from custom_components.elcom_tariffs.tariff_period import next_selection_change, select_current_tariffs

from .test_tariffs import GRID
from .common import (
    COORDINATOR,
    ENERGY_2027,
    FEES_2026,
    FEES_2027,
    GRID_TWO_RATES,
    GRID_TWO_RATES_2027,
    GREEN,
    MANUAL_PREFIX,
    METERING,
    PREFIX,
    TARIFF_URL,
    TARIFFS_2026,
    TARIFFS_2027,
    automatic_entry,
    manual_entry,
    next_year,
    refresh,
    sample_file,
    setup_entry,
    state_of,
    travel,
    value_of,
)
from .test_dynamic_entry import DynamicHost, dynamic_grid_entry
from .test_dynamic_entry import travel as travel_with_reads
from .test_dynamic_prices import API, DYNAMIC_GRID, published, rising
from .test_tariffs import ENERGY, FEES

PRICE = f"sensor.{PREFIX}_price_current"
PREVIEW = f"sensor.{PREFIX}_price_next_period"
NATIONAL = f"number.{PREFIX}_national_levies"
ZURICH = ZoneInfo("Europe/Zurich")

# Night rate, x 1.081 for VAT: 2026 9 + 6 + 0.5 + 1.5 = 17 Rp, 2027 10 + 7 + 0.6 + 1.5 = 19.1 Rp
NIGHT_2026, NIGHT_2027 = 0.18377, 0.20647
# Weekday 10:00: 2026 12 + 10 + 0.5 + 1.5 = 24 Rp, 2027 13 + 11 + 0.6 + 1.5 = 26.1 Rp
DAY_2026, DAY_2027 = 0.25944, 0.28214


@pytest.fixture
async def new_years_eve(hass, freezer):
    """31 December 2026 (a Thursday), 22:30 in Zurich."""
    await hass.config.async_set_time_zone("Europe/Zurich")
    freezer.move_to("2026-12-31 22:30:00+01:00")
    return freezer


async def test_the_curve_of_new_years_eve_has_next_years_prices_for_tomorrow(hass: HomeAssistant, new_years_eve, operator_host) -> None:
    entry = await setup_entry(hass, automatic_entry())
    attributes = state_of(hass, PRICE).attributes
    assert [slot["value"] for slot in attributes["raw_today"]][-1] == NIGHT_2026
    tomorrow = [slot["value"] for slot in attributes["raw_tomorrow"]]
    assert len(tomorrow) == 24
    assert tomorrow[0] == NIGHT_2027 and tomorrow[10] == DAY_2027  # 1 January 2027 is a Friday
    # the change of the year is a change of price
    assert attributes["next_change"] == "2027-01-01T00:00:00+01:00"
    assert attributes["next_price"] == NIGHT_2027

    response = await hass.services.async_call(
        DOMAIN, "get_price", {"config_entry": entry.entry_id, "datetime": "2027-01-04 10:00:00"}, blocking=True, return_response=True
    )
    assert response["price_chf_kwh"] == DAY_2027

    new_years_eve.move_to("2026-12-31 23:15:00+01:00")
    entry.runtime_data.async_update_listeners()
    await hass.async_block_till_done()
    assert state_of(hass, PRICE).attributes["price_next_hour"] == NIGHT_2027
    assert value_of(hass, PRICE) == NIGHT_2026


async def test_a_product_that_ends_with_the_year_keeps_its_rate_in_the_curve(hass: HomeAssistant, new_years_eve, operator_host) -> None:
    """What replaces it is not known; the curve keeps its shape."""
    await setup_entry(hass, automatic_entry({CONF_GRID_PRODUCT: "Basic Netz"}))
    tomorrow = state_of(hass, PRICE).attributes["raw_tomorrow"]
    # energy 10 (2027) + grid 8 (2026) + levy 0.6 + national 1.5 = 20.1 Rp, x 1.081
    assert len(tomorrow) == 24 and tomorrow[0]["value"] == 0.21728


async def test_todays_levy_goes_on_when_the_next_set_has_none(hass: HomeAssistant, new_years_eve, operator_host) -> None:
    operator_host.files[TARIFF_URL] = sample_file(*TARIFFS_2026, ENERGY_2027, GRID_TWO_RATES_2027)
    await setup_entry(hass, automatic_entry())
    # 10 + 7 + 0.5 (2026) + 1.5 = 19 Rp, x 1.081
    assert state_of(hass, PRICE).attributes["raw_tomorrow"][0]["value"] == 0.20539


async def test_midnight_needs_no_answer_from_the_operator(hass: HomeAssistant, new_years_eve, operator_host) -> None:
    entry = await setup_entry(hass, automatic_entry())
    operator_host.files[TARIFF_URL] = TimeoutError("everybody asks at once")
    await travel(hass, new_years_eve, "2027-01-01 00:00:05+01:00")
    assert value_of(hass, PRICE) == NIGHT_2027
    assert operator_host.fetched == [TARIFF_URL]
    # the next read comes some time in the day, not at the same second everywhere
    assert timedelta(hours=1) <= entry.runtime_data.update_interval <= timedelta(hours=23)
    await refresh(hass, entry)
    assert value_of(hass, PRICE) == NIGHT_2027


async def test_a_failed_read_is_repeated_soon_and_then_less_often(hass: HomeAssistant, wednesday_morning, operator_host) -> None:
    entry = await setup_entry(hass, automatic_entry())
    file, operator_host.files[TARIFF_URL] = operator_host.files[TARIFF_URL], OSError("HTTP 503")
    waits = []
    with patch(COORDINATOR + "random.uniform", return_value=0.0):
        for _ in range(7):
            await refresh(hass, entry)
            waits.append(entry.runtime_data.update_interval)
        assert waits == [timedelta(minutes=m) for m in (15, 30, 60, 120, 240, 240, 240)]
        operator_host.files[TARIFF_URL] = file
        reads = len(operator_host.fetched)
        await travel(hass, wednesday_morning, "2026-11-18 14:00:05+01:00")
    assert len(operator_host.fetched) == reads + 1
    assert entry.runtime_data.update_interval == timedelta(hours=24)


async def test_a_bad_record_does_not_take_the_others_down(hass: HomeAssistant, wednesday_morning, operator_host, caplog) -> None:
    bad = next_year({**ENERGY, "tariffName": "Kaputt"}, {"energy": [{"from": "00:00", "to": "00:00", "price": 0.1}, {"from": "00:00", "to": "12:00", "price": None}]})
    bad_fee = {**METERING, "tariffName": "Messung kaputt", "prices": {"base": None}}
    operator_host.files[TARIFF_URL] = sample_file(*TARIFFS_2026, bad_fee, *TARIFFS_2027, bad)
    entry = await setup_entry(hass, automatic_entry())
    assert value_of(hass, PRICE) == DAY_2026
    assert value_of(hass, PREVIEW) == DAY_2027
    await refresh(hass, entry)
    assert caplog.text.count("left out of the operator's file, not in the expected format: Messung kaputt (AttributeError") == 1


async def test_the_switch_is_not_missed_for_a_record_that_runs_on(hass: HomeAssistant, new_years_eve, operator_host) -> None:
    running_on = {**METERING, "endDate": "2027-12-31"}
    operator_host.files[TARIFF_URL] = sample_file(ENERGY, GRID_TWO_RATES, FEES_2026, running_on, *TARIFFS_2027)
    await setup_entry(hass, automatic_entry())
    await travel(hass, new_years_eve, "2027-01-01 00:00:05+01:00")
    assert value_of(hass, PRICE) == NIGHT_2027


async def test_without_end_dates_the_newer_set_wins(hass: HomeAssistant, freezer, operator_host) -> None:
    """2027 stands first in the file and 2026 never ends: both sets are valid in 2027."""
    open_ended = [{key: value for key, value in record.items() if key != "endDate"} for record in (ENERGY, GRID_TWO_RATES, FEES)]
    operator_host.files[TARIFF_URL] = sample_file(*TARIFFS_2027, *open_ended)
    await hass.config.async_set_time_zone("Europe/Zurich")
    freezer.move_to("2027-01-04 10:00:00+01:00")
    entry = await setup_entry(hass, automatic_entry())
    assert value_of(hass, PRICE) == DAY_2027
    levy = entry.runtime_data.data["municipalities"]["Musterwil"]
    assert levy["rp_kwh"] == 0.6 and len(levy["records"]) == 1  # neither added up nor a choice to make


async def test_a_file_that_is_not_replaced_yet(hass: HomeAssistant, new_years_eve, operator_host, caplog) -> None:
    """Last year's prices go on, although a metering fee is still valid, and the file is looked at now and then."""
    operator_host.files[TARIFF_URL] = sample_file(ENERGY, GRID_TWO_RATES, FEES_2026, {**METERING, "endDate": "2027-12-31"})
    entry = await setup_entry(hass, automatic_entry())
    with patch(COORDINATOR + "random.uniform", return_value=30.0):
        await travel(hass, new_years_eve, "2027-01-01 00:00:05+01:00")
        assert value_of(hass, PRICE) == NIGHT_2026
        assert entry.runtime_data.data["tariff_selection"] == "expired"
        assert len(operator_host.fetched) == 1
        await travel(hass, new_years_eve, "2027-01-01 00:01:00+01:00")
        assert len(operator_host.fetched) == 2  # asked soon, but not at midnight sharp
    assert entry.runtime_data.update_interval == timedelta(hours=6)
    # the window boundaries of the day do not ask the operator
    await travel(hass, new_years_eve, "2027-01-01 06:00:00+01:00")
    assert len(operator_host.fetched) == 2
    assert caplog.text.count("showing the most recent ones instead") == 1

    operator_host.files[TARIFF_URL] = sample_file()
    await travel(hass, new_years_eve, "2027-01-01 06:02:00+01:00")
    assert len(operator_host.fetched) == 3
    assert value_of(hass, PRICE) == DAY_2027


async def test_a_new_set_nothing_can_be_read_from_asks_the_operator(hass: HomeAssistant, new_years_eve, operator_host) -> None:
    broken = next_year(ENERGY, {"energy": [{"price": 0.13}]})
    operator_host.files[TARIFF_URL] = sample_file(*TARIFFS_2026, broken, GRID_TWO_RATES_2027, FEES_2027)
    await setup_entry(hass, automatic_entry())
    assert value_of(hass, PRICE) == NIGHT_2026
    operator_host.files[TARIFF_URL] = sample_file()
    await travel(hass, new_years_eve, "2027-01-01 00:00:05+01:00")
    assert operator_host.fetched == [TARIFF_URL, TARIFF_URL]
    assert value_of(hass, PRICE) == NIGHT_2027


async def test_dynamic_prices_at_new_year(hass: HomeAssistant, new_years_eve, operator_host) -> None:
    """The energy and the levy are next year's in tomorrow's curve; at midnight the prices already read are used."""
    operator_host.files[TARIFF_URL] = sample_file(*TARIFFS_2026, DYNAMIC_GRID, *TARIFFS_2027, next_year(DYNAMIC_GRID))
    with DynamicHost().patched() as host:
        url = API + "?tariff_name=grid_dynamic"
        host.answers[url] = {"prices": published("2026-12-31", grid=rising)["prices"] + published("2027-01-01", grid=rising)["prices"]}
        await setup_entry(hass, dynamic_grid_entry())
        # 00:00: 10 + 5 (dynamic) + 0.6 + 1.5 = 17.1 Rp, x 1.081
        assert state_of(hass, PRICE).attributes["raw_tomorrow"][0]["value"] == 0.18485
        host.answers[url] = TimeoutError("everybody asks at once")
        await travel_with_reads(hass, new_years_eve, "2027-01-01 00:00:05+01:00")
        assert value_of(hass, PRICE) == 0.18485
        assert len(host.calls) == 1


async def test_a_new_address_is_read_right_after_new_year(hass: HomeAssistant, new_years_eve, operator_host) -> None:
    moved = next_year(DYNAMIC_GRID, {"dynamic": {"url": API + "/v3"}})
    operator_host.files[TARIFF_URL] = sample_file(*TARIFFS_2026, DYNAMIC_GRID, *TARIFFS_2027, moved)
    with DynamicHost().patched() as host:
        host.answers = {API + "?tariff_name=grid_dynamic": published("2026-12-31", grid=rising), API + "/v3": published("2027-01-01", grid=rising)}
        await setup_entry(hass, dynamic_grid_entry())
        await travel_with_reads(hass, new_years_eve, "2027-01-01 00:00:05+01:00")
        assert state_of(hass, PRICE).state == STATE_UNKNOWN
        await travel_with_reads(hass, new_years_eve, "2027-01-01 00:00:40+01:00")
        assert value_of(hass, PRICE) == 0.18485


async def test_a_product_that_shares_its_address_next_year_is_no_longer_priced(hass: HomeAssistant, new_years_eve, operator_host) -> None:
    other = next_year({**DYNAMIC_GRID, "tariffName": "Netz Haushalt dynamisch"})
    operator_host.files[TARIFF_URL] = sample_file(*TARIFFS_2026, DYNAMIC_GRID, *TARIFFS_2027, next_year(DYNAMIC_GRID), other)
    issues = ir.async_get(hass)
    with DynamicHost().patched() as host:
        host.answers = {API + "?tariff_name=grid_dynamic": {"prices": published("2026-12-31", grid=rising)["prices"] + published("2027-01-01", grid=rising)["prices"]}}
        entry = await setup_entry(hass, dynamic_grid_entry())
        assert issues.async_get_issue(DOMAIN, shared_issue_id(entry)) is None
        await travel_with_reads(hass, new_years_eve, "2027-01-01 00:00:05+01:00")
        assert state_of(hass, PRICE).state == STATE_UNKNOWN
        issue = issues.async_get_issue(DOMAIN, shared_issue_id(entry))
        assert issue.translation_placeholders == {"operator": "Musterwerk AG", "product": "Netz dynamisch"}
        assert entry.runtime_data._unsub_dynamic_timer is None
        assert await hass.config_entries.async_unload(entry.entry_id)
        assert issues.async_get_issue(DOMAIN, shared_issue_id(entry)) is None


async def test_a_failed_read_leaves_todays_curve_whole(hass: HomeAssistant, wednesday_morning, operator_host) -> None:
    operator_host.files[TARIFF_URL] = sample_file(*TARIFFS_2026, DYNAMIC_GRID)
    with DynamicHost().patched() as host:
        await setup_entry(hass, dynamic_grid_entry())
        lowest = state_of(hass, f"sensor.{PREFIX}_price_lowest_start").state
        host.answers = {API + "?tariff_name=grid_dynamic": TimeoutError("no answer")}
        await travel_with_reads(hass, wednesday_morning, "2026-11-18 12:05:00+01:00")
        assert len(host.calls) == 2
        assert len(state_of(hass, PRICE).attributes["raw_today"]) == 96
        assert state_of(hass, f"sensor.{PREFIX}_price_lowest_start").state == lowest


async def test_the_official_national_levies_follow_the_year(hass: HomeAssistant, new_years_eve, operator_host) -> None:
    entry = await setup_entry(hass, automatic_entry(options={CONF_NATIONAL_LEVIES_RP: 3.03}))
    # tomorrow 00:00: 10 + 7 + 0.6 + 2.85 = 20.45 Rp, x 1.081; the preview too
    assert state_of(hass, PRICE).attributes["raw_tomorrow"][0]["value"] == 0.22106
    assert value_of(hass, PREVIEW) == 0.22106
    assert value_of(hass, NATIONAL) == 3.03
    await travel(hass, new_years_eve, "2027-01-01 00:00:05+01:00")
    assert value_of(hass, NATIONAL) == 2.85
    assert value_of(hass, PRICE) == 0.22106
    assert entry.data[CONF_NATIONAL_LEVIES_YEAR] == 2027

    # what the customer sets afterwards stays, last year's amount included
    await hass.services.async_call("number", "set_value", {"entity_id": NATIONAL, "value": 3.03}, blocking=True)
    await refresh(hass, entry)
    await travel(hass, new_years_eve, "2027-01-02 00:00:05+01:00")
    assert value_of(hass, NATIONAL) == 3.03


@pytest.mark.parametrize("own", [0.0, 1.5])
async def test_an_amount_of_ones_own_stays_as_it_is(hass: HomeAssistant, freezer, operator_host, own) -> None:
    freezer.move_to("2027-02-03 10:00:00+01:00")
    entry = await setup_entry(hass, automatic_entry(options={CONF_NATIONAL_LEVIES_RP: own}))
    assert value_of(hass, NATIONAL) == own
    assert entry.data[CONF_NATIONAL_LEVIES_YEAR] == 2027


async def test_a_manual_entry_follows_the_levies_as_well(hass: HomeAssistant, new_years_eve, operator_host) -> None:
    await setup_entry(hass, manual_entry(options={CONF_NATIONAL_LEVIES_RP: 3.03}))
    price = f"sensor.{MANUAL_PREFIX}_price_current"
    assert value_of(hass, price) == 0.22733  # 18 + 3.03, x 1.081
    assert state_of(hass, price).attributes["raw_tomorrow"][0]["value"] == 0.22539  # 18 + 2.85
    await travel(hass, new_years_eve, "2027-01-01 00:00:05+01:00")
    assert value_of(hass, price) == 0.22539


def test_the_levies_of_a_year_not_published_yet_are_the_latest_known():
    assert [national_levies_of(year) for year in (2025, 2026, 2027, 2031)] == [3.03, 3.03, 2.85, 2.85]


def test_the_day_the_selection_changes():
    a = {"tariffType": "electricity", "tariffName": "A", "startDate": "2026-01-01", "endDate": "2026-12-31"}
    b = {**a, "startDate": "2027-01-01", "endDate": "2027-12-31"}
    fee = {**a, "tariffType": "metering", "endDate": "2027-06-30"}
    feed_in = {**a, "tariffType": "feed_in", "endDate": "2026-12-24"}
    today = date(2026, 12, 22)
    assert next_selection_change([b, a, fee, feed_in, {"tariffType": "grid"}], today) == date(2027, 1, 1)
    assert next_selection_change([a, b], date(2027, 1, 1)) == date(2028, 1, 1)
    assert next_selection_change([a], date(2027, 1, 1)) is None
    assert next_selection_change([{**a, "endDate": "9999-12-31"}], today) is None
    # the prices ran out while the fee is still valid: that is not a current file
    assert select_current_tariffs([a, fee], date(2027, 1, 2)) == ([a, fee], "expired")
    # a levy that ended while the prices go on was dropped
    ended = {**a, "tariffType": "regional_fees"}
    assert select_current_tariffs([ended, b], date(2027, 1, 2)) == ([b], "current")


def test_an_address_that_cannot_be_read_is_none():
    assert dynamic_url({"prices": {"dynamic": {"url": "https://[broken/api"}}}) is None


def test_the_hour_that_comes_twice_in_autumn():
    first = datetime(2027, 10, 31, 2, 45, tzinfo=ZURICH)
    product = {"dynamic_active": True, "dynamic": True, "windows": []}
    second = next_switch_time([product], first)
    assert second.isoformat() == "2027-10-31T02:00:00+01:00"
    assert next_switch_time([product], second).isoformat() == "2027-10-31T02:15:00+01:00"
    assert next_switch_time([product], second.replace(minute=45)).isoformat() == "2027-10-31T03:00:00+01:00"
    # and the hour that is left out in spring
    assert next_switch_time([product], datetime(2027, 3, 28, 1, 45, tzinfo=ZURICH)).timestamp() == datetime(2027, 3, 28, 3, 0, tzinfo=ZURICH).timestamp()

    product["slots"] = parse_slots(published("2027-10-31", quarters=100, grid=lambda index: 0.01 * (index // 4)), "grid")
    mean = hour_mean(lambda when: current_rate(product, when))
    assert mean(first.replace(minute=0))[0] == 2.0
    assert mean(second)[0] == 3.0


HIGH_TARIFF = f"binary_sensor.{PREFIX}_high_tariff"
CALENDAR = f"calendar.{PREFIX}_tariff"
GREEN_RATE = f"sensor.{PREFIX}_energy_green_energie"
GREEN_HIGH = f"sensor.{PREFIX}_energy_green_energie_high"
METER = f"sensor.{PREFIX}_metering_messung_standard"
ONE_RATE_2027 = next_year(ENERGY, {"energy": [{"from": "00:00", "to": "00:00", "price": 0.11}], "base": {}})
GRID_ONE_RATE_2027 = next_year(GRID_TWO_RATES, {"energy": [{"from": "00:00", "to": "00:00", "price": 0.09}], "base": {"price": 0}})
GREEN_TWO_RATES_2027 = next_year(GREEN, {"energy": ENERGY_2027["prices"]["energy"], "base": {}})
GREEN_NAMED_2027 = next_year({**GREEN, "tariffName": "Green Energie 2027"}, {"energy": [{"from": "00:00", "to": "00:00", "price": 0.15}], "base": {}})
METERING_NAMED_2027 = next_year({**METERING, "tariffName": "Messung Standard 2027"}, {"base": {"price": 4.0, "priceUnit": "CHF/M"}})


async def test_a_tariff_that_loses_its_second_rate_with_the_year(hass: HomeAssistant, new_years_eve, operator_host) -> None:
    # one rate for energy and for the grid from 2027 (two for the grid alone would keep high and low tariff)
    operator_host.files[TARIFF_URL] = sample_file(*TARIFFS_2026, ONE_RATE_2027, GRID_ONE_RATE_2027, FEES_2027)
    entry = await setup_entry(hass, automatic_entry())
    assert state_of(hass, HIGH_TARIFF).state == STATE_OFF  # low tariff at 22:30
    registry = er.async_get(hass)
    assert registry.async_get(CALENDAR) is not None and registry.async_get(f"sensor.{PREFIX}_energy_basic_energie_high") is not None

    await travel(hass, new_years_eve, "2027-01-01 00:00:05+01:00")
    # no "off", which would say low tariff
    assert state_of(hass, HIGH_TARIFF).state == STATE_UNAVAILABLE
    assert state_of(hass, CALENDAR).state == STATE_UNAVAILABLE
    assert state_of(hass, f"sensor.{PREFIX}_tariff_level").state == "Flat tariff"

    # after the next start nothing of the two rates is left behind
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    for entity_id in (HIGH_TARIFF, CALENDAR, f"sensor.{PREFIX}_energy_basic_energie_high", f"sensor.{PREFIX}_energy_basic_energie_low"):
        assert registry.async_get(entity_id) is None, entity_id
    assert value_of(hass, f"sensor.{PREFIX}_energy_basic_energie") == 0.11


async def test_a_tariff_that_gets_a_second_rate_with_the_year(hass: HomeAssistant, new_years_eve, operator_host) -> None:
    operator_host.files[TARIFF_URL] = sample_file(*TARIFFS_2026, GREEN_TWO_RATES_2027, next_year(GRID), FEES_2027)
    await setup_entry(hass, automatic_entry({CONF_ENERGY_PRODUCT: "Green Energie", CONF_GRID_PRODUCT: "Basic Netz"}))
    registry = er.async_get(hass)
    assert registry.async_get(HIGH_TARIFF) is None and registry.async_get(CALENDAR) is None

    await travel(hass, new_years_eve, "2027-01-01 00:00:05+01:00")
    assert state_of(hass, HIGH_TARIFF).state == STATE_OFF
    assert state_of(hass, CALENDAR).state == "on"
    assert value_of(hass, GREEN_HIGH) == 0.13


async def test_a_product_with_the_new_year_in_its_name_keeps_its_entity(hass: HomeAssistant, wednesday_morning, operator_host) -> None:
    """Not the entry's own products, which are followed anyway, but the others of the file."""
    operator_host.files[TARIFF_URL] = sample_file(*TARIFFS_2026)
    entry = await setup_entry(hass, automatic_entry())
    assert value_of(hass, GREEN_RATE) == 0.14 and value_of(hass, METER) == 3.5
    registry = er.async_get(hass)
    unique_id = registry.async_get(GREEN_RATE).unique_id

    operator_host.files[TARIFF_URL] = sample_file(ENERGY_2027, GRID_TWO_RATES_2027, FEES_2027, GREEN_NAMED_2027, METERING_NAMED_2027)
    wednesday_morning.move_to("2027-01-04 10:00:00+01:00")
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert value_of(hass, GREEN_RATE) == 0.15 and value_of(hass, METER) == 4.0
    assert registry.async_get(GREEN_RATE).unique_id == unique_id
    assert "Green Energie 2027" in state_of(hass, GREEN_RATE).name
    assert registry.async_get(GREEN_RATE + "_2027") is None and registry.async_get(METER + "_2027") is None
    assert value_of(hass, PRICE) == DAY_2027


async def test_the_entity_made_at_midnight_gives_way_to_the_one_from_before(hass: HomeAssistant, new_years_eve, operator_host) -> None:
    """At midnight the product of the new name is a new entity, as the old one is still loaded; from the next start on the old one goes on."""
    operator_host.files[TARIFF_URL] = sample_file(*TARIFFS_2026, *TARIFFS_2027, GREEN_NAMED_2027)
    entry = await setup_entry(hass, automatic_entry())
    await travel(hass, new_years_eve, "2027-01-01 00:00:05+01:00")
    assert state_of(hass, GREEN_RATE).state == STATE_UNAVAILABLE
    assert value_of(hass, GREEN_RATE + "_2027") == 0.15

    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert er.async_get(hass).async_get(GREEN_RATE + "_2027") is None
    assert value_of(hass, GREEN_RATE) == 0.15


async def test_two_products_that_differ_in_the_year_only_stay_two(hass: HomeAssistant, wednesday_morning, operator_host) -> None:
    operator_host.files[TARIFF_URL] = sample_file(*TARIFFS_2026, {**GREEN, "tariffName": "Green Energie 2027", "prices": {"energy": [{"from": "00:00", "to": "00:00", "price": 0.15}], "base": {}}})
    entry = await setup_entry(hass, automatic_entry())
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert value_of(hass, GREEN_RATE) == 0.14 and value_of(hass, GREEN_RATE + "_2027") == 0.15


def test_without_dynamic_prices_the_search_for_the_next_change_ends_soon():
    """The operator does not answer and the last published price is past: 400 days by the quarter held Home Assistant up."""
    now = datetime(2027, 1, 1, 10, 7, tzinfo=ZURICH)
    flat = {"windows": [{"from": "00:00", "to": "00:00", "from_min": 0, "to_min": 0, "weekdays": None, "months": None, "rp_kwh": 12.0, "level": "flat"}]}
    asked = 0

    def counted(price_at):
        def at(when):
            nonlocal asked
            asked += 1
            return price_at(when)

        return at

    for slots in ([], [{"start": now - timedelta(hours=3), "end": now - timedelta(hours=2), "rp_kwh": 9.0}]):
        grid = {"dynamic": True, "dynamic_active": True, "slots": slots, "windows": []}
        price_at = counted(combined_price_at(flat, grid, lambda _when: 0.5, Levies(1.5, 8.1, 0.0)))
        assert next_change(price_at, [flat, grid], now) is None
        attributes = schedule_attributes(price_at, [flat, grid], now)
        assert attributes["next_change"] is None and len(attributes["raw_today"]) == len(slots) * 4
    assert asked < 2000
    # with prices, the change is found as before
    grid = {"dynamic": True, "dynamic_active": True, "windows": [], "slots": [
        {"start": now.replace(minute=0), "end": now.replace(minute=15), "rp_kwh": 9.0},
        {"start": now.replace(minute=15), "end": now.replace(minute=30), "rp_kwh": 9.5},
    ]}
    assert next_change(combined_price_at(flat, grid, lambda _when: 0.5, Levies(1.5, 8.1, 0.0)), [flat, grid], now) == now.replace(minute=15)
