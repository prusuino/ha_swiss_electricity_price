"""Dynamic prices the operator hands out per metering point: AEW, EW Höfe
and Energie Thun publish them on the Innostrom platform, which wants the
customer's own key. The platform's answers follow its public description
(portal.dynamische-stromtarife.ch/docs/apiv2); no request leaves the test."""
from __future__ import annotations

import json
from unittest.mock import patch

import pytest
from aiohttp import ClientConnectionError
from homeassistant import config_entries
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.elcom_tariffs.const import (
    CONF_ACCESS_KEY,
    CONF_ENERGY_PRODUCT,
    CONF_GRID_INCLUDES_LEVIES,
    CONF_GRID_PRODUCT,
    CONF_METERING_CODE,
    CONF_MUNICIPALITY,
    CONF_NATIONAL_LEVIES_RP,
    CONF_OPERATOR_ID,
    CONF_VAT_EXEMPT_LEVIES_RP,
    CONF_VAT_PERCENT,
    DOMAIN,
)
from custom_components.elcom_tariffs.coordinator import decode_tariff_file
from custom_components.elcom_tariffs.diagnostics import async_get_config_entry_diagnostics
from custom_components.elcom_tariffs.dynamic_prices import (
    AccessDenied,
    PricesUnreadable,
    async_fetch_meter_slots,
    async_fetch_slots,
    clean_access_key,
    clean_metering_code,
    needs_access,
    parse_slots,
    request_url,
    shared_address,
)

from .common import COORDINATOR, FLOW, OPERATOR_ID, PREFIX, TARIFF_URL, TARIFFS_2026, TARIFFS_2027, automatic_entry, sample_file, setup_entry, state_of, value_of
from .test_dynamic_entry import travel
from .test_dynamic_prices import DYNAMIC_ENERGY, DYNAMIC_GRID, at, published, rising

PORTAL = "https://portal.dynamische-stromtarife.ch/api/v2/"
CODE = "CH" + "0123456789" * 3 + "1"
KEY = "secret-key"
VARIO = {**DYNAMIC_GRID, "tariffName": "Netz Vario", "prices": {"dynamic": {"url": PORTAL}}}
VARIO_ENERGY = {**DYNAMIC_ENERGY, "tariffName": "Energie Vario", "prices": {"dynamic": {"url": "www.aew.ch/dynamic"}}}
TODAY = "2026-11-18"
PRICE = f"sensor.{PREFIX}_price_current"


# --------------------------------------------------------------- the pure part


def test_which_addresses_need_the_customers_key() -> None:
    for url in (PORTAL, "https://portal.dynamische-stromtarife.ch/docs/apiv2", "https://www.aew.ch/dynamic", "https://aew.ch/dynamic/"):
        assert needs_access(url), url
    for url in (None, "", "https://www.aew.ch/pv", "https://api.tariffs.ekz.ch/v1/tariffs", "https://example.invalid/portal.dynamische-stromtarife.ch"):
        assert not needs_access(url), url


def test_a_metering_point_number_is_taken_as_it_is_printed() -> None:
    assert clean_metering_code(CODE) == CODE
    assert clean_metering_code(" ch 01234.56789-0123456789 0123456789 1 ") == CODE
    for wrong in ("", CODE[:-1], CODE + "1", "DE" + CODE[2:], CODE[:-1] + "ä"):
        assert clean_metering_code(wrong) is None
    assert clean_access_key("  Bearer abc\n") == clean_access_key("a b c") == "abc"


def test_products_read_per_metering_point_may_share_an_address() -> None:
    assert shared_address([VARIO, {**VARIO, "tariffName": "Netz Vario Gewerbe"}]) == set()


def test_a_grid_tariff_filed_as_energy_is_put_right() -> None:
    """Energie Thun, file 2027."""
    thun = {**VARIO_ENERGY, "tariffName": "Netznutzung Haushalt dynamisch"}
    fixed = {**thun, "tariffForm": "constant"}
    file = decode_tariff_file(json.dumps({"tariffs": [thun, VARIO_ENERGY, fixed, "x"]}).encode())
    assert [t["tariffType"] for t in file["tariffs"][:3]] == ["grid", "electricity", "electricity"]
    assert decode_tariff_file(b'{"tariffs": null}') == {"tariffs": None}


class _Answer:
    def __init__(self, payload: object = None, status: int = 200, error: Exception | None = None) -> None:
        self.payload, self.status, self.error = payload, status, error

    async def __aenter__(self) -> "_Answer":
        if self.error:
            raise self.error
        return self

    async def __aexit__(self, *_exc) -> None:
        return None

    def raise_for_status(self) -> None:
        return None

    async def json(self, content_type=None) -> object:
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


