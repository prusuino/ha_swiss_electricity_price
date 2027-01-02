"""Pure tariff logic: window normalisation, the rate that applies at a
moment, the next switch, the record parser and the validity selection."""
from __future__ import annotations

from datetime import date, datetime

import pytest

from custom_components.elcom_tariffs.coordinator import (
    ElcomTariffCoordinator,
    _parse_hhmm,
    _price_level,
    _time_in_window,
    current_rate,
    decode_tariff_file,
    level_rate,
    next_switch_time,
    normalize_months,
    normalize_weekdays,
    rates_in_month,
    weekday_language,
)
from custom_components.elcom_tariffs.tariff_period import (
    is_secondary_meter_fee,
    parse_iso_date,
    select_current_tariffs,
    select_upcoming_tariffs,
    tariff_validity_end,
)

ENERGY = {
    "tariffType": "electricity", "tariffName": "Basic Energie", "customerType": "H4", "startDate": "2026-01-01", "endDate": "2026-12-31",
    "prices": {
        "energy": [
            {"from": "06:00", "to": "22:00", "weekdays": ["Mo", "Di", "Mi", "Do", "Fr"], "price": 0.12},
            {"from": "22:00", "to": "06:00", "price": 0.09},
        ],
        "base": {"price": 5.0, "priceUnit": "CHF/M"},
    },
}
GRID = {**ENERGY, "tariffType": "grid", "tariffName": "Basic Netz",
        "prices": {"energy": [{"from": "00:00", "to": "00:00", "price": 0.08}], "base": {"price": 9.0, "priceUnit": "CHF/M"}}}
FEES = {
    "tariffType": "regional_fees", "tariffName": "Gemeindeabgaben", "startDate": "2026-01-01",
    "prices": {"municipalityTaxes": [
        {"municipalityName": "Musterwil", "municipalityEnergy": [{"price": 0.005}], "municipalityBase": {"price": 0}},
        {"municipalityName": "Beispielingen", "municipalityEnergy": [{"price": 0.01}], "municipalityBase": {"price": 2}},
    ]},
}
SECONDARY = {**FEES, "tariffName": "Konzessionsabgabe für Zweitzähler",
             "prices": {"municipalityTaxes": [{"municipalityName": "Musterwil", "municipalityEnergy": [{"price": 0.001}], "municipalityBase": {"price": 0}}]}}
DYNAMIC = {"tariffType": "electricity", "tariffName": "Dynamic", "prices": {"energy": [{"from": "00:00", "to": "00:00", "price": 0}]}}


def test_weekday_normalisation_in_the_file_language():
    windows = ENERGY["prices"]["energy"]
    assert weekday_language(windows) == "de"
    assert normalize_weekdays(["Mo", "Di", "Mi", "Do", "Fr"], "de") == ["Mo", "Tu", "We", "Th", "Fr"]
    assert normalize_weekdays(["Sa", "Su"], "en") == ["Sa", "Su"]
    assert normalize_weekdays(["all"]) is None
    assert normalize_weekdays([]) is None
    assert normalize_weekdays(["Blursday"]) is None  # unknown spelling: the window must not vanish


