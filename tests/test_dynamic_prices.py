"""Dynamic tariffs, the pure part: recognising a dynamic product in the
tariff file, the period that is asked for, reading the operator's answer
and finding the price of a moment in it."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from aiohttp import ClientError

from custom_components.elcom_tariffs.coordinator import ElcomTariffCoordinator, current_rate, is_priced, next_switch_time
from custom_components.elcom_tariffs.dynamic_prices import (
    QUARTER,
    async_fetch_slots,
    covered_until,
    dynamic_url,
    is_dynamic,
    merge_slots,
    next_read_delay,
    parse_slots,
    request_url,
    request_window,
    shared_address,
    slot_at,
)

ZURICH = ZoneInfo("Europe/Zurich")
API = "https://example.invalid/api/v1/tariffs"

DYNAMIC_GRID = {
    "tariffType": "grid", "tariffName": "Netz dynamisch", "tariffForm": "dynamic", "customerType": "H4", "customerVoltageLevel": 7,
    "startDate": "2026-01-01", "endDate": "2026-12-31",
    "prices": {
        "base": {"price": 3.0, "priceUnit": "CHF/M"},
        "refundStorage": {"price": 0.04, "priceUnit": "CHF/kWh"},
        "dynamic": {"url": API + "?tariff_name=grid_dynamic"},
    },
}
DYNAMIC_ENERGY = {
    "tariffType": "electricity", "tariffName": "Energie dynamisch", "tariffForm": "Dynamic", "customerType": "H4",
    "startDate": "2026-01-01", "endDate": "2026-12-31",
    "prices": {"base": {"price": 0}, "dynamic": {"url": API + "?tariff_name=electricity_dynamic"}},
}


def at(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=ZURICH)


def published(day: str, quarters: int = 96, **components) -> dict:
    """An operator's answer for `day`: one period per quarter of an hour;
    each component is a function of the quarter's number giving CHF/kWh."""
    start = at(f"{day} 00:00:00")
    prices = []
    for index in range(quarters):
        begin, end = ((start.astimezone(timezone.utc) + QUARTER * i).astimezone(ZURICH) for i in (index, index + 1))
        item = {"start_timestamp": begin.isoformat(), "end_timestamp": end.isoformat()}
        for name, value in components.items():
            item[name] = [{"unit": "CHF_m", "value": 3.0}, {"unit": "CHF_kWh", "value": round(value(index), 6)}]
        prices.append(item)
    return {"publication_timestamp": f"{day}T00:00:00+01:00", "prices": prices}


def rising(index: int) -> float:
    """5.0 Rp in the first quarter of the day, 0.1 Rp more in each following one."""
    return 0.05 + 0.001 * index


def test_a_dynamic_product_is_recognised_by_its_form_and_its_address():
    assert is_dynamic(DYNAMIC_GRID) and is_dynamic(DYNAMIC_ENERGY)  # the spelling of the form does not matter
    assert not is_dynamic({"tariffForm": "multilevel"})
    assert not is_dynamic({})
    assert dynamic_url(DYNAMIC_GRID) == API + "?tariff_name=grid_dynamic"
    # an address without a scheme, as one operator publishes it
    assert dynamic_url({"prices": {"dynamic": {"url": " example.invalid/api/preise "}}}) == "https://example.invalid/api/preise"
    # the address next to the prices, where the dynamic part names none
    assert dynamic_url({"url": API, "prices": {"dynamic": {}}}) == API
    assert dynamic_url({"url": API, "prices": None}) == API
    for unusable in ({}, {"prices": {"dynamic": {"url": ""}}}, {"prices": {"dynamic": {"url": 5}}},
                     {"prices": {"dynamic": {"url": "ftp://example.invalid/x"}}}, {"prices": {"dynamic": {"url": "https://"}}}):
        assert dynamic_url(unusable) is None


