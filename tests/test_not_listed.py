"""A municipality the operator's file does not name, and a municipal levy
the file gives as a percentage only (both as in the file of WWZ)."""
from __future__ import annotations

import copy
from unittest.mock import patch

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir

from custom_components.elcom_tariffs.config_flow import NOT_LISTED
from custom_components.elcom_tariffs.const import (
    CONF_ENERGY_PRODUCT,
    CONF_GRID_INCLUDES_LEVIES,
    CONF_GRID_PRODUCT,
    CONF_MUNICIPALITY,
    DOMAIN,
)
from custom_components.elcom_tariffs.coordinator import percent_issue_id, percent_levy_note

from .test_config_flow import COORDINATOR, FLOW, OPERATOR_ID, OPERATORS, RAW, _pick_operator

PRODUCTS = {CONF_ENERGY_PRODUCT: "Basic Energie", CONF_GRID_PRODUCT: "Basic Netz", CONF_GRID_INCLUDES_LEVIES: True}


def _file() -> dict:
    """The sample file with a second municipality whose levy is a percentage."""
    raw = copy.deepcopy(RAW)
    raw["tariffs"][-1]["prices"]["municipalityTaxes"].append({
        "municipalityName": "Prozentingen", "municipalityEnergy": [{"price": 0}], "municipalityBase": {"price": 0},
        "municipalityComment": "Konzessionsgebühren auf Netznutzung: Prozentingen 8,5%",
    })
    return raw


@pytest.fixture
def network():
    raw = _file()
    with (
        patch(FLOW + "async_fetch_operator_directory", return_value=OPERATORS),
        patch(FLOW + "async_verify_direct_links", return_value=None),
        patch(FLOW + "async_resolve_tariff_url", side_effect=lambda hass, url: url),
        patch(FLOW + "async_fetch_raw_tariffs", return_value=raw),
        patch(COORDINATOR + "async_fetch_operator_url", return_value=None),
        patch(COORDINATOR + "async_resolve_tariff_url", side_effect=lambda hass, url: url),
        patch(COORDINATOR + "async_fetch_raw_tariffs", return_value=raw),
    ):
        yield


def _options(result, field: str) -> list[dict]:
    selector = next(value for key, value in result["data_schema"].schema.items() if str(key) == field)
    return list(selector.config["options"])


async def _setup(hass: HomeAssistant, municipality: str):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await _pick_operator(hass, result)
    options = _options(result, CONF_MUNICIPALITY)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_MUNICIPALITY: municipality, **PRODUCTS})
    await hass.async_block_till_done()
    return result, options


async def test_a_municipality_that_is_not_listed(hass: HomeAssistant, enable_custom_integrations, network) -> None:
    result, options = await _setup(hass, NOT_LISTED)
    assert [o["value"] for o in options] == ["Musterwil", "Prozentingen", NOT_LISTED]  # last in the list
    assert options[-1]["label"] == "My municipality is not listed (no municipal levy)"
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.data[CONF_MUNICIPALITY] == ""  # as for an operator without a municipality section
    assert entry.unique_id == f"{OPERATOR_ID}__Basic Energie_Basic Netz"
    issues = ir.async_get(hass)
    assert not [i for i in issues.issues.values() if i.domain == DOMAIN]  # nothing is missing
    # the price is there, without a municipal levy: (12 + 8) Rp × 1.081 on a weekday, (9 + 8) at night
    price = next(s for s in hass.states.async_all("sensor") if s.entity_id.endswith("_price_current"))
    assert price.state not in ("unavailable", "unknown")
    assert "municipality levy (none)" in price.attributes["calculation"]
    assert price.attributes["municipality_rp_kwh"] == 0 and float(price.state) in (pytest.approx(0.2162), pytest.approx(0.18377))

    # Configure opens on "not listed" and keeps it; a listed one can be chosen later
    form = await hass.config_entries.options.async_init(entry.entry_id)
    defaults = {str(key): key.default() for key in form["data_schema"].schema if callable(getattr(key, "default", None))}
    assert defaults[CONF_MUNICIPALITY] == NOT_LISTED
    result = await hass.config_entries.options.async_configure(form["flow_id"], {**defaults, CONF_MUNICIPALITY: NOT_LISTED})
    await hass.async_block_till_done()
    assert entry.data[CONF_MUNICIPALITY] == ""
    form = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(form["flow_id"], {**defaults, CONF_MUNICIPALITY: "Musterwil"})
    await hass.async_block_till_done()
    assert entry.data[CONF_MUNICIPALITY] == "Musterwil"


async def test_a_levy_given_as_a_percentage_is_said_to_be_missing(hass: HomeAssistant, enable_custom_integrations, network) -> None:
    result, _ = await _setup(hass, "Prozentingen")
    entry = result["result"]
    issue = ir.async_get(hass).async_get_issue(DOMAIN, percent_issue_id(entry))
    assert issue is not None and issue.translation_key == "municipal_levy_percent"
    assert issue.translation_placeholders == {
        "operator": "Musterwerk AG", "municipality": "Prozentingen",
        "comment": "Konzessionsgebühren auf Netznutzung: Prozentingen 8,5%",
    }
    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert ir.async_get(hass).async_get_issue(DOMAIN, percent_issue_id(entry)) is None


async def test_a_levy_with_an_amount_raises_nothing(hass: HomeAssistant, enable_custom_integrations, network) -> None:
    result, _ = await _setup(hass, "Musterwil")
    assert ir.async_get(hass).async_get_issue(DOMAIN, percent_issue_id(result["result"])) is None


def test_what_counts_as_a_percentage_levy() -> None:
    assert percent_levy_note({"rp_kwh": 0.0, "base_price_chf": 0, "comment": "Hochdorf 8,5%"}) == "Hochdorf 8,5%"
    assert percent_levy_note({"rp_kwh": 0.47, "base_price_chf": 0, "comment": "5% Rabatt"}) is None  # has an amount
    assert percent_levy_note({"rp_kwh": 0, "base_price_chf": 2.0, "comment": "8%"}) is None  # has a base price
    assert percent_levy_note({"rp_kwh": 0, "base_price_chf": 0, "comment": "keine Abgabe"}) is None
    assert percent_levy_note({"rp_kwh": 0, "base_price_chf": 0, "comment": None}) is None
    assert percent_levy_note(None) is None
