"""An entry on a dynamic product, after a real setup: the combined price
by the quarter of an hour with levies and VAT, the price curve as far as
it is published, the reads between two reads of the tariff file, what
happens while the operator does not answer, the actions, the diagnostics
and the setup dialog. Every network call is faked."""
from __future__ import annotations

from contextlib import contextmanager
from unittest.mock import patch

import pytest
from homeassistant import config_entries
from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.elcom_tariffs.const import (
    CONF_ENERGY_PRODUCT,
    CONF_GRID_INCLUDES_LEVIES,
    CONF_GRID_PRODUCT,
    CONF_MUNICIPALITY,
    CONF_NATIONAL_LEVIES_RP,
    CONF_OPERATOR_ID,
    CONF_VAT_EXEMPT_LEVIES_RP,
    CONF_VAT_PERCENT,
    DOMAIN,
)
from custom_components.elcom_tariffs.diagnostics import async_get_config_entry_diagnostics
from custom_components.elcom_tariffs.dynamic_prices import parse_slots

from .common import (
    COORDINATOR,
    FLOW,
    OPERATOR_ID,
    PREFIX,
    TARIFF_URL,
    TARIFFS_2026,
    TARIFFS_2027,
    automatic_entry,
    next_year,
    refresh,
    sample_file,
    setup_entry,
    state_of,
    value_of,
)
from .test_dynamic_prices import API, DYNAMIC_ENERGY, DYNAMIC_GRID, published, rising

GRID_URL = API + "?tariff_name=grid_dynamic"
ENERGY_URL = API + "?tariff_name=electricity_dynamic"
OTHER_GRID = {**DYNAMIC_GRID, "tariffName": "Netz dynamisch Gewerbe", "prices": {"dynamic": {"url": API + "?tariff_name=business"}}}
UNPRICED = {**DYNAMIC_GRID, "tariffName": "Netz ohne Adresse", "prices": {"base": {"price": 0}}}

PRICE = f"sensor.{PREFIX}_price_current"
PRICE_HIGH = f"sensor.{PREFIX}_price_high"
PREVIEW = f"sensor.{PREFIX}_price_next_period"
LEVEL = f"sensor.{PREFIX}_tariff_level"
GRID_RATE = f"sensor.{PREFIX}_grid_netz_dynamisch"
ENERGY_RATE = f"sensor.{PREFIX}_energy_energie_dynamisch"

TODAY, TOMORROW = "2026-11-18", "2026-11-19"