def test_a_product_counts_as_priced_with_windows_or_with_an_address():
    assert is_priced({"prices": {"energy": [{"from": "00:00", "to": "00:00", "price": 0.1}]}})
    assert is_priced(DYNAMIC_GRID)
    assert not is_priced({"prices": {"energy": [{"from": "00:00", "to": "00:00", "price": 0}]}})
    assert not is_priced({"tariffForm": "dynamic", "prices": {}})  # dynamic, but nowhere to read the prices
    assert not is_priced({"tariffForm": "constant", "url": API, "prices": {}})  # an address alone makes no dynamic product
    assert not is_priced({})


def test_the_parser_keeps_a_dynamic_product_without_windows():
    parsed = ElcomTariffCoordinator._parse_tariff_records([DYNAMIC_GRID, DYNAMIC_ENERGY])
    grid = parsed["grid"]["Netz dynamisch"]
    assert grid["dynamic"] is True
    assert grid["dynamic_url"] == API + "?tariff_name=grid_dynamic"
    assert grid["dynamic_component"] == "grid"
    assert grid["windows"] == [] and grid["schedule"] == [] and grid["slots"] == []
    assert grid["high_rp_kwh"] is None and grid["low_rp_kwh"] is None
    assert grid["base_price_chf_month"] == 3.0 and grid["voltage_level"] == 7
    assert parsed["energy"]["Energie dynamisch"]["dynamic_component"] == "electricity"


def test_the_period_asked_for_never_reaches_further_than_operators_accept():
    # in the afternoon: today and all of tomorrow
    assert request_window(at("2026-12-02 14:20:00")) == (at("2026-12-02 00:00:00"), at("2026-12-04 00:00:00"))
    # shortly after midnight the end of tomorrow is more than 36 hours away
    assert request_window(at("2026-12-02 00:40:00")) == (at("2026-12-02 00:00:00"), at("2026-12-03 11:00:00"))
    assert request_window(at("2026-12-02 13:00:00")) == (at("2026-12-02 00:00:00"), at("2026-12-04 00:00:00"))


def test_the_period_is_added_to_the_address_and_the_operators_query_is_kept():
    url = request_url(API + "?tariff_name=grid_dynamic&start_timestamp=old", at("2026-12-02 14:20:00"))
    assert url == (
        API + "?tariff_name=grid_dynamic"
        "&start_timestamp=2026-12-02T00%3A00%3A00%2B01%3A00&end_timestamp=2026-12-04T00%3A00%3A00%2B01%3A00"
    )
    assert request_url(API, at("2026-12-02 14:20:00")).startswith(API + "?start_timestamp=2026-12-02T00")


def test_the_answer_is_read_by_component():
    payload = published("2026-12-02", grid=rising, electricity=lambda index: 0.12)
    grid = parse_slots(payload, "grid")
    assert len(grid) == 96
    assert grid[0] == {"start": at("2026-12-02 00:00:00"), "end": at("2026-12-02 00:15:00"), "rp_kwh": 5.0}
    assert grid[40]["rp_kwh"] == 9.0  # the per-month figure of the same component is not a price per kWh
    assert {slot["rp_kwh"] for slot in parse_slots(payload, "electricity")} == {12.0}
    assert parse_slots(payload, "feed_in") == []