class _Session:
    def __init__(self, answer: _Answer) -> None:
        self.answer = answer
        self.requests: list[tuple[str, dict]] = []

    def get(self, url: str, **kwargs) -> _Answer:
        self.requests.append((url, kwargs))
        return self.answer


async def _read(answer: _Answer, component: str = "grid") -> tuple[list[dict], _Session]:
    session = _Session(answer)
    return await async_fetch_meter_slots(session, component, at("2026-11-18 10:00:00"), KEY, CODE, {"User-Agent": "x"}), session


async def test_the_platform_is_asked_with_key_and_metering_point() -> None:
    payload = published(TODAY, dso=rising, grid=lambda _i: 0.01)
    for price in payload["prices"]:
        price["dso"].append({"unit": "CHF_kW_m", "value": 4.0, "component": "power"})
    slots, session = await _read(_Answer(payload))
    assert len(slots) == 96 and slots[40]["rp_kwh"] == 9.0  # `dso`, with the national levies
    url, kwargs = session.requests[0]
    assert url == PORTAL + "metering_code"
    assert kwargs["headers"] == {"User-Agent": "x", "Authorization": f"Bearer {KEY}"}
    assert kwargs["allow_redirects"] is False
    assert kwargs["params"] == {
        "tariff_type": "dso", "metering_code": CODE,
        "start_timestamp": "2026-11-18T00:00:00+01:00", "end_timestamp": "2026-11-19T21:00:00+01:00",
    }

    slots, session = await _read(_Answer(published(TODAY, electricity=rising)), "electricity")
    assert len(slots) == 96 and session.requests[0][1]["params"]["tariff_type"] == "electricity"


async def test_the_grid_price_without_the_levies_is_not_taken_for_the_whole() -> None:
    assert (await _read(_Answer(published(TODAY, grid=rising))))[0] == []


@pytest.mark.parametrize(
    ("answer", "raised"),
    [
        (_Answer({"status": "error"}, 401), AccessDenied),
        (_Answer({"status": "error"}, 403), AccessDenied),
        (_Answer({"status": "error"}, 500), PricesUnreadable),
        (_Answer(None, 302), PricesUnreadable),
        (_Answer(ValueError(f"no JSON {CODE}")), PricesUnreadable),
        (_Answer(error=ClientConnectionError(f"Connection timeout to host {PORTAL}?metering_code={CODE}")), PricesUnreadable),
        (_Answer(error=TimeoutError()), PricesUnreadable),
    ],
)
async def test_a_failure_names_neither_the_key_nor_the_metering_point(answer: _Answer, raised: type[Exception]) -> None:
    with pytest.raises(raised) as failure:
        await _read(answer)
    assert CODE not in str(failure.value) and KEY not in str(failure.value)


BKW = "https://api.bkw.ch/api/dyntariffs/v1/tariffs"


def test_bkw_is_asked_for_the_grid_price() -> None:
    now = at("2026-11-18 10:00:00")
    assert request_url(BKW, now).startswith(BKW + "?tariff_type=grid&start_timestamp=")
    assert request_url(BKW + "?tariff_type=feed_in", now).count("tariff_type") == 1
    assert "tariff_type" not in request_url("https://example.invalid/tariffs", now)


async def test_different_prices_for_one_quarter_are_no_price_at_bkw() -> None:
    """Five regions with a discount of their own: rather no price than another region's."""
    now = at("2026-11-18 10:00:00")
    two = published(TODAY, quarters=4, grid=rising)
    two["prices"] += published(TODAY, quarters=2, grid=lambda i: rising(i) * 0.6)["prices"]
    assert [s["rp_kwh"] for s in await async_fetch_slots(_Session(_Answer(two)), BKW, "grid", now)] == [5.2, 5.3]
    listed = published(TODAY, quarters=2, grid=rising)
    listed["prices"][0]["grid"].append({"unit": "CHF_kWh", "value": 0.03})
    assert [s["rp_kwh"] for s in await async_fetch_slots(_Session(_Answer(listed)), BKW, "grid", now)] == [5.1]
    # the same price twice is one price
    same = published(TODAY, quarters=2, grid=rising)
    assert len(await async_fetch_slots(_Session(_Answer({"prices": same["prices"] * 2})), BKW, "grid", now)) == 2


# ----------------------------------------------------------------- an entry


class Platform:
    """The Innostrom platform: one key for one metering point."""

    def __init__(self) -> None:
        self.key = KEY
        self.error: Exception | None = None
        self.answers = {"grid": published(TODAY, dso=rising), "electricity": published(TODAY, electricity=lambda _i: 0.10)}
        self.calls: list[str] = []

    async def _fetch(self, session, component, now, access_key, metering_code, headers=None) -> list[dict]:
        self.calls.append(component)
        if self.error:
            raise self.error
        if access_key != self.key or metering_code != CODE:
            raise AccessDenied("portal.dynamische-stromtarife.ch refused the key (HTTP 403)")
        return parse_slots(self.answers[component], component)


