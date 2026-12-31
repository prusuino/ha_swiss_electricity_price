"""Next year's tariffs in a file of their own: registered for next year
while this year's registration stays as it is, on a page that links one
file per year, and with the year in the names of the products."""
from __future__ import annotations

from datetime import date
from unittest.mock import patch

import pytest
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from custom_components.elcom_tariffs.const import CONF_CANTONAL_LEVIES, CONF_URL_IS_MANUAL, DOMAIN
from custom_components.elcom_tariffs.coordinator import selection_issue_id
from custom_components.elcom_tariffs.directory import async_other_tariff_urls
from custom_components.elcom_tariffs.tariff_period import name_in_set, records_ahead, with_records_ahead

from .common import (
    CANTONAL,
    COORDINATOR,
    EMOLUMENT,
    ENERGY_2027,
    FEES_2027,
    GRID_TWO_RATES_2027,
    NEXT_YEAR_URL,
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
    travel,
    value_of,
)
from .test_new_year import DAY_2027, NIGHT_2026, NIGHT_2027, PREVIEW, PRICE

RENAMED_2027 = [
    {**ENERGY_2027, "tariffName": "Basic Energie 2027"},
    {**GRID_TWO_RATES_2027, "tariffName": "Doppel Netz 2027"},
    {**FEES_2027, "tariffName": "Gemeindeabgabe 2027"},
]
PAGE = "https://example.invalid/strompreise"
OTHER = "async_other_tariff_urls"


@pytest.fixture
async def new_years_eve(hass, freezer):
    await hass.config.async_set_time_zone("Europe/Zurich")
    freezer.move_to("2026-12-31 22:30:00+01:00")
    return freezer


@pytest.fixture
def two_files(operator_host):
    """This year's file and registration, and another pair for next year."""
    operator_host.files = {TARIFF_URL: sample_file(*TARIFFS_2026), NEXT_YEAR_URL: sample_file(*RENAMED_2027)}
    operator_host.registered = {None: TARIFF_URL, 2027: NEXT_YEAR_URL}
    return operator_host


def test_the_same_product_with_another_year() -> None:
    names = ["Basis Netz 2027", "Basis flex Netz 2027", "Profil Netz 2027"]
    assert name_in_set("Basis Netz", names) == "Basis Netz 2027"
    assert name_in_set("Basis Netz 2026", names) == "Basis Netz 2027"
    assert name_in_set("Basis Netz (2026)", ["2027 Basis  Netz"]) == "2027 Basis  Netz"
    assert name_in_set("Basis Netz 2027", names) == "Basis Netz 2027"
    # no such product, or no telling which
    assert name_in_set("Basis", names) is None
    assert name_in_set("Basis Netz", ["Basis Netz 2027", "Basis Netz 2028"]) is None
    assert name_in_set("2026", ["2027"]) is None
    assert name_in_set("Lastgang 120260", ["Lastgang 120270"]) is None
    assert name_in_set("", names) is None and name_in_set(None, names) is None


def test_records_ahead_need_a_price_and_give_way_to_the_file_itself() -> None:
    today = date(2026, 12, 1)
    assert records_ahead(TARIFFS_2026 + TARIFFS_2027, today) == TARIFFS_2027
    assert records_ahead([FEES_2027], today) == []
    both = TARIFFS_2026 + TARIFFS_2027
    assert with_records_ahead(both, RENAMED_2027) is both
    assert with_records_ahead(both, []) is both
    # levies published without prices are not counted twice
    assert with_records_ahead([*TARIFFS_2026, FEES_2027], RENAMED_2027) == TARIFFS_2026 + RENAMED_2027


async def test_next_years_file_is_read_on_new_years_eve(hass: HomeAssistant, new_years_eve, two_files) -> None:
    entry = await setup_entry(hass, automatic_entry())
    assert two_files.fetched == [TARIFF_URL, NEXT_YEAR_URL]
    assert value_of(hass, PRICE) == NIGHT_2026
    assert value_of(hass, PREVIEW) == NIGHT_2027
    tomorrow = [slot["value"] for slot in state_of(hass, PRICE).attributes["raw_tomorrow"]]
    assert tomorrow[0] == NIGHT_2027 and tomorrow[10] == DAY_2027

    # midnight, without a request
    two_files.fetched.clear()
    await travel(hass, new_years_eve, "2027-01-01 00:00:05+01:00")
    assert value_of(hass, PRICE) == NIGHT_2027
    assert two_files.fetched == []
    assert ir.async_get(hass).async_get_issue(DOMAIN, selection_issue_id(entry)) is None

    # the registration of the new year takes over, in January nothing is looked up for 2028
    two_files.registered = {None: NEXT_YEAR_URL}
    two_files.lookups.clear()
    await refresh(hass, entry)
    assert value_of(hass, PRICE) == NIGHT_2027
    assert two_files.lookups == [None]