def test_what_cannot_be_read_is_left_out_of_the_answer():
    good = {"start_timestamp": "2026-12-02T10:00:00Z", "end_timestamp": "2026-12-02T10:15:00Z", "grid": [{"unit": "CHF/kWh", "value": "-0.0242"}]}
    payload = {"prices": [
        "not a period",
        {"start_timestamp": "2026-12-02T09:00:00", "end_timestamp": "2026-12-02T09:15:00", "grid": [{"unit": "CHF_kWh", "value": 0.1}]},  # no time zone
        {"start_timestamp": "garbage", "end_timestamp": "2026-12-02T09:15:00+01:00", "grid": [{"unit": "CHF_kWh", "value": 0.1}]},
        {"start_timestamp": 5, "end_timestamp": "2026-12-02T09:15:00+01:00", "grid": [{"unit": "CHF_kWh", "value": 0.1}]},
        {"start_timestamp": "2026-12-02T09:15:00+01:00", "end_timestamp": "2026-12-02T09:00:00+01:00", "grid": [{"unit": "CHF_kWh", "value": 0.1}]},  # ends before it starts
        {"start_timestamp": "2026-12-02T09:30:00+01:00", "end_timestamp": "2026-12-02T09:45:00+01:00", "grid": [{"unit": "CHF_m", "value": 3}]},
        {"start_timestamp": "2026-12-02T09:45:00+01:00", "end_timestamp": "2026-12-02T10:00:00+01:00", "grid": [{"unit": "CHF_kWh", "value": "viel"}]},
        {"start_timestamp": "2026-12-02T10:30:00+01:00", "end_timestamp": "2026-12-02T10:45:00+01:00", "grid": [{"unit": "CHF_kWh"}]},
        {"start_timestamp": "2026-12-02T10:45:00+01:00", "end_timestamp": "2026-12-02T11:00:00+01:00", "grid": [{"unit": "CHF_kWh", "value": float("inf")}]},
        {"start_timestamp": "2026-12-02T11:00:00+01:00", "end_timestamp": "2026-12-02T11:15:00+01:00", "grid": ["x", {"unit": None, "value": 1}]},
        {"start_timestamp": "2026-12-02T11:15:00+01:00", "end_timestamp": "2026-12-02T11:30:00+01:00", "grid": "0.1"},
        good,
        {**good, "grid": [{"unit": "chf_kwh", "value": 0.03}]},  # the same period again: the later one counts
    ]}
    slots = parse_slots(payload, "grid")
    assert slots == [{"start": datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc), "end": datetime(2026, 12, 2, 10, 15, tzinfo=timezone.utc), "rp_kwh": 3.0}]
    # a negative price is a price
    assert parse_slots({"prices": [good]}, "grid")[0]["rp_kwh"] == -2.42
    for nothing in (None, [], {}, {"prices": "none"}):
        assert parse_slots(nothing, "grid") == []


def test_a_component_given_as_an_object_is_read_too():
    """Format 2.0.1 (Groupe E, API v3): the price per kWh sits under `energy`."""
    def period(start: str, end: str, **components: object) -> dict[str, object]:
        return {"start_timestamp": f"2027-01-01T{start}:00+01:00", "end_timestamp": f"2027-01-01T{end}:00+01:00", **components}

    payload = {"publication_timestamp": "2026-12-31T15:00:00+01:00", "prices": [
        period("00:00", "00:15", grid={"energy": {"unit": "CHF/kWh", "value": 0.0881}, "tariff_name": "vario_grid"},
               dso={"energy": {"unit": "CHF/kWh", "value": 0.1181}}, integrated={"energy": {"unit": "CHF/kWh", "value": 0.2381}}),
        period("00:15", "00:30", grid={"energy": [{"unit": "CHF_m", "value": 3}, {"unit": "CHF/kWh", "value": "-0.01"}]}),
        period("00:30", "00:45", grid={"unit": "CHF_kWh", "value": 0.07}),
        # nothing that is a price per kWh
        period("00:45", "01:00", grid={"tariff_name": "vario_grid"}),
        period("01:00", "01:15", grid={"energy": {"unit": "CHF/kW", "value": 4}}),
        period("01:15", "01:30", grid={"energy": {"unit": "CHF/kWh", "value": None}}),
        period("01:30", "01:45", grid={"energy": "0.1"}),
        # the old shape beside the new one
        period("01:45", "02:00", grid=[{"unit": "CHF_kWh", "value": 0.0708}]),
    ]}
    # the first period has `dso`, the grid price with the national levies: that is what `grid` was before
    assert [slot["rp_kwh"] for slot in parse_slots(payload, "grid")] == [11.81, -1.0, 7.0, 7.08]
    # only the product's own component is read, never the operator's sum with the energy
    assert parse_slots(payload, "electricity") == []