class DynamicHost:
    """The operators' price interfaces: `answers` maps an address to what
    it returns (or to the exception asking it raises)."""

    def __init__(self) -> None:
        self.answers: dict[str, dict | Exception] = {
            GRID_URL: published(TODAY, grid=rising),
            ENERGY_URL: published(TODAY, electricity=lambda index: 0.10 + 0.002 * (index // 4)),
        }
        self.calls: list[tuple[str, str]] = []

    async def _fetch(self, session, url, component, now, headers=None) -> list[dict]:
        self.calls.append((url, component))
        answer = self.answers.get(url, {})
        if isinstance(answer, Exception):
            raise answer
        return parse_slots(answer, component)

    @contextmanager
    def patched(self):
        with (
            patch(COORDINATOR + "async_fetch_slots", self._fetch),
            patch(FLOW + "async_fetch_slots", self._fetch),
            patch(COORDINATOR + "random.uniform", return_value=30.0),
        ):
            yield self


@pytest.fixture
def dynamic_host(operator_host):
    """The operator's file with dynamic products next to the usual ones, and the price interfaces behind them."""
    operator_host.files[TARIFF_URL] = sample_file(*TARIFFS_2026, DYNAMIC_GRID, OTHER_GRID, DYNAMIC_ENERGY, UNPRICED, *TARIFFS_2027)
    with DynamicHost().patched() as host:
        yield host


def dynamic_grid_entry(**data):
    return automatic_entry({CONF_GRID_PRODUCT: "Netz dynamisch", **data})


async def travel(hass: HomeAssistant, freezer, when: str) -> None:
    """Let the clock reach `when`, run the timers due by then and the reads they start."""
    freezer.move_to(when)
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_the_price_follows_the_grid_rate_of_the_quarter(hass: HomeAssistant, wednesday_morning, dynamic_host) -> None:
    await setup_entry(hass, dynamic_grid_entry())
    # 10:00: energy 12 (high tariff) + grid 9.0 (quarter 40) + levy 0.5 + national 1.5 = 23 Rp, x 1.081
    assert value_of(hass, PRICE) == 0.24863
    assert value_of(hass, GRID_RATE) == 0.09
    attributes = state_of(hass, PRICE).attributes
    assert attributes["grid_rp_kwh"] == 9.0 and attributes["energy_rp_kwh"] == 12.0
    assert attributes["grid_product"] == "Netz dynamisch"
    assert attributes["tariff_level"] == "High tariff"  # the level is the energy product's
    assert dynamic_host.calls == [(GRID_URL, "grid")]

    await travel(hass, wednesday_morning, "2026-11-18 10:15:00+01:00")
    assert value_of(hass, PRICE) == 0.24971  # grid 9.1
    assert value_of(hass, GRID_RATE) == 0.091
    assert dynamic_host.calls == [(GRID_URL, "grid")]  # the price moved on without asking the operator again


async def test_the_curve_is_by_the_quarter_and_ends_with_the_published_prices(hass: HomeAssistant, wednesday_morning, dynamic_host) -> None:
    await setup_entry(hass, dynamic_grid_entry())
    attributes = state_of(hass, PRICE).attributes
    today = attributes["raw_today"]
    assert len(today) == 96
    assert today[40] == {"start": "2026-11-18T10:00:00+01:00", "end": "2026-11-18T10:15:00+01:00", "value": 0.24863}
    assert attributes["raw_tomorrow"] == []  # not published yet
    assert attributes["min_today"] == today[0]["value"] == 0.17296  # 00:00: 9 + 5.0 + 0.5 + 1.5 = 16 Rp, x 1.081
    assert attributes["next_change"] == "2026-11-18T10:15:00+01:00"
    assert attributes["next_price"] == 0.24971
    assert attributes["price_next_hour"] == 0.25295  # 11:00: grid 9.4


async def test_only_the_chosen_dynamic_product_gets_a_sensor(hass: HomeAssistant, wednesday_morning, dynamic_host) -> None:
    await setup_entry(hass, dynamic_grid_entry())
    registry = er.async_get(hass)
    assert registry.async_get(GRID_RATE) is not None
    assert registry.async_get(f"sensor.{PREFIX}_grid_netz_dynamisch_gewerbe") is None
    assert registry.async_get(ENERGY_RATE) is None
    assert registry.async_get(f"sensor.{PREFIX}_grid_netz_ohne_adresse") is None
    attributes = state_of(hass, GRID_RATE).attributes
    assert attributes["dynamic"] is True
    assert attributes["prices_until"] == "2026-11-19T00:00:00+01:00"
    assert attributes["current_level"] == "Dynamic tariff"
    assert attributes["base_price_chf_month"] == 3.0


async def test_an_entry_on_other_products_never_asks_for_dynamic_prices(hass: HomeAssistant, wednesday_morning, dynamic_host) -> None:
    entry = await setup_entry(hass, automatic_entry())
    assert dynamic_host.calls == []
    assert er.async_get(hass).async_get(GRID_RATE) is None
    assert value_of(hass, PRICE) == 0.25944  # as without the dynamic products in the file
    assert len(state_of(hass, PRICE).attributes["raw_today"]) == 24
    assert entry.runtime_data._unsub_dynamic_timer is None
    await travel(hass, wednesday_morning, "2026-11-18 13:00:00+01:00")
    assert dynamic_host.calls == []


async def test_the_prices_are_read_again_every_hour_until_tomorrow_is_complete(hass: HomeAssistant, wednesday_morning, dynamic_host) -> None:
    await setup_entry(hass, dynamic_grid_entry())
    await travel(hass, wednesday_morning, "2026-11-18 11:00:00+01:00")
    assert len(dynamic_host.calls) == 1  # an hour and some seconds, so that not everybody asks at once
    await travel(hass, wednesday_morning, "2026-11-18 11:00:31+01:00")
    assert len(dynamic_host.calls) == 2

    tomorrow = published(TOMORROW, grid=lambda index: 0.07)
    dynamic_host.answers[GRID_URL] = {"prices": published(TODAY, grid=rising)["prices"] + tomorrow["prices"]}
    await travel(hass, wednesday_morning, "2026-11-18 12:01:02+01:00")
    assert len(dynamic_host.calls) == 3
    attributes = state_of(hass, PRICE).attributes
    assert len(attributes["raw_tomorrow"]) == 96
    assert attributes["raw_tomorrow"][0]["value"] == 0.19458  # 00:00: 9 + 7 + 0.5 + 1.5 = 18 Rp, x 1.081
    assert state_of(hass, GRID_RATE).attributes["prices_until"] == "2026-11-20T00:00:00+01:00"
    # everything up to the end of tomorrow is known: the next read is six hours away
    await travel(hass, wednesday_morning, "2026-11-18 17:00:00+01:00")
    assert len(dynamic_host.calls) == 3
    await travel(hass, wednesday_morning, "2026-11-18 18:01:33+01:00")
    assert len(dynamic_host.calls) == 4


async def test_the_daily_read_of_the_tariff_file_keeps_the_prices(hass: HomeAssistant, wednesday_morning, dynamic_host) -> None:
    entry = await setup_entry(hass, dynamic_grid_entry())
    dynamic_host.answers[GRID_URL] = TimeoutError("no answer")
    await refresh(hass, entry)
    assert len(dynamic_host.calls) == 2
    assert value_of(hass, PRICE) == 0.24863  # the prices published before still apply


async def test_without_an_answer_there_is_no_price_and_it_is_said_once(hass: HomeAssistant, wednesday_morning, dynamic_host, caplog) -> None:
    dynamic_host.answers[GRID_URL] = TimeoutError("no answer")
    await setup_entry(hass, dynamic_grid_entry())
    assert state_of(hass, PRICE).state == STATE_UNKNOWN  # no price, rather than one without its grid part
    assert state_of(hass, GRID_RATE).state == STATE_UNKNOWN
    assert state_of(hass, PRICE).attributes["raw_today"] == []
    assert "calculation" not in state_of(hass, PRICE).attributes
    assert state_of(hass, LEVEL).state == "High tariff"  # what does not depend on the operator's answer stays

    # tried again after ten minutes, without a second warning
    await travel(hass, wednesday_morning, "2026-11-18 10:10:31+01:00")
    assert len(dynamic_host.calls) == 2
    assert caplog.text.count("dynamic prices could not be read") == 1
    assert "TimeoutError: no answer" in caplog.text

    dynamic_host.answers[GRID_URL] = published(TODAY, grid=rising)
    await travel(hass, wednesday_morning, "2026-11-18 10:21:02+01:00")
    assert value_of(hass, PRICE) == 0.24971  # 10:15-10:30
    assert caplog.text.count("dynamic prices are being read again") == 1


def standard_rule_for_the_sample(grid: str = "Doppel Netz"):
    """The sample operator gets a rule like the one EKZ states in its tariff sheet."""
    return patch.dict(
        "custom_components.elcom_tariffs.dynamic_prices._STANDARD_RULES",
        {"example.invalid/api/v1/tariffs": {"hour": 20, "grid": grid, "electricity": "Green Energie"}},
    )


async def test_while_the_prices_are_missing_the_operators_standard_tariff_applies(hass: HomeAssistant, wednesday_morning, dynamic_host) -> None:
    dynamic_host.answers[GRID_URL] = TimeoutError("no answer")
    with standard_rule_for_the_sample():
        await setup_entry(hass, dynamic_grid_entry())
        # energy 12 + the standard grid product's high rate 10 + levy 0.5 + national 1.5 = 24 Rp, x 1.081
        assert value_of(hass, PRICE) == 0.25944
        assert value_of(hass, GRID_RATE) == 0.10
        assert state_of(hass, PRICE).attributes["standard_tariff_in_force"] == ["Doppel Netz"]
        assert state_of(hass, GRID_RATE).attributes["standard_tariff_in_force"] == "Doppel Netz"
        assert state_of(hass, PRICE).attributes["grid_product"] == "Netz dynamisch"  # the entry's product stays named

        dynamic_host.answers[GRID_URL] = published(TODAY, grid=rising)
        await travel(hass, wednesday_morning, "2026-11-18 10:21:02+01:00")
        assert value_of(hass, PRICE) == 0.24971  # the published price of 10:15-10:30 again
        assert state_of(hass, PRICE).attributes["standard_tariff_in_force"] == []
        assert state_of(hass, GRID_RATE).attributes["standard_tariff_in_force"] is None


async def test_tomorrow_counts_as_missing_only_from_the_operators_hour(hass: HomeAssistant, wednesday_morning, dynamic_host) -> None:
    with standard_rule_for_the_sample():
        await setup_entry(hass, dynamic_grid_entry())  # today is published, tomorrow is not
        assert len(state_of(hass, PRICE).attributes["raw_today"]) == 96
        assert state_of(hass, PRICE).attributes["raw_tomorrow"] == []  # not out yet, and not yet missing

        await travel(hass, wednesday_morning, "2026-11-18 19:30:00+01:00")
        assert state_of(hass, PRICE).attributes["raw_tomorrow"] == []

        # asked again after 20:00 and still nothing for tomorrow: the standard tariff applies to it
        await travel(hass, wednesday_morning, "2026-11-18 21:05:00+01:00")
        tomorrow = state_of(hass, PRICE).attributes["raw_tomorrow"]
        assert len(tomorrow) == 96
        assert tomorrow[40]["value"] == 0.25944  # 10:00, as above
        assert state_of(hass, PRICE).attributes["standard_tariff_in_force"] == []  # today's prices are the published ones

        dynamic_host.answers[GRID_URL] = {"prices": published(TODAY, grid=rising)["prices"] + published(TOMORROW, grid=rising)["prices"]}
        await travel(hass, wednesday_morning, "2026-11-18 22:10:00+01:00")
        assert state_of(hass, PRICE).attributes["raw_tomorrow"][40]["value"] == 0.24863  # published after all


async def test_a_standard_product_the_file_does_not_hold_leaves_the_price_unknown(hass: HomeAssistant, wednesday_morning, dynamic_host) -> None:
    dynamic_host.answers[GRID_URL] = TimeoutError("no answer")
    with standard_rule_for_the_sample(grid="Netz Standard 400"):
        await setup_entry(hass, dynamic_grid_entry())
        assert state_of(hass, PRICE).state == STATE_UNKNOWN
        assert "standard_tariff_in_force" not in state_of(hass, PRICE).attributes


async def test_an_answer_without_the_products_component_is_no_price(hass: HomeAssistant, wednesday_morning, dynamic_host, caplog) -> None:
    dynamic_host.answers[GRID_URL] = published(TODAY, feed_in=rising)  # as one operator answers for its dynamic grid product
    await setup_entry(hass, dynamic_grid_entry())
    assert state_of(hass, PRICE).state == STATE_UNKNOWN
    assert "the answer holds no grid price per kWh" in caplog.text


async def test_energy_and_grid_can_both_be_dynamic(hass: HomeAssistant, wednesday_morning, dynamic_host) -> None:
    await setup_entry(hass, dynamic_grid_entry(**{CONF_ENERGY_PRODUCT: "Energie dynamisch"}))
    assert sorted(dynamic_host.calls) == [(ENERGY_URL, "electricity"), (GRID_URL, "grid")]
    # 10:00: energy 10 + 0.2 x 10 = 12.0, grid 9.0, levy 0.5, national 1.5 = 23 Rp, x 1.081
    assert value_of(hass, PRICE) == 0.24863
    assert value_of(hass, ENERGY_RATE) == 0.12
    assert state_of(hass, LEVEL).state == "Dynamic tariff"
    assert state_of(hass, LEVEL).attributes["next_change"] is None  # one level only; the end of the prices is no change
    assert state_of(hass, PRICE).attributes["tariff_level"] == "Dynamic tariff"
    assert state_of(hass, PRICE_HIGH).state == STATE_UNKNOWN  # a price by the quarter has no high and low rate
    registry = er.async_get(hass)
    assert registry.async_get(f"binary_sensor.{PREFIX}_high_tariff") is None
    assert registry.async_get(f"calendar.{PREFIX}_tariff") is None


async def test_one_energy_rate_with_a_dynamic_grid_tariff_is_no_flat_rate(hass: HomeAssistant, wednesday_morning, dynamic_host) -> None:
    await setup_entry(hass, dynamic_grid_entry(**{CONF_ENERGY_PRODUCT: "Green Energie"}))
    assert state_of(hass, LEVEL).state == "Dynamic tariff"
    assert state_of(hass, LEVEL).attributes["next_change"] is None
    attributes = state_of(hass, PRICE).attributes
    assert attributes["tariff_level"] == attributes["next_level"] == "Dynamic tariff"


async def test_one_energy_rate_with_one_fixed_grid_rate_stays_a_flat_rate(hass: HomeAssistant, wednesday_morning, dynamic_host) -> None:
    await setup_entry(hass, automatic_entry({CONF_ENERGY_PRODUCT: "Green Energie", CONF_GRID_PRODUCT: "Basic Netz"}))
    assert state_of(hass, LEVEL).state == state_of(hass, PRICE).attributes["tariff_level"] == "Flat tariff"


LOWEST = f"sensor.{PREFIX}_price_lowest_start"
HIGHEST = f"sensor.{PREFIX}_price_highest_start"


async def test_when_the_price_of_the_day_is_lowest_and_highest(hass: HomeAssistant, wednesday_morning, dynamic_host) -> None:
    await setup_entry(hass, dynamic_grid_entry())
    curve = state_of(hass, PRICE).attributes["raw_today"]
    low, high = min(curve, key=lambda slot: slot["value"]), max(curve, key=lambda slot: slot["value"])
    lowest, highest = state_of(hass, LOWEST), state_of(hass, HIGHEST)
    # the state is a moment in time, usable as the `at:` of a time trigger
    assert dt_util.parse_datetime(lowest.state) == dt_util.parse_datetime(low["start"])
    assert dt_util.parse_datetime(highest.state) == dt_util.parse_datetime(high["start"])
    assert lowest.attributes["device_class"] == "timestamp"
    assert lowest.attributes["price"] == low["value"] and lowest.attributes["end"] == low["end"]
    assert highest.attributes["price"] == high["value"] and highest.attributes["end"] == high["end"]
    assert lowest.attributes["price"] < highest.attributes["price"]

    # the next day: nothing published for it yet, so nothing to name
    await travel(hass, wednesday_morning, "2026-11-19 00:00:05+01:00")
    assert state_of(hass, LOWEST).state == STATE_UNKNOWN


async def test_an_entry_on_fixed_rates_has_no_such_sensors(hass: HomeAssistant, wednesday_morning, dynamic_host) -> None:
    await setup_entry(hass, automatic_entry())
    assert hass.states.get(LOWEST) is None and hass.states.get(HIGHEST) is None
    assert er.async_get(hass).async_get(LOWEST) is None


async def test_next_years_dynamic_product_is_neither_previewed_nor_announced(hass: HomeAssistant, wednesday_morning, operator_host) -> None:
    operator_host.files[TARIFF_URL] = sample_file(*TARIFFS_2026, DYNAMIC_GRID, *TARIFFS_2027, next_year(DYNAMIC_GRID))
    with DynamicHost().patched():
        entry = await setup_entry(hass, dynamic_grid_entry())
    assert entry.state is config_entries.ConfigEntryState.LOADED
    assert state_of(hass, PREVIEW).state == STATE_UNKNOWN
    assert "next_period_notified" not in entry.data  # nothing was announced


async def _call(hass: HomeAssistant, action: str, entry_id: str, **fields) -> dict:
    return await hass.services.async_call(DOMAIN, action, {"config_entry": entry_id, **fields}, blocking=True, return_response=True)


async def test_the_actions_answer_for_a_dynamic_price(hass: HomeAssistant, wednesday_morning, dynamic_host) -> None:
    entry = await setup_entry(hass, dynamic_grid_entry())
    now = await _call(hass, "get_price", entry.entry_id)
    assert now["price_chf_kwh"] == 0.24863
    assert now["valid_until"] == "2026-11-18T10:15:00+01:00"
    assert now["next_price_chf_kwh"] == 0.24971
    later = await _call(hass, "get_price", entry.entry_id, datetime="2026-11-19 10:00:00")
    assert later["price_chf_kwh"] is None  # not published yet

    schedule = await _call(hass, "get_price_schedule", entry.entry_id, cheapest_hours=2)
    slots = schedule["slots"]
    # hourly as for every other entry: the mean of the hour's four quarters
    assert slots[0] == {"start": "2026-11-18T10:00:00+01:00", "end": "2026-11-18T11:00:00+01:00", "value": 0.25025, "tariff_level_key": "high"}
    assert len(slots) == 14 + 24
    assert [slot["value"] for slot in slots[14:]] == [None] * 24  # tomorrow has no price yet
    # the grid rate rises through the day faster than the low tariff at 22:00 makes up for
    assert [slot["start"][11:16] for slot in schedule["cheapest"]] == ["10:00", "11:00"]
    assert schedule["min_chf_kwh"] == 0.25025


async def test_the_diagnostics_say_where_the_prices_come_from(hass: HomeAssistant, wednesday_morning, dynamic_host) -> None:
    entry = await setup_entry(hass, dynamic_grid_entry())
    products = (await async_get_config_entry_diagnostics(hass, entry))["coordinator"]["grid_products"]
    chosen = products["Netz dynamisch"]
    assert chosen["dynamic"] is True and chosen["dynamic_read"] is True
    assert chosen["dynamic_url"] == GRID_URL and chosen["dynamic_component"] == "grid"
    assert chosen["dynamic_slots"] == 96
    assert chosen["dynamic_first"] == "2026-11-18T00:00:00+01:00" and chosen["dynamic_last"] == "2026-11-19T00:00:00+01:00"
    other = products["Netz dynamisch Gewerbe"]
    assert other["dynamic_read"] is False and other["dynamic_slots"] == 0 and other["dynamic_first"] is None
    assert "dynamic" not in products["Doppel Netz"]
    assert "Netz ohne Adresse" not in products


async def _location_step(hass: HomeAssistant):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {"operator_search": "Muster", CONF_OPERATOR_ID: OPERATOR_ID, "manual_url": ""}
    )


def _offered(result, field: str) -> list[str]:
    return next(list(validator.container) for key, validator in result["data_schema"].schema.items() if key == field)


async def test_setup_offers_dynamic_products_and_checks_their_prices(hass: HomeAssistant, wednesday_morning, dynamic_host) -> None:
    result = await _location_step(hass)
    assert result["step_id"] == "location"
    assert _offered(result, CONF_GRID_PRODUCT) == ["Basic Netz", "Doppel Netz", "Netz dynamisch", "Netz dynamisch Gewerbe"]
    assert "Energie dynamisch" in _offered(result, CONF_ENERGY_PRODUCT)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_MUNICIPALITY: "Musterwil", CONF_ENERGY_PRODUCT: "Basic Energie", CONF_GRID_PRODUCT: "Netz dynamisch", CONF_GRID_INCLUDES_LEVIES: True},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_GRID_PRODUCT] == "Netz dynamisch"
    await hass.async_block_till_done()
    # the entry a finished setup starts: 12 + 9.0 + 0.5 = 21.5 Rp (the grid rate includes the federal levies), x 1.081
    assert value_of(hass, f"sensor.elcom_musterwerk_ag_{result['result'].entry_id[-4:].lower()}_price_current") == 0.23241