@pytest.fixture
def platform(operator_host):
    operator_host.files[TARIFF_URL] = sample_file(*TARIFFS_2026, VARIO, VARIO_ENERGY, *TARIFFS_2027)
    host = Platform()
    with (
        patch(COORDINATOR + "async_fetch_meter_slots", host._fetch),
        patch(FLOW + "async_fetch_meter_slots", host._fetch),
        patch(COORDINATOR + "random.uniform", return_value=30.0),
    ):
        yield host


def vario_entry(**data):
    return automatic_entry({CONF_GRID_PRODUCT: "Netz Vario", CONF_ACCESS_KEY: KEY, CONF_METERING_CODE: CODE, **data})


CHOICE = {CONF_MUNICIPALITY: "Musterwil", CONF_ENERGY_PRODUCT: "Basic Energie", CONF_GRID_PRODUCT: "Netz Vario"}
FIGURES = {CONF_NATIONAL_LEVIES_RP: 1.5, CONF_VAT_PERCENT: 8.1, CONF_VAT_EXEMPT_LEVIES_RP: 0.0}


async def _to_access_step(hass: HomeAssistant, result, choice: dict | None = None):
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"operator_search": "Muster", CONF_OPERATOR_ID: OPERATOR_ID, "manual_url": ""}
    )
    assert result["step_id"] == "location"
    return await hass.config_entries.flow.async_configure(result["flow_id"], {**CHOICE, CONF_GRID_INCLUDES_LEVIES: True, **(choice or {})})


async def test_the_price_of_an_entry_with_a_key(hass: HomeAssistant, wednesday_morning, platform) -> None:
    await setup_entry(hass, vario_entry())
    # as for an openly published grid price: 12 + 9.0 + 0.5 + 1.5 = 23 Rp, x 1.081
    assert value_of(hass, PRICE) == 0.24863
    assert len(state_of(hass, PRICE).attributes["raw_today"]) == 96
    assert platform.calls == ["grid"]
    assert not hass.config_entries.flow.async_progress()


async def test_the_diagnostics_hide_key_and_metering_point(hass: HomeAssistant, wednesday_morning, platform) -> None:
    entry = await setup_entry(hass, vario_entry())
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["entry"]["data"][CONF_ACCESS_KEY] == diagnostics["entry"]["data"][CONF_METERING_CODE] == "**REDACTED**"
    assert KEY not in str(diagnostics) and CODE not in str(diagnostics)
    assert diagnostics["coordinator"]["grid_products"]["Netz Vario"]["dynamic_access"] is True


async def test_a_refused_key_asks_for_a_new_one(hass: HomeAssistant, wednesday_morning, platform, caplog) -> None:
    entry = await setup_entry(hass, vario_entry())
    platform.key = "renewed"
    await travel(hass, wednesday_morning, "2026-11-18 11:01:00+01:00")
    assert value_of(hass, PRICE) == round((12 + 9.4 + 0.5 + 1.5) * 1.081 / 100, 5)  # the prices already read stay
    flows = hass.config_entries.flow.async_progress()
    assert [(f["context"]["source"], f["step_id"]) for f in flows] == [("reauth", "reauth_confirm")]
    assert KEY not in caplog.text and CODE not in caplog.text

    # an hour later, not every ten minutes, and there is still one dialog
    asked = len(platform.calls)
    await travel(hass, wednesday_morning, "2026-11-18 11:30:00+01:00")
    assert len(platform.calls) == asked
    await travel(hass, wednesday_morning, "2026-11-18 12:05:00+01:00")
    assert len(platform.calls) == asked + 1
    assert len(hass.config_entries.flow.async_progress()) == 1

    flow = flows[0]["flow_id"]
    form = await hass.config_entries.flow.async_configure(flow)
    fields = {str(k): k for k in form["data_schema"].schema}
    assert fields[CONF_METERING_CODE].default() == CODE
    assert form["description_placeholders"]["operator"] == "Musterwerk AG"
    result = await hass.config_entries.flow.async_configure(flow, {CONF_METERING_CODE: CODE})  # the stored key again
    assert result["errors"] == {"base": "invalid_auth"}
    result = await hass.config_entries.flow.async_configure(flow, {CONF_ACCESS_KEY: "Bearer renewed", CONF_METERING_CODE: CODE})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "reauth_successful"
    await hass.async_block_till_done()
    assert entry.data[CONF_ACCESS_KEY] == "renewed"
    assert entry.state is config_entries.ConfigEntryState.LOADED