def test_the_grid_price_is_the_same_in_both_versions_of_the_format():
    """Groupe E's own example, one quarter of an hour in both answers."""
    when = {"start_timestamp": "2026-01-01T22:45:00+00:00", "end_timestamp": "2026-01-01T23:00:00+00:00"}
    old = {"prices": [{**when, "grid": [{"unit": "CHF_kWh", "value": 0.1157}], "integrated": [{"unit": "CHF_kWh", "value": 0.2352}]}]}
    new = {"prices": [{**when,
                       "grid": {"energy": {"unit": "CHF/kWh", "value": 0.0881}, "tariff_name": "vario"},
                       "dso": {"base": {"unit": "CHF/y", "value": 110.4}, "energy": {"unit": "CHF/kWh", "value": 0.1157}, "tariff_name": "vario"}}]}
    assert parse_slots(old, "grid") == parse_slots(new, "grid")
    assert parse_slots(new, "grid")[0]["rp_kwh"] == 11.57
    # a period whose `dso` cannot be read has no price: the lower `grid` figure is not taken in its place
    assert parse_slots({"prices": [{**when, "grid": new["prices"][0]["grid"], "dso": {"tariff_name": "vario"}}]}, "grid") == []


def test_the_price_of_a_moment():
    slots = parse_slots(published("2026-12-02", grid=rising), "grid")
    assert slot_at(slots, at("2026-12-02 10:07:00"))["rp_kwh"] == 9.0
    assert slot_at(slots, at("2026-12-02 10:15:00"))["rp_kwh"] == 9.1  # a period ends where the next begins
    assert slot_at(slots, at("2026-12-01 23:59:00")) is None
    assert slot_at(slots, at("2026-12-03 00:00:00")) is None
    assert slot_at([], at("2026-12-02 10:00:00")) is None
    # a gap in the answer is not bridged
    assert slot_at(slots[:40] + slots[44:], at("2026-12-02 10:20:00")) is None


def test_the_periods_of_today_stay_when_the_answer_no_longer_has_them():
    today = parse_slots(published("2026-12-02", grid=rising), "grid")
    tomorrow = parse_slots(published("2026-12-03", grid=lambda index: 0.2), "grid")
    now = at("2026-12-02 23:40:00")
    merged = merge_slots(today, tomorrow, now)
    # the operator's answer has switched to tomorrow: today's curve stays whole
    assert merged[0]["start"] == at("2026-12-02 00:00:00")
    assert len(merged) == 96 + 96
    assert slot_at(merged, now)["rp_kwh"] == 14.4
    # a newer price for the same period replaces the old one
    corrected = merge_slots(today, parse_slots(published("2026-12-02", grid=lambda index: 0.01), "grid"), now)
    assert slot_at(corrected, now)["rp_kwh"] == 1.0
    # a read that brought nothing changes nothing today, and tidies up the day after
    assert merge_slots(today, [], now) == today
    assert merge_slots(merged, [], at("2026-12-03 00:00:30")) == tomorrow


def test_the_next_read_depends_on_how_far_the_prices_reach():
    today = parse_slots(published("2026-12-02", grid=rising), "grid")
    tomorrow = parse_slots(published("2026-12-03", grid=rising), "grid")
    now = at("2026-12-02 15:05:00")
    assert covered_until(today, now) == at("2026-12-03 00:00:00")
    assert covered_until(today + tomorrow, now) == at("2026-12-04 00:00:00")
    assert covered_until(today[:64] + today[68:], now) == at("2026-12-02 16:00:00")  # up to the gap
    assert covered_until([], now) is None
    assert next_read_delay([], now) == timedelta(minutes=10)  # no price for now: soon again
    assert next_read_delay(tomorrow, now) == timedelta(minutes=10)
    assert next_read_delay(today, now) == timedelta(hours=1)  # tomorrow is not published yet
    assert next_read_delay(today + tomorrow, now) == timedelta(hours=6)