@pytest.mark.parametrize("answer", [TimeoutError("no answer"), published(TODAY, feed_in=rising)])
async def test_setup_refuses_a_dynamic_product_whose_prices_cannot_be_read(hass: HomeAssistant, wednesday_morning, dynamic_host, answer) -> None:
    dynamic_host.answers[GRID_URL] = answer
    result = await _location_step(hass)
    chosen = {CONF_MUNICIPALITY: "Beispielingen", CONF_ENERGY_PRODUCT: "Green Energie", CONF_GRID_PRODUCT: "Netz dynamisch", CONF_GRID_INCLUDES_LEVIES: False}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], chosen)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "location"
    assert result["errors"] == {"base": "dynamic_prices_unavailable"}
    assert result["description_placeholders"] == {"operator": "Musterwerk AG", "levies": "3.03", "levies_hint": "", "product": "Netz dynamisch"}
    # the form comes back as it was filled in
    defaults = {str(key): key.default() for key in result["data_schema"].schema}
    assert defaults == chosen

    # with another product the setup goes through
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {**chosen, CONF_GRID_PRODUCT: "Basic Netz"})
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_setup_refuses_a_dynamic_product_that_names_no_address(hass: HomeAssistant, wednesday_morning, operator_host, dynamic_host) -> None:
    """Rates of its own in the file, marked as dynamic, but nowhere to read the prices from."""
    no_address = {
        **DYNAMIC_GRID,
        "tariffName": "Netz dynamisch ohne Adresse",
        "prices": {"base": {"price": 3.0, "priceUnit": "CHF/M"}, "energy": [{"from": "00:00", "to": "00:00", "price": 0.09, "priceUnit": "CHF/kWh"}]},
    }
    operator_host.files[TARIFF_URL] = sample_file(*TARIFFS_2026, no_address)
    result = await _location_step(hass)
    assert "Netz dynamisch ohne Adresse" in _offered(result, CONF_GRID_PRODUCT)
    chosen = {CONF_MUNICIPALITY: "Musterwil", CONF_ENERGY_PRODUCT: "Basic Energie", CONF_GRID_PRODUCT: "Netz dynamisch ohne Adresse", CONF_GRID_INCLUDES_LEVIES: False}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], chosen)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "dynamic_prices_unavailable"}
    assert result["description_placeholders"] == {"operator": "Musterwerk AG", "levies": "3.03", "levies_hint": "", "product": "Netz dynamisch ohne Adresse"}
    # nothing was asked of a price interface: there is none to ask
    assert dynamic_host.calls == []