async def test_an_entry_whose_product_comes_to_need_a_key(hass: HomeAssistant, wednesday_morning, platform) -> None:
    """An entry from before, without a key: no price, and the dialog that asks for it."""
    entry = await setup_entry(hass, automatic_entry({CONF_GRID_PRODUCT: "Netz Vario"}))
    assert state_of(hass, PRICE).state in (STATE_UNKNOWN, STATE_UNAVAILABLE)
    assert platform.calls == []
    flow = hass.config_entries.flow.async_progress()[0]["flow_id"]
    platform.answers["grid"] = {"prices": []}  # the key alone is in question here
    result = await hass.config_entries.flow.async_configure(flow, {CONF_ACCESS_KEY: KEY, CONF_METERING_CODE: CODE})
    assert result["reason"] == "reauth_successful"
    await hass.async_block_till_done()
    assert entry.data[CONF_METERING_CODE] == CODE


async def test_setup_asks_for_the_key_and_tries_it(hass: HomeAssistant, wednesday_morning, platform) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await _to_access_step(hass, result, {CONF_ENERGY_PRODUCT: "Energie Vario"})
    assert result["step_id"] == "access" and result["description_placeholders"] == {"operator": "Musterwerk AG"}

    async def submit(key: str, code: str):
        return await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_ACCESS_KEY: key, CONF_METERING_CODE: code})

    assert (await submit(KEY, "12345"))["errors"] == {"base": "invalid_metering_code"}
    assert (await submit("  ", CODE))["errors"] == {"base": "invalid_auth"}
    assert (await submit("wrong", CODE))["errors"] == {"base": "invalid_auth"}
    platform.error = PricesUnreadable("down")
    again = await submit(KEY, CODE)
    assert again["errors"] == {"base": "access_cannot_connect"}
    assert {str(k): k for k in again["data_schema"].schema}[CONF_METERING_CODE].default() == CODE  # as typed
    platform.error = None
    grid, platform.answers["grid"] = platform.answers["grid"], {"prices": []}
    assert (await submit(KEY, CODE))["errors"] == {"base": "access_no_prices"}
    platform.answers["grid"] = grid

    done = await submit(KEY, CODE)
    assert done["type"] is FlowResultType.CREATE_ENTRY
    assert done["data"][CONF_ACCESS_KEY] == KEY and done["data"][CONF_METERING_CODE] == CODE
    await hass.async_block_till_done()
    assert KEY not in done["title"] and CODE not in str(done["result"].unique_id)
    # 10.0 + 9.0 + 0.5 = 19.5 Rp, x 1.081
    assert value_of(hass, f"sensor.elcom_musterwerk_ag_{done['result'].entry_id[-4:].lower()}_price_current") == 0.21079


async def test_reconfiguring_keeps_the_key(hass: HomeAssistant, wednesday_morning, platform) -> None:
    entry = await setup_entry(hass, vario_entry())
    result = await _to_access_step(hass, await entry.start_reconfigure_flow(hass))
    assert result["step_id"] == "access"
    fields = {str(k): k for k in result["data_schema"].schema}
    assert fields[CONF_METERING_CODE].default() == CODE
    assert KEY not in str(result)  # the stored key is not shown
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_METERING_CODE: CODE})
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert entry.data[CONF_ACCESS_KEY] == KEY


async def test_the_configure_dialog_asks_for_the_key_and_drops_it_again(hass: HomeAssistant, wednesday_morning, platform) -> None:
    entry = await setup_entry(hass, automatic_entry())

    async def choose(grid: str):
        result = await hass.config_entries.options.async_init(entry.entry_id)
        return await hass.config_entries.options.async_configure(result["flow_id"], {**CHOICE, CONF_GRID_PRODUCT: grid, **FIGURES})

    result = await choose("Netz Vario")
    assert result["step_id"] == "access" and entry.data[CONF_GRID_PRODUCT] == "Doppel Netz"  # nothing is stored yet
    result = await hass.config_entries.options.async_configure(result["flow_id"], {CONF_ACCESS_KEY: "wrong", CONF_METERING_CODE: CODE})
    assert result["errors"] == {"base": "invalid_auth"}
    result = await hass.config_entries.options.async_configure(result["flow_id"], {CONF_ACCESS_KEY: KEY, CONF_METERING_CODE: CODE})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.data[CONF_GRID_PRODUCT] == "Netz Vario" and entry.data[CONF_ACCESS_KEY] == KEY
    assert CONF_ACCESS_KEY not in entry.options

    # back to a product without: the key goes
    assert (await choose("Basic Netz"))["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert CONF_ACCESS_KEY not in entry.data and CONF_METERING_CODE not in entry.data