def test_a_dynamic_product_has_the_rate_of_the_quarter_and_none_without_prices():
    product = ElcomTariffCoordinator._parse_tariff_records([DYNAMIC_GRID])["grid"]["Netz dynamisch"]
    now = at("2026-12-02 10:07:00")
    assert current_rate(product, now) == (None, None)
    product["slots"] = parse_slots(published("2026-12-02", grid=rising), "grid")
    assert current_rate(product, now) == (9.0, "dynamic")
    assert current_rate(product, at("2026-12-03 10:07:00")) == (None, None)
    # only a product an entry is set to makes the clock tick by the quarter
    assert next_switch_time([product], now) == at("2026-12-03 00:00:00")
    product["dynamic_active"] = True
    assert next_switch_time([product], now) == at("2026-12-02 10:15:00")
    assert next_switch_time([product], at("2026-12-02 23:50:00")) == at("2026-12-03 00:00:00")


class _Response:
    def __init__(self, payload, status: int = 200) -> None:
        self._payload, self.status = payload, status

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False

    def raise_for_status(self) -> None:
        if self.status >= 400:
            raise RuntimeError(f"HTTP {self.status}")

    async def json(self, content_type=None):
        return self._payload


class _Session:
    def __init__(self, response: _Response) -> None:
        self.response, self.requests = response, []

    def get(self, url, **kwargs):
        self.requests.append((url, kwargs))
        return self.response


async def test_the_prices_are_fetched_with_the_period_and_the_given_headers():
    session = _Session(_Response(published("2026-12-02", grid=rising)))
    slots = await async_fetch_slots(session, API + "?tariff_name=grid_dynamic", "grid", at("2026-12-02 14:20:00"), {"User-Agent": "x"})
    assert len(slots) == 96
    url, kwargs = session.requests[0]
    assert url.startswith(API + "?tariff_name=grid_dynamic&start_timestamp=2026-12-02T00")
    assert kwargs["headers"] == {"User-Agent": "x"}


async def test_a_refused_request_raises():
    with pytest.raises(RuntimeError, match="HTTP 400"):
        await async_fetch_slots(_Session(_Response({"detail": "too far ahead"}, 400)), API, "grid", at("2026-12-02 00:40:00"))


GROUPE_E = "https://api.tariffs.groupe-e.ch/v2/tariffs/"


def _version_3(day: str, dso: float) -> dict:
    answer = published(day)
    for item in answer["prices"]:
        item["grid"] = {"energy": {"unit": "CHF/kWh", "value": round(dso - 0.0266, 4)}}
        item["dso"] = {"base": {"unit": "CHF/y", "value": 36}, "energy": {"unit": "CHF/kWh", "value": dso}}
    return answer


class _Versions:
    """Both versions of Groupe E's interface, each with its own answer."""

    def __init__(self, **answers) -> None:
        self.answers, self.asked = answers, []

    def get(self, url, **_kwargs):
        version = url.split("/")[3]
        self.asked.append(version)
        answer = self.answers[version]
        if isinstance(answer, Exception):
            raise answer
        return _Response(answer)


async def test_groupe_e_is_read_from_the_new_address_for_days_from_2027_on():
    """Version 2 leaves the national levies out of `grid` from 2027 on."""
    old = {"prices": published("2026-12-31", grid=lambda _: 0.10)["prices"] + published("2027-01-01", grid=lambda _: 0.0259)["prices"]}
    session = _Versions(v2=old, v3=_version_3("2027-01-01", 0.0525))
    slots = await async_fetch_slots(session, GROUPE_E, "grid", at("2026-12-31 16:00:00"))
    assert len(slots) == 192
    assert {slot["rp_kwh"] for slot in slots[:96]} == {10.0}
    assert {slot["rp_kwh"] for slot in slots[96:]} == {5.25}
    # from New Year on the old address is not asked any more
    session = _Versions(v3=_version_3("2027-01-01", 0.0525))
    slots = await async_fetch_slots(session, GROUPE_E, "grid", at("2027-01-01 00:00:00"))
    assert {slot["rp_kwh"] for slot in slots} == {5.25}
    assert session.asked == ["v3"]
    # and long before it only the old one
    session = _Versions(v2=published("2026-12-02", grid=rising))
    assert len(await async_fetch_slots(session, GROUPE_E.rstrip("/"), "grid", at("2026-12-02 16:00:00"))) == 96