async def test_an_entry_set_up_before_the_names_changed_goes_on(hass: HomeAssistant, new_years_eve, two_files) -> None:
    """Started in the new year, with the names of last year and only the new file."""
    new_years_eve.move_to("2027-01-04 10:00:00+01:00")
    two_files.files = {NEXT_YEAR_URL: sample_file(*RENAMED_2027, {**next_year(CANTONAL), "tariffName": "Abgaben 2027"})}
    two_files.registered = {None: NEXT_YEAR_URL}
    entry = await setup_entry(hass, automatic_entry({CONF_CANTONAL_LEVIES: [EMOLUMENT]}))
    assert value_of(hass, PRICE) == pytest.approx(DAY_2027 + 0.002 * 1.081, abs=1e-5)
    assert ir.async_get(hass).async_get_issue(DOMAIN, selection_issue_id(entry)) is None
    assert state_of(hass, f"binary_sensor.{PREFIX}_high_tariff").state == "on"


async def test_a_failing_next_year_costs_nothing(hass: HomeAssistant, new_years_eve, two_files) -> None:
    two_files.files[NEXT_YEAR_URL] = RuntimeError("503")
    entry = await setup_entry(hass, automatic_entry())
    assert value_of(hass, PRICE) == NIGHT_2026
    assert state_of(hass, PREVIEW).state == STATE_UNAVAILABLE

    two_files.files[NEXT_YEAR_URL] = {"tariffs": ["not a record"]}
    await refresh(hass, entry)
    assert value_of(hass, PRICE) == NIGHT_2026

    # once read, it is kept while the page does not answer
    two_files.files[NEXT_YEAR_URL] = sample_file(*RENAMED_2027)
    await refresh(hass, entry)
    two_files.files[NEXT_YEAR_URL] = RuntimeError("503")
    await refresh(hass, entry)
    assert value_of(hass, PREVIEW) == NIGHT_2027


@pytest.mark.parametrize(
    ("when", "data", "registered"),
    [
        ("2026-07-31 10:00:00+02:00", {}, NEXT_YEAR_URL),  # not published before the summer
        ("2026-12-31 22:30:00+01:00", {CONF_URL_IS_MANUAL: True}, NEXT_YEAR_URL),  # a link of one's own
        ("2026-12-31 22:30:00+01:00", {}, TARIFF_URL),  # the same link again
        ("2026-12-31 22:30:00+01:00", {}, None),
    ],
)
async def test_when_no_second_file_is_read(hass: HomeAssistant, new_years_eve, two_files, when, data, registered) -> None:
    new_years_eve.move_to(when)
    two_files.registered[2027] = registered
    await setup_entry(hass, automatic_entry(data))
    assert two_files.fetched == [TARIFF_URL]


async def test_a_page_with_one_file_per_year(hass: HomeAssistant, new_years_eve, two_files) -> None:
    """Both registrations lead to a page; its first link is next year's file for one, this year's for the other."""
    broken = "https://example.invalid/files/broken.json"
    two_files.files[PAGE] = sample_file(*RENAMED_2027)
    two_files.files[PAGE + "?2027"] = sample_file(*TARIFFS_2026)
    two_files.files[broken] = RuntimeError("404")
    two_files.registered = {None: PAGE, 2027: PAGE + "?2027"}

    async def others(_hass, registered, _known):
        return [broken, TARIFF_URL] if registered == PAGE else [broken, NEXT_YEAR_URL]

    with patch(COORDINATOR + OTHER, others):
        entry = await setup_entry(hass, automatic_entry({"tariff_url": PAGE}))
    assert value_of(hass, PRICE) == NIGHT_2026
    assert value_of(hass, PREVIEW) == NIGHT_2027
    assert entry.runtime_data.data["tariff_url"] == TARIFF_URL

    # nothing better on the page: the first file is used as before
    two_files.files[TARIFF_URL] = two_files.files[NEXT_YEAR_URL] = RuntimeError("404")
    with patch(COORDINATOR + OTHER, others):
        await refresh(hass, entry)
    assert entry.runtime_data.data["tariff_selection"] == "upcoming"
    with patch(COORDINATOR + OTHER, side_effect=RuntimeError("503")):
        await refresh(hass, entry)
    assert entry.runtime_data.data["tariff_selection"] == "upcoming"


async def test_the_other_files_of_a_page(hass: HomeAssistant, aioclient_mock) -> None:
    html = """<a href="/menu-animation.json"></a><a href="/m/1/tariffs-1.json">2027</a>
    <a href="https://example.invalid/m/2/tariffs_final.json">2026</a><a href="alt/tarife_2025.json">2025</a><a href="/site.webmanifest.json"></a>"""
    aioclient_mock.get(PAGE, text=html)
    assert await async_other_tariff_urls(hass, PAGE, "https://example.invalid/m/1/tariffs-1.json") == [
        "https://example.invalid/m/2/tariffs_final.json",
        "https://example.invalid/alt/tarife_2025.json",
        "https://example.invalid/menu-animation.json",
    ]
    aioclient_mock.get("https://example.invalid/kurz", text='{"tariffs": []}')
    assert await async_other_tariff_urls(hass, "https://example.invalid/kurz", "x") == []
    assert await async_other_tariff_urls(hass, TARIFF_URL, TARIFF_URL) == []