def test_month_normalisation():
    assert normalize_months(["Jan", "Feb", "März"]) == ["Jan", "Feb", "Mar"]
    assert normalize_months(["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]) is None
    assert normalize_months(None) is None


def test_time_window_math():
    assert _parse_hhmm("06:30") == 390
    assert _parse_hhmm("24:00") == 1440
    assert _time_in_window(600, 360, 1320) is True
    assert _time_in_window(1380, 1320, 360) is True  # 23:00 inside the night window
    assert _time_in_window(600, 1320, 360) is False
    assert _time_in_window(600, 0, 0) is True  # whole day


def test_price_level():
    assert _price_level([0.12, 0.09], 0.12) == "high"
    assert _price_level([0.12, 0.09], 0.09) == "low"
    assert _price_level([0.12, 0.10, 0.09], 0.10) == "medium"
    assert _price_level([0.08], 0.08) == "flat"


def test_parsed_product_and_current_rate():
    parsed = ElcomTariffCoordinator._parse_tariff_records([ENERGY, GRID, FEES, SECONDARY, DYNAMIC])
    assert set(parsed["energy"]) == {"Basic Energie"}  # the dynamic product without prices is left out
    energy = parsed["energy"]["Basic Energie"]
    assert energy["high_rp_kwh"] == 12.0 and energy["low_rp_kwh"] == 9.0
    assert energy["base_price_chf_month"] == 5.0
    assert energy["windows"][0]["weekdays"] == ["Mo", "Tu", "We", "Th", "Fr"]
    assert energy["windows"][1]["weekdays"] is None

    monday_morning = datetime(2026, 11, 9, 10, 0)
    assert current_rate(energy, monday_morning) == (12.0, "high")
    assert current_rate(energy, datetime(2026, 11, 9, 23, 0)) == (9.0, "low")
    # Sunday 10:00 is covered by no window: the lowest rate is the least wrong answer
    assert current_rate(energy, datetime(2026, 11, 8, 10, 0)) == (9.0, "low")
    grid = parsed["grid"]["Basic Netz"]
    assert current_rate(grid, monday_morning) == (8.0, "flat")
    assert grid["high_rp_kwh"] is None

    assert next_switch_time([energy, grid], monday_morning) == datetime(2026, 11, 9, 22, 0)
    assert next_switch_time([energy], datetime(2026, 11, 9, 23, 0)) == datetime(2026, 11, 10, 0, 0)

    assert parsed["municipalities"]["Musterwil"]["rp_kwh"] == 0.5  # the regular levy, not the secondary-meter one
    assert parsed["municipalities"]["Beispielingen"]["base_price_chf"] == 2


def test_prices_entered_in_rappen_are_read_as_such():
    record = {**ENERGY, "prices": {"energy": [{"from": "00:00", "to": "00:00", "price": 15.9}], "base": {}}}
    parsed = ElcomTariffCoordinator._parse_time_tariff(record)
    assert parsed["windows"][0]["rp_kwh"] == 15.9


def test_one_window_in_rappen_leaves_the_others_alone():
    """One window of a product entered in Rp, the rest in CHF."""
    week = ["Mo", "Tu", "We", "Th", "Fr"]
    windows = [
        {"weekdays": week, "from": "17:00", "to": "22:00", "price": 0.1644},
        {"weekdays": week, "from": "22:00", "to": "23:59", "price": 0.1062},
        {"weekdays": ["Sa", "Su"], "from": "00:00", "to": "23:59", "price": 0.1062},
        {"weekdays": week, "from": "00:00", "to": "17:00", "price": 10.62},
    ]
    parsed = ElcomTariffCoordinator._parse_time_tariff({**ENERGY, "prices": {"energy": windows, "base": {}}})
    assert [w["rp_kwh"] for w in parsed["windows"]] == [16.44, 10.62, 10.62, 10.62]
    assert [w["level"] for w in parsed["windows"]] == ["high", "low", "low", "low"]
    assert (parsed["high_rp_kwh"], parsed["low_rp_kwh"]) == (16.44, 10.62)


def test_decode_tariff_file():
    assert decode_tariff_file(b'\xef\xbb\xbf{"a": 1}') == {"a": 1}
    assert decode_tariff_file('{"name": "Zürich"}'.encode("cp1252")) == {"name": "Zürich"}


def test_decode_tariff_file_two_documents():
    """IWB writes next year's and this year's file one after the other."""
    body = (
        b'{"dsoName": "IWB", "tariffs": [{"tariffName": "A", "startDate": "2027-01-01"}]}\r\n'
        b'{"dsoName": "IWB", "tariffs": [{"tariffName": "A", "startDate": "2026-01-01"}]}\r\n'
    )
    data = decode_tariff_file(body)
    assert data["dsoName"] == "IWB"
    assert [t["startDate"] for t in data["tariffs"]] == ["2027-01-01", "2026-01-01"]
    with pytest.raises(ValueError):
        decode_tariff_file(b"  ")


def test_validity_selection():
    today = date(2026, 11, 9)
    this_year = {"tariffName": "A", "startDate": "2026-01-01", "endDate": "2026-12-31"}
    next_year = {"tariffName": "A", "startDate": "2027-01-01", "endDate": "2027-12-31"}
    last_year = {"tariffName": "A", "startDate": "2025-01-01", "endDate": "2025-12-31"}
    undated = {"tariffName": "B"}
    assert select_current_tariffs([this_year, next_year, undated], today) == ([this_year, undated], "current")
    assert select_current_tariffs([next_year], today) == ([next_year], "upcoming")
    assert select_current_tariffs([last_year], today) == ([last_year], "expired")
    assert select_current_tariffs([undated], today) == ([undated], "undated")
    assert select_upcoming_tariffs([this_year, next_year], today) == ([next_year], date(2027, 1, 1))
    assert select_upcoming_tariffs([this_year], today) == ([], None)
    assert tariff_validity_end([this_year, undated]) == date(2026, 12, 31)
    assert tariff_validity_end([undated]) is None
    assert parse_iso_date("2026-01-01T00:00:00") == date(2026, 1, 1)
    assert parse_iso_date("01.01.2026") is None


def test_secondary_meter_marker():
    assert is_secondary_meter_fee(SECONDARY) is True
    assert is_secondary_meter_fee(FEES) is False
    assert is_secondary_meter_fee({"tariffName": "Taxe", "comment": "compteur secondaire"}) is True


def test_weekdays_of_another_language_than_the_files_are_still_read():
    # "So" is no English abbreviation, but German for Sunday: taken rather than dropping the window
    assert normalize_weekdays(["Sa", "So"], "en") == ["Sa", "Su"]
    assert normalize_weekdays(["Lu", "Ma", "Me", "Je", "Ve"], "de") == ["Mo", "Tu", "We", "Th", "Fr"]
    assert normalize_weekdays(["Sa.", " di "], "fr") == ["Sa", "Su"]
    assert normalize_weekdays(["Sa", "Di"], "de") == ["Tu", "Sa"]
    assert weekday_language([{"weekdays": ["Lu", "Ma", "Me", "Je", "Ve"]}, {"weekdays": ["Sa", "Di"]}]) == "fr"


def test_an_unknown_month_makes_the_window_apply_all_year():
    assert normalize_months(["Jan", "Smarch"]) is None
    assert normalize_months(["janv.", "fév", "Dez"]) == ["Jan", "Feb", "Dec"]


def test_seasonal_windows_apply_in_their_months():
    winter = ["Okt", "Nov", "Dez", "Jan", "Feb", "Mär"]
    summer = ["Apr", "Mai", "Jun", "Jul", "Aug", "Sep"]
    record = {**ENERGY, "prices": {"energy": [
        {"from": "00:00", "to": "23:59", "months": winter, "price": 0.15},
        {"from": "00:00", "to": "23:59", "months": summer, "price": 0.10},
    ]}}
    product = ElcomTariffCoordinator._parse_time_tariff(record)
    assert product["windows"][0]["months"] == ["Jan", "Feb", "Mar", "Oct", "Nov", "Dec"]
    assert product["windows"][1]["to_min"] == 1440  # "23:59" closes the day
    # one rate all day in either season: winter is the high tariff, summer the low one
    assert product["seasonal"] is False
    assert current_rate(product, datetime(2026, 11, 9, 23, 59)) == (15.0, "high")
    assert current_rate(product, datetime(2026, 7, 9, 12, 0)) == (10.0, "low")
    assert level_rate(product, "low_rp_kwh", datetime(2026, 11, 9)) == 10.0
    # the season changes at midnight, without a from/to boundary of its own
    assert next_switch_time([product], datetime(2026, 3, 31, 12, 0)) == datetime(2026, 4, 1, 0, 0)


def test_high_and_low_are_those_of_the_season():
    """#15: high and low tariff in winter, one rate in summer."""
    winter = ["Jan", "Feb", "Mar", "Oct", "Nov", "Dec"]
    summer = ["Apr", "May", "Jun", "Jul", "Aug", "Sep"]
    record = {**ENERGY, "prices": {"energy": [
        {"from": "06:00", "to": "21:00", "months": winter, "price": 0.117},
        {"from": "21:00", "to": "23:59", "months": winter, "price": 0.109},
        {"from": "00:00", "to": "23:59", "months": summer, "price": 0.083},
        {"from": "00:00", "to": "06:00", "months": winter, "price": 0.109},
    ]}}
    product = ElcomTariffCoordinator._parse_time_tariff(record)
    assert product["seasonal"] is True
    assert [w["level"] for w in product["schedule"]] == ["high", "low", "flat", "low"]
    assert current_rate(product, datetime(2027, 1, 12, 10, 0)) == (11.7, "high")
    assert current_rate(product, datetime(2027, 1, 12, 23, 0)) == (10.9, "low")
    assert current_rate(product, datetime(2027, 1, 12, 3, 0)) == (10.9, "low")
    assert current_rate(product, datetime(2027, 7, 12, 10, 0)) == (8.3, "flat")
    assert rates_in_month(product, 1) == [10.9, 11.7]
    assert rates_in_month(product, 7) == [8.3]
    # the reference rates: those of the month, the one rate of a season at both levels
    assert level_rate(product, "high_rp_kwh", datetime(2027, 1, 12)) == 11.7
    assert level_rate(product, "low_rp_kwh", datetime(2027, 1, 12)) == 10.9
    assert level_rate(product, "high_rp_kwh", datetime(2027, 7, 12)) == level_rate(product, "low_rp_kwh", datetime(2027, 7, 12)) == 8.3


def test_one_window_for_all_year_takes_its_level_from_the_season():
    summer = ["Apr", "May", "Jun", "Jul", "Aug", "Sep"]
    winter = ["Jan", "Feb", "Mar", "Oct", "Nov", "Dec"]
    record = {**ENERGY, "prices": {"energy": [
        {"from": "22:00", "to": "06:00", "price": 0.10},
        {"from": "06:00", "to": "22:00", "months": winter, "price": 0.14},
        {"from": "06:00", "to": "22:00", "months": summer, "price": 0.08},
    ]}}
    product = ElcomTariffCoordinator._parse_time_tariff(record)
    assert current_rate(product, datetime(2027, 1, 12, 23, 0)) == (10.0, "low")
    assert current_rate(product, datetime(2027, 7, 12, 23, 0)) == (10.0, "high")
    assert current_rate(product, datetime(2027, 7, 12, 10, 0)) == (8.0, "low")


def test_rates_without_months_keep_their_levels():
    product = ElcomTariffCoordinator._parse_time_tariff(ENERGY)
    assert product["seasonal"] is False
    assert level_rate(product, "high_rp_kwh", datetime(2027, 7, 12)) == product["high_rp_kwh"]
    assert level_rate(ElcomTariffCoordinator._parse_time_tariff(GRID), "high_rp_kwh", datetime(2027, 7, 12)) is None


def test_a_product_without_windows_has_no_rate():
    assert current_rate({}, datetime(2026, 11, 9, 10, 0)) == (None, None)
    assert current_rate({"windows": []}, datetime(2026, 11, 9, 10, 0)) == (None, None)


def test_records_of_an_unknown_type_are_left_out():
    feed_in = {**ENERGY, "tariffType": "feed_in", "tariffName": "Rückliefertarif"}
    parsed = ElcomTariffCoordinator._parse_tariff_records([ENERGY, GRID, feed_in])
    assert set(parsed["energy"]) == {"Basic Energie"}
    assert set(parsed["grid"]) == {"Basic Netz"}
    assert parsed["metering"] == {} and parsed["municipalities"] == {} and parsed["cantonal"] == {}


def test_levies_entered_in_another_unit_are_read_as_rappen():
    def levy(price):
        fees = {**FEES, "prices": {"municipalityTaxes": [{"municipalityName": "Musterwil", "municipalityEnergy": [{"price": price}]}]}}
        return ElcomTariffCoordinator._parse_tariff_records([ENERGY, GRID, fees])["municipalities"]["Musterwil"]["rp_kwh"]

    assert levy(0.0085) == 0.85  # CHF/kWh, as the format wants it
    assert levy(0.85) == 0.85  # Rp/kWh
    assert levy(85) == 0.85  # hundredths of a Rappen
    assert levy(None) == 0.0


def test_power_price_of_a_grid_product():
    def product(power):
        return ElcomTariffCoordinator._parse_time_tariff({**GRID, "prices": {**GRID["prices"], "power": power}})

    one = product([{"from": "00:00", "to": "23:59", "price": 11, "priceUnit": "CHF/kW/M"}])
    assert (one["power_price_chf_kw"], one["power_price_unit"], one["power_schedule"]) == (11, "CHF/kW/M", [])
    # The price per kWh is not touched by a power price above 3.
    assert one["windows"] == ElcomTariffCoordinator._parse_time_tariff(GRID)["windows"]
    two = product(
        [
            {"months": ["Jan"], "from": "00:00", "to": "00:00", "price": 8.88, "priceUnit": "CHF/kW/M"},
            {"months": ["Jul"], "from": "00:00", "to": "00:00", "price": 6, "priceUnit": "CHF/kW/M"},
        ]
    )
    assert two["power_price_chf_kw"] == 8.88
    assert [(w["months"], w["chf_kw"]) for w in two["power_schedule"]] == [(["Jan"], 8.88), (["Jul"], 6)]
    for nothing in (None, [], [{"price": None}], {"price": 0, "priceUnit": "CHF/kW/M"}, "x"):
        assert product(nothing)["power_price_chf_kw"] == 0


def test_a_product_in_rappen_with_rates_on_both_sides_of_three():
    windows = [
        {"weekdays": ["Mo", "Tu", "We", "Th", "Fr"], "from": "07:00", "to": "20:00", "price": 3.15},
        {"from": "00:00", "to": "00:00", "price": 2.85},
    ]
    parsed = ElcomTariffCoordinator._parse_time_tariff({**ENERGY, "prices": {"energy": windows, "base": {}}})
    assert [w["rp_kwh"] for w in parsed["windows"]] == [3.15, 2.85]


def test_windows_that_never_apply_are_no_tariff_level():
    """The national levies listed as further windows of the whole day."""
    every_day = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]
    winter, summer = ["Jan", "Feb", "Mar", "Oct", "Nov", "Dec"], ["Apr", "May", "Jun", "Jul", "Aug", "Sep"]
    windows = [
        {"months": winter, "weekdays": every_day, "from": "00:00", "to": "23:59", "price": 0.0965},
        {"months": summer, "weekdays": every_day, "from": "00:00", "to": "23:59", "price": 0.0725},
        {"months": winter + summer, "weekdays": every_day, "from": "00:00", "to": "23:59", "price": 0.0019},
        {"months": winter + summer, "weekdays": every_day, "from": "00:00", "to": "23:59", "price": 0.0017},
    ]
    parsed = ElcomTariffCoordinator._parse_time_tariff({**GRID, "prices": {"energy": windows, "base": {}}})
    assert [w["rp_kwh"] for w in parsed["windows"]] == [9.65, 7.25]
    assert (parsed["high_rp_kwh"], parsed["low_rp_kwh"]) == (9.65, 7.25)
    assert len(parsed["schedule"]) == 2
    # A window that applies at some time stays, whatever its place.
    partly = [
        {"weekdays": ["Mo", "Tu", "We", "Th", "Fr"], "from": "07:00", "to": "20:00", "price": 0.14},
        {"from": "00:00", "to": "00:00", "price": 0.12},
        {"weekdays": ["Sa"], "from": "07:00", "to": "13:00", "price": 0.14},
    ]
    parsed = ElcomTariffCoordinator._parse_time_tariff({**ENERGY, "prices": {"energy": partly, "base": {}}})
    assert [w["rp_kwh"] for w in parsed["windows"]] == [14.0, 12.0]


def test_storage_refund_of_a_grid_product():
    def refund(raw):
        return ElcomTariffCoordinator._parse_time_tariff({**GRID, "prices": {**GRID["prices"], "refundStorage": raw}})["storage_refund_chf_kwh"]

    assert refund({"price": 0.062, "priceUnit": "CHF/kWh"}) == 0.062
    assert refund({"price": 6.2, "priceUnit": "CHF/kWh"}) == 0.062  # entered in Rp
    for nothing in (None, {"price": 0}, {"price": None}, {"price": -0.1}, [], 0.05):
        assert refund(nothing) == 0