@pytest.mark.parametrize("answer", [ClientError("down"), TimeoutError(), {"prices": []}])
async def test_tomorrow_stays_open_while_the_new_address_has_no_prices(answer):
    old = {"prices": published("2026-12-31", grid=lambda _: 0.10)["prices"] + published("2027-01-01", grid=lambda _: 0.0259)["prices"]}
    slots = await async_fetch_slots(_Versions(v2=old, v3=answer), GROUPE_E, "grid", at("2026-12-31 16:00:00"))
    assert len(slots) == 96
    assert next_read_delay(slots, at("2026-12-31 16:00:00")) == timedelta(hours=1)


async def test_the_grid_price_of_primeo_has_the_levies_of_the_sum():
    primeo = "https://tarife.primeo-energie.ch/api/v1/tariffs"
    answer = published("2027-01-01", grid=lambda _: 0.1119, grid_usage=lambda _: 0.11, electricity=lambda _: 0.144, integrated=lambda _: 0.2825)
    now = at("2027-01-01 10:00:00")
    assert {s["rp_kwh"] for s in await async_fetch_slots(_Session(_Response(answer)), primeo, "grid", now)} == {13.85}
    assert {s["rp_kwh"] for s in await async_fetch_slots(_Session(_Response(answer)), primeo, "electricity", now)} == {14.4}
    # elsewhere the operator's `grid` counts as it is
    assert {s["rp_kwh"] for s in await async_fetch_slots(_Session(_Response(answer)), API, "grid", now)} == {11.19}
    # without the sum there is no price rather than one without the levies
    del answer["prices"][0]["integrated"], answer["prices"][1]["electricity"]
    assert len(await async_fetch_slots(_Session(_Response(answer)), primeo, "grid", now)) == 94
    # a `dso` given later on is taken as it is
    answer["prices"][0]["dso"] = [{"unit": "CHF_kWh", "value": 0.1}]
    assert (await async_fetch_slots(_Session(_Response(answer)), primeo, "grid", now))[0]["rp_kwh"] == 10.0


def _at_address(name: str, url: str, tariff_type: str = "grid") -> dict:
    return {**DYNAMIC_GRID, "tariffType": tariff_type, "tariffName": name, "prices": {"dynamic": {"url": url}}}


def test_products_that_share_an_address_cannot_be_told_apart() -> None:
    shared = API + "/shared"
    records = [
        DYNAMIC_GRID,
        DYNAMIC_ENERGY,
        _at_address("Netz Haushalt dynamisch", "example.invalid/api/v1/tariffs/shared"),  # no scheme
        _at_address("Netz Gewerbe dynamisch", shared + "/"),
        _at_address("Netz Haushalt dynamisch", shared),  # next year's record of the same product
        _at_address("Energie am selben Ort", shared, "electricity"),  # another type reads another component
    ]
    assert shared_address(records) == {("grid", "Netz Haushalt dynamisch"), ("grid", "Netz Gewerbe dynamisch")}
    parsed = ElcomTariffCoordinator._parse_tariff_records(records)
    assert parsed["grid"]["Netz Gewerbe dynamisch"]["dynamic_shared"] is True
    assert parsed["grid"]["Netz dynamisch"]["dynamic_shared"] is False
    assert parsed["energy"]["Energie am selben Ort"]["dynamic_shared"] is False


def test_a_query_tells_products_at_one_address_apart() -> None:
    records = [_at_address("A", API + "?tariff_name=a"), _at_address("B", API + "?tariff_name=b")]
    assert shared_address(records) == set()


CKW = "e-ckw-public-data.de-c1.eu1.cloudhub.io/api/v1/netzinformationen/energie/dynamische-preise"


