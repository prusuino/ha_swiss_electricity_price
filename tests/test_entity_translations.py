"""Entity names and icons from the translation files (quality scale, Gold):
the entity ids and unique ids of an entry are what they were before the
names moved there, the names read the same in every language, every
translation key has its icon in icons.json, and the two URL fragments
among the diagnostic sensors start disabled on a new installation."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.elcom_tariffs.const import CONF_CANTONAL_LEVIES

from .common import (
    CANTONAL,
    ENTRY_ID,
    MANUAL_ENTRY_ID,
    MANUAL_PREFIX,
    PREFIX,
    TARIFF_URL,
    TARIFFS_2026,
    TAXE,
    automatic_entry,
    enable_source_sensors,
    manual_entry,
    name_of,
    sample_file,
    setup_entry,
    state_of,
)

COMPONENT = Path(__file__).parent.parent / "custom_components" / "elcom_tariffs"
DEVICE = "Musterwerk AG Electricity Prices (Musterwil, Basic Energie)"

# entity id (without the entry's prefix) -> unique id (without the entry id), English name.
# The ids are the ones releases up to 1.13.0 created; they must never change.
AUTOMATIC = {
    "binary_sensor.{p}_high_tariff": ("high_tariff", "High Tariff Active"),
    "calendar.{p}_tariff": ("tariff_calendar", "Tariff Calendar"),
    "number.{p}_municipal_levy_vat_exempt": ("municipal_levy_vat_exempt", "Municipal Levy Exempt from VAT"),
    "number.{p}_national_levies": ("national_levies", "National Electricity Levies"),
    "number.{p}_vat_exempt_levies": ("vat_exempt_levies", "Levies Exempt from VAT"),
    "number.{p}_vat_percent": ("vat", "VAT Rate"),
    "sensor.{p}_cantonal_levy_ge_kantonale_abgaben": ("cantonal_ge_kantonale_abgaben", "Cantonal Levy GE – Kantonale Abgaben"),
    "sensor.{p}_cantonal_levy_ne_redevance": ("cantonal_ne_redevance", "Cantonal Levy NE – Redevance"),
    "sensor.{p}_cantonal_levy_sg_pauschale": ("cantonal_sg_pauschale", "Cantonal Levy SG – Pauschale"),
    "sensor.{p}_cantonal_levy_vd_emolument_cantonal": ("cantonal_vd_emolument_cantonal", "Cantonal Levy VD – Emolument cantonal"),
    "sensor.{p}_cantonal_levy_vd_taxe_cantonale": ("cantonal_vd_taxe_cantonale", "Cantonal Levy VD – Taxe cantonale"),
    "sensor.{p}_diagnostics_filename": ("diagnostics_filename", "Diagnostics: File Name"),
    "sensor.{p}_diagnostics_host": ("diagnostics_host", "Diagnostics: Source (Host)"),
    "sensor.{p}_diagnostics_last_checked": ("diagnostics_last_checked", "Diagnostics: Last Checked"),
    "sensor.{p}_diagnostics_path": ("diagnostics_path", "Diagnostics: Path"),
    "sensor.{p}_diagnostics_year": ("diagnostics_year", "Diagnostics: Validity Year"),
    "sensor.{p}_energy_basic_energie": ("energy_basic_energie", "Basic Energie"),
    "sensor.{p}_energy_basic_energie_base_fee": ("energy_basic_energie_base_fee", "Basic Energie (Base Fee)"),
    "sensor.{p}_energy_basic_energie_high": ("energy_basic_energie_high", "Basic Energie (High tariff)"),
    "sensor.{p}_energy_basic_energie_low": ("energy_basic_energie_low", "Basic Energie (Low tariff)"),
    "sensor.{p}_energy_green_energie": ("energy_green_energie", "Green Energie"),
    "sensor.{p}_grid_basic_netz": ("grid_basic_netz", "Basic Netz"),
    "sensor.{p}_grid_basic_netz_base_fee": ("grid_basic_netz_base_fee", "Basic Netz (Base Fee)"),
    "sensor.{p}_grid_doppel_netz": ("grid_doppel_netz", "Doppel Netz"),
    "sensor.{p}_grid_doppel_netz_high": ("grid_doppel_netz_high", "Doppel Netz (High tariff)"),
    "sensor.{p}_grid_doppel_netz_low": ("grid_doppel_netz_low", "Doppel Netz (Low tariff)"),
    "sensor.{p}_metering_messung_lastgang": ("metering_messung_lastgang", "Messung Lastgang"),
    "sensor.{p}_metering_messung_quartal": ("metering_messung_quartal", "Messung Quartal"),
    "sensor.{p}_metering_messung_standard": ("metering_messung_standard", "Messung Standard"),
    "sensor.{p}_municipality_levy_beispielingen": ("municipality_beispielingen", "Municipality Levy Beispielingen"),
    "sensor.{p}_municipality_levy_musterwil": ("municipality_musterwil", "Municipality Levy Musterwil"),
    "sensor.{p}_price_current": ("price_current", "Current Electricity Price"),
    "sensor.{p}_price_high": ("price_high", "Electricity Price High tariff"),
    "sensor.{p}_price_low": ("price_low", "Electricity Price Low tariff"),
    "sensor.{p}_price_next_period": ("price_next_period", "Electricity Price Next Tariff Period"),
    "sensor.{p}_tariff_level": ("tariff_status", "Tariff Level"),
}
MANUAL = {
    "binary_sensor.{p}_high_tariff": ("high_tariff", "High Tariff Active"),
    "calendar.{p}_tariff": ("tariff_calendar", "Tariff Calendar"),
    "number.{p}_national_levies": ("national_levies", "National Electricity Levies"),
    "number.{p}_vat_exempt_levies": ("vat_exempt_levies", "Levies Exempt from VAT"),
    "number.{p}_vat_percent": ("vat", "VAT Rate"),
    "sensor.{p}_base_fee": ("grid_fee", "Base Fee"),
    "sensor.{p}_price_current": ("price_current", "Current Electricity Price"),
    "sensor.{p}_price_high": ("price_high", "Electricity Price High tariff"),
    "sensor.{p}_price_low": ("price_low", "Electricity Price Low tariff"),
    "sensor.{p}_tariff_level": ("tariff_status", "Tariff Level"),
}

# What the integration's own lookup produced up to 1.13.0, per language.
NAMES = {
    "de": {
        "binary_sensor.{p}_high_tariff": "Hochtarif aktiv",
        "calendar.{p}_tariff": "Tarifkalender",
        "number.{p}_national_levies": "Nationale Stromabgaben",
        "number.{p}_vat_exempt_levies": "Abgaben ohne MWST",
        "number.{p}_municipal_levy_vat_exempt": "Gemeindeabgabe ohne MWST",
        "number.{p}_vat_percent": "MWST-Satz",
        "sensor.{p}_cantonal_levy_vd_taxe_cantonale": "Kantonale Abgabe VD – Taxe cantonale",
        "sensor.{p}_diagnostics_filename": "Diagnose: Dateiname",
        "sensor.{p}_diagnostics_host": "Diagnose: Quelle (Host)",
        "sensor.{p}_diagnostics_last_checked": "Diagnose: Letzte Prüfung",
        "sensor.{p}_diagnostics_path": "Diagnose: Pfad",
        "sensor.{p}_diagnostics_year": "Diagnose: Gültigkeitsjahr",
        "sensor.{p}_energy_basic_energie": "Basic Energie",
        "sensor.{p}_energy_basic_energie_base_fee": "Basic Energie (Grundgebühr)",
        "sensor.{p}_energy_basic_energie_high": "Basic Energie (Hochtarif)",
        "sensor.{p}_energy_basic_energie_low": "Basic Energie (Niedertarif)",
        "sensor.{p}_metering_messung_standard": "Messung Standard",
        "sensor.{p}_municipality_levy_musterwil": "Gemeindeabgabe Musterwil",
        "sensor.{p}_price_current": "Strompreis aktuell",
        "sensor.{p}_price_high": "Strompreis Hochtarif",
        "sensor.{p}_price_low": "Strompreis Niedertarif",
        "sensor.{p}_price_next_period": "Strompreis nächste Tarifperiode",
        "sensor.{p}_tariff_level": "Tarifstufe",
    },
    "fr": {
        "binary_sensor.{p}_high_tariff": "Tarif haut actif",
        "calendar.{p}_tariff": "Calendrier tarifaire",
        "number.{p}_national_levies": "Redevances nationales sur l'électricité",
        "number.{p}_vat_exempt_levies": "Taxes hors TVA",
        "number.{p}_municipal_levy_vat_exempt": "Taxe communale hors TVA",
        "number.{p}_vat_percent": "Taux de TVA",
        "sensor.{p}_cantonal_levy_vd_taxe_cantonale": "Taxe cantonale VD – Taxe cantonale",
        "sensor.{p}_diagnostics_host": "Diagnostic : source (hôte)",
        "sensor.{p}_diagnostics_last_checked": "Diagnostic : dernière vérification",
        "sensor.{p}_diagnostics_year": "Diagnostic : année de validité",
        "sensor.{p}_energy_basic_energie_base_fee": "Basic Energie (Redevance de base)",
        "sensor.{p}_energy_basic_energie_high": "Basic Energie (Tarif haut)",
        "sensor.{p}_energy_basic_energie_low": "Basic Energie (Tarif bas)",
        "sensor.{p}_municipality_levy_musterwil": "Taxe communale Musterwil",
        "sensor.{p}_price_current": "Prix actuel de l'électricité",
        "sensor.{p}_price_high": "Prix de l'électricité Tarif haut",
        "sensor.{p}_price_low": "Prix de l'électricité Tarif bas",
        "sensor.{p}_price_next_period": "Prix de l'électricité prochaine période tarifaire",
        "sensor.{p}_tariff_level": "Niveau tarifaire",
    },
    "it": {
        "binary_sensor.{p}_high_tariff": "Tariffa alta attiva",
        "calendar.{p}_tariff": "Calendario tariffario",
        "number.{p}_national_levies": "Oneri nazionali sull'elettricità",
        "number.{p}_vat_exempt_levies": "Tasse esenti da IVA",
        "number.{p}_municipal_levy_vat_exempt": "Tassa comunale esente da IVA",
        "number.{p}_vat_percent": "Aliquota IVA",
        "sensor.{p}_cantonal_levy_vd_taxe_cantonale": "Tassa cantonale VD – Taxe cantonale",
        "sensor.{p}_diagnostics_host": "Diagnostica: fonte (host)",
        "sensor.{p}_diagnostics_last_checked": "Diagnostica: ultimo controllo",
        "sensor.{p}_diagnostics_year": "Diagnostica: anno di validità",
        "sensor.{p}_energy_basic_energie_base_fee": "Basic Energie (Tassa di base)",
        "sensor.{p}_energy_basic_energie_high": "Basic Energie (Tariffa alta)",
        "sensor.{p}_energy_basic_energie_low": "Basic Energie (Tariffa bassa)",
        "sensor.{p}_municipality_levy_musterwil": "Tassa comunale Musterwil",
        "sensor.{p}_price_current": "Prezzo attuale dell'elettricità",
        "sensor.{p}_price_high": "Prezzo dell'elettricità Tariffa alta",
        "sensor.{p}_price_low": "Prezzo dell'elettricità Tariffa bassa",
        "sensor.{p}_price_next_period": "Prezzo dell'elettricità prossimo periodo tariffario",
        "sensor.{p}_tariff_level": "Livello tariffario",
    },
}


def _registered(hass: HomeAssistant, entry_id: str) -> dict[str, tuple[str, str]]:
    return {
        item.entity_id: (item.unique_id, item.original_name)
        for item in er.async_entries_for_config_entry(er.async_get(hass), entry_id)
    }


def _expected(table: dict[str, tuple[str, str]], prefix: str, entry_id: str) -> dict[str, tuple[str, str]]:
    return {entity_id.format(p=prefix): (f"{entry_id}_{unique_id}", name) for entity_id, (unique_id, name) in table.items()}


async def _with_cantonal_levies(hass: HomeAssistant, operator_host):
    operator_host.files[TARIFF_URL] = sample_file(*TARIFFS_2026, CANTONAL)
    return await setup_entry(hass, automatic_entry({CONF_CANTONAL_LEVIES: [TAXE]}))


async def test_entity_ids_and_unique_ids_are_unchanged(hass: HomeAssistant, wednesday_morning, operator_host) -> None:
    entry = await _with_cantonal_levies(hass, operator_host)
    assert _registered(hass, entry.entry_id) == _expected(AUTOMATIC, PREFIX, ENTRY_ID)
    # the device name in front, the entity's own name after it - as before
    assert state_of(hass, f"sensor.{PREFIX}_price_current").attributes["friendly_name"] == f"{DEVICE} Current Electricity Price"
    assert state_of(hass, f"sensor.{PREFIX}_energy_basic_energie_high").attributes["friendly_name"] == f"{DEVICE} Basic Energie (High tariff)"
    # texts shown as a state stay texts of the integration
    assert state_of(hass, f"sensor.{PREFIX}_tariff_level").state == "High tariff"

    manual = await setup_entry(hass, manual_entry())
    assert _registered(hass, manual.entry_id) == _expected(MANUAL, MANUAL_PREFIX, MANUAL_ENTRY_ID)
    assert state_of(hass, f"sensor.{MANUAL_PREFIX}_base_fee").attributes["friendly_name"] == "Musterwerk AG Electricity Prices (manual) Base Fee"


@pytest.mark.parametrize("language", ["de", "fr", "it"])
async def test_names_read_as_before_in_every_language(hass: HomeAssistant, wednesday_morning, operator_host, language: str) -> None:
    hass.config.language = language
    entry = await _with_cantonal_levies(hass, operator_host)
    registered = _registered(hass, entry.entry_id)
    for entity_id, name in NAMES[language].items():
        assert registered[entity_id.format(p=PREFIX)][1] == name
    # the ids do not follow the language
    assert set(registered) == set(_expected(AUTOMATIC, PREFIX, ENTRY_ID))
    assert {unique_id for unique_id, _name in registered.values()} == {
        unique_id for unique_id, _name in _expected(AUTOMATIC, PREFIX, ENTRY_ID).values()
    }


async def test_a_language_without_texts_gets_the_english_names(hass: HomeAssistant, wednesday_morning, operator_host) -> None:
    hass.config.language = "nl"
    await setup_entry(hass, manual_entry())
    assert name_of(hass, f"sensor.{MANUAL_PREFIX}_price_low") == "Electricity Price Low tariff"
    assert name_of(hass, f"sensor.{MANUAL_PREFIX}_base_fee") == "Base Fee"


async def test_only_the_url_fragments_start_disabled(hass: HomeAssistant, wednesday_morning, operator_host) -> None:
    await setup_entry(hass, automatic_entry())
    registry = er.async_get(hass)
    for part in ("path", "filename"):
        registered = registry.async_get(f"sensor.{PREFIX}_diagnostics_{part}")
        assert registered.disabled_by is er.RegistryEntryDisabler.INTEGRATION
        assert hass.states.get(registered.entity_id) is None
    for part in ("host", "year", "last_checked"):
        assert registry.async_get(f"sensor.{PREFIX}_diagnostics_{part}").disabled_by is None
    # the host sensor carries the whole URL
    assert state_of(hass, f"sensor.{PREFIX}_diagnostics_host").attributes["tariff_file_url"] == TARIFF_URL


async def test_an_installation_that_has_them_keeps_them_enabled(hass: HomeAssistant, wednesday_morning, operator_host) -> None:
    enable_source_sensors(hass)
    await setup_entry(hass, automatic_entry())
    assert state_of(hass, f"sensor.{PREFIX}_diagnostics_path").state == "/files"
    assert state_of(hass, f"sensor.{PREFIX}_diagnostics_filename").state == "tarife_2026.json"


async def test_no_entity_sets_its_icon_in_code(hass: HomeAssistant, wednesday_morning, operator_host) -> None:
    entry = await _with_cantonal_levies(hass, operator_host)
    manual = await setup_entry(hass, manual_entry())
    icons = json.loads((COMPONENT / "icons.json").read_text(encoding="utf-8"))["entity"]
    registry = er.async_get(hass)
    seen = 0
    for item in [*er.async_entries_for_config_entry(registry, entry.entry_id), *er.async_entries_for_config_entry(registry, manual.entry_id)]:
        seen += 1
        assert item.original_icon is None, item.entity_id
        assert item.translation_key in icons[item.domain], item.entity_id
        state = hass.states.get(item.entity_id)
        assert state is None or "icon" not in state.attributes
    assert seen == len(AUTOMATIC) + len(MANUAL)
    assert icons["binary_sensor"]["high_tariff"] == {"default": "mdi:trending-down", "state": {"on": "mdi:trending-up"}}


def test_every_name_has_an_icon_and_every_language_the_same_names() -> None:
    icons = json.loads((COMPONENT / "icons.json").read_text(encoding="utf-8"))["entity"]
    strings = json.loads((COMPONENT / "strings.json").read_text(encoding="utf-8"))
    english = json.loads((COMPONENT / "translations" / "en.json").read_text(encoding="utf-8"))
    assert strings == english
    keys = {platform: set(entries) for platform, entries in strings["entity"].items()}
    assert keys == {platform: set(entries) for platform, entries in icons.items()}
    for language in ("de", "fr", "it"):
        translated = json.loads((COMPONENT / "translations" / f"{language}.json").read_text(encoding="utf-8"))["entity"]
        assert {platform: set(entries) for platform, entries in translated.items()} == keys
        for platform, entries in translated.items():
            assert all(entry["name"].strip() for entry in entries.values()), (language, platform)