SHARED_URL = API + "/shared"
SHARED_HOME = {**DYNAMIC_GRID, "tariffName": "Netz Haushalt dynamisch", "prices": {"dynamic": {"url": SHARED_URL}}}
SHARED_BUSINESS = {**DYNAMIC_GRID, "tariffName": "Netz Gewerbe dynamisch", "prices": {"dynamic": {"url": SHARED_URL}}}


@pytest.fixture
def shared_host(operator_host, dynamic_host):
    """Two dynamic grid products the file gives one and the same address."""
    operator_host.files[TARIFF_URL] = sample_file(*TARIFFS_2026, DYNAMIC_GRID, SHARED_HOME, SHARED_BUSINESS, *TARIFFS_2027)
    dynamic_host.answers[SHARED_URL] = published(TODAY, grid=rising)
    return dynamic_host


async def test_setup_refuses_a_dynamic_product_that_shares_its_address(hass: HomeAssistant, wednesday_morning, shared_host) -> None:
    result = await _location_step(hass)
    chosen = {CONF_MUNICIPALITY: "Musterwil", CONF_ENERGY_PRODUCT: "Basic Energie", CONF_GRID_PRODUCT: "Netz Gewerbe dynamisch", CONF_GRID_INCLUDES_LEVIES: True}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], chosen)
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "location"
    assert result["errors"] == {"base": "dynamic_prices_shared"}
    assert result["description_placeholders"] == {"operator": "Musterwerk AG", "levies": "3.03", "levies_hint": "", "product": "Netz Gewerbe dynamisch"}
    assert shared_host.calls == []  # the address is not even asked

    # a dynamic product with an address of its own goes through
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {**chosen, CONF_GRID_PRODUCT: "Netz dynamisch"})
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_the_configure_dialog_refuses_it_too(hass: HomeAssistant, wednesday_morning, shared_host) -> None:
    entry = await setup_entry(hass, automatic_entry())
    figures = {CONF_NATIONAL_LEVIES_RP: 1.5, CONF_VAT_PERCENT: 8.1, CONF_VAT_EXEMPT_LEVIES_RP: 0.0}
    selection = {CONF_MUNICIPALITY: "Musterwil", CONF_ENERGY_PRODUCT: "Basic Energie", CONF_GRID_PRODUCT: "Netz Haushalt dynamisch"}
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {**selection, **figures})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "dynamic_prices_shared"}
    assert result["description_placeholders"] == {"operator": "Musterwerk AG", "product": "Netz Haushalt dynamisch"}
    assert entry.data[CONF_GRID_PRODUCT] == "Doppel Netz"

    result = await hass.config_entries.options.async_configure(result["flow_id"], {**selection, **figures, CONF_GRID_PRODUCT: "Netz dynamisch"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.data[CONF_GRID_PRODUCT] == "Netz dynamisch"
    await hass.async_block_till_done()
    products = (await async_get_config_entry_diagnostics(hass, entry))["coordinator"]["grid_products"]
    assert products["Netz Gewerbe dynamisch"]["dynamic_shared"] is True
    assert products["Netz dynamisch"]["dynamic_shared"] is False