def test_ckw_is_asked_for_each_of_its_two_tariffs_by_name() -> None:
    home, business = _at_address("CKW Netz Home dynamic", CKW), _at_address("CKW Netz Business dynamic", CKW)
    assert shared_address([home, business]) == set()
    assert dynamic_url(home) == f"https://{CKW}?tariff_name=home_dynamic"
    assert dynamic_url(business) == f"https://{CKW}?tariff_name=business_dynamic"
    asked = request_url(dynamic_url(business), at("2026-12-02 14:20:00"))
    assert "tariff_name=business_dynamic&start_timestamp=" in asked
    # a name the operator gives itself one day is kept
    named = _at_address("CKW Netz Business dynamic", f"https://{CKW}?tariff_name=other")
    assert dynamic_url(named) == f"https://{CKW}?tariff_name=other"


def test_an_unknown_ckw_product_is_refused_rather_than_given_the_household_price() -> None:
    records = [_at_address("CKW Netz Home dynamic", CKW), _at_address("CKW Netz Farm dynamic", CKW)]
    assert shared_address(records) == {("grid", "CKW Netz Farm dynamic")}


EKZ_GRID = "https://api.tariffs.ekz.ch/v1/tariffs?tariff_name=grid_400D2_inclFees"
EKZ_PARTS = " + SDL, Stromreserve, Solidarisierte Kosten, Bundesabgaben"


def test_the_standard_tariff_rule_is_found_by_the_address() -> None:
    from custom_components.elcom_tariffs.dynamic_prices import standard_rule

    assert standard_rule(EKZ_GRID)["hour"] == 20
    assert standard_rule("https://api.tariffs.ekz.ch/v1/tariffs/?tariff_name=electricity_dynamic")["electricity"] == "EKZ Energie Erneuerbar"
    assert standard_rule(API + "?tariff_name=grid_dynamic") is None
    assert standard_rule(None) is None


def test_the_standard_product_is_the_one_with_the_same_parts() -> None:
    from custom_components.elcom_tariffs.dynamic_prices import standard_product_name, standard_rule

    rule = standard_rule(EKZ_GRID)
    fixed = ["EKZ Netz 400ST" + EKZ_PARTS, "EKZ Netz 400F" + EKZ_PARTS, "EKZ Netz 400WP" + EKZ_PARTS]
    assert standard_product_name(rule, "grid", "EKZ Netz 400D Cluster 2" + EKZ_PARTS, fixed) == "EKZ Netz 400ST" + EKZ_PARTS
    assert standard_product_name(rule, "electricity", "EKZ Energie Dynamisch", ["EKZ Energie Erneuerbar", "EKZ Energie Beleuchtung"]) == "EKZ Energie Erneuerbar"
    # listed once with and once without the national levies: the one that matches the dynamic product
    both = ["EKZ Netz 400ST + SDL", "EKZ Netz 400ST" + EKZ_PARTS]
    assert standard_product_name(rule, "grid", "EKZ Netz 400D Cluster 2 + SDL", both) == "EKZ Netz 400ST + SDL"
    # nothing to tell them apart by, or not in the file at all: no guess
    assert standard_product_name(rule, "grid", "EKZ Netz 400D Cluster 2", both) is None
    assert standard_product_name(rule, "grid", "EKZ Netz 400D Cluster 2" + EKZ_PARTS, ["EKZ Netz 400STX" + EKZ_PARTS]) is None


def test_a_missing_price_falls_under_the_standard_tariff_from_the_hour_of_the_day_before() -> None:
    from custom_components.elcom_tariffs.dynamic_prices import standard_applies

    noon_tomorrow = at("2026-11-19 12:00")
    assert not standard_applies(noon_tomorrow, None, 20)  # the operator has not been asked yet
    assert not standard_applies(noon_tomorrow, at("2026-11-18 19:59"), 20)
    assert standard_applies(noon_tomorrow, at("2026-11-18 20:00"), 20)
    assert standard_applies(at("2026-11-18 10:00"), at("2026-11-18 10:00"), 20)  # today: the hour passed yesterday
