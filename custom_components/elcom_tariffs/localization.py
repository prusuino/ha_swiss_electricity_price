"""Runtime string localization (device info, tariff-level labels, calculation text).

Entity names come from Home Assistant's translation files (strings.json /
translations/*.json, `entity.<platform>.<key>.name`). The device name, the
tariff-level texts shown as states and attributes, the calculation text and
the notification are put together by this integration's Python code and are
not covered by that mechanism, so we do our own minimal lookup here, keyed by
hass.config.language. Falls back to English for any language we don't have
strings for.

Raw tariff/product names and municipality names come directly from the
selected operator's own tariff data and are never translated — they are the
operator's official product/place names, not descriptive text.
"""
from __future__ import annotations

from homeassistant.core import HomeAssistant

SUPPORTED_LANGUAGES = ("de", "en", "fr", "it")

STRINGS: dict[str, dict[str, str]] = {
    "no_municipality": {
        "de": "keine",
        "en": "none",
        "fr": "aucune",
        "it": "nessuno",
    },
    "levies_hint_included": {
        "de": " Ein Vergleich mit den Preisen, die {operator} der ElCom gemeldet hat, zeigt: Der Netzpreis enthält die Abgaben. Das Häkchen ist entsprechend gesetzt.",
        "en": " A comparison with the prices {operator} reported to ElCom shows that the grid price contains the levies. The box is ticked accordingly.",
        "fr": " Une comparaison avec les prix que {operator} a annoncés à l'ElCom montre que le prix du réseau contient les redevances. La case est cochée en conséquence.",
        "it": " Un confronto con i prezzi che {operator} ha comunicato all'ElCom mostra che il prezzo di rete contiene i tributi. La casella è selezionata di conseguenza.",
    },
    "levies_hint_not_included": {
        "de": " Ein Vergleich mit den Preisen, die {operator} der ElCom gemeldet hat, zeigt: Der Netzpreis enthält die Abgaben nicht. Das Häkchen ist deshalb nicht gesetzt, und {levies} Rp/kWh werden dazugerechnet.",
        "en": " A comparison with the prices {operator} reported to ElCom shows that the grid price does not contain the levies. The box is therefore not ticked, and {levies} Rp/kWh are added.",
        "fr": " Une comparaison avec les prix que {operator} a annoncés à l'ElCom montre que le prix du réseau ne contient pas les redevances. La case n'est donc pas cochée, et {levies} ct/kWh sont ajoutés.",
        "it": " Un confronto con i prezzi che {operator} ha comunicato all'ElCom mostra che il prezzo di rete non contiene i tributi. La casella non è quindi selezionata e vengono aggiunti {levies} ct/kWh.",
    },
    "municipality_not_listed": {
        "de": "Meine Gemeinde ist nicht aufgeführt (keine Gemeindeabgabe)",
        "en": "My municipality is not listed (no municipal levy)",
        "fr": "Ma commune ne figure pas dans la liste (pas de redevance communale)",
        "it": "Il mio comune non è nell'elenco (nessun tributo comunale)",
    },
    "device_name": {
        "de": "{operator} Strompreise ({municipality}, {energy_product})",
        "en": "{operator} Electricity Prices ({municipality}, {energy_product})",
        "fr": "Prix de l'électricité {operator} ({municipality}, {energy_product})",
        "it": "Prezzi elettricità {operator} ({municipality}, {energy_product})",
    },
    "device_name_no_municipality": {
        "de": "{operator} Strompreise ({energy_product})",
        "en": "{operator} Electricity Prices ({energy_product})",
        "fr": "Prix de l'électricité {operator} ({energy_product})",
        "it": "Prezzi elettricità {operator} ({energy_product})",
    },
    "device_name_manual": {
        "de": "{operator} Strompreise (manuell)",
        "en": "{operator} Electricity Prices (manual)",
        "fr": "Prix de l'électricité {operator} (manuel)",
        "it": "Prezzi elettricità {operator} (manuale)",
    },
    "model": {
        "de": "Maschinenlesbare Tarife (ElCom / VSE-Standard)",
        "en": "Machine-Readable Tariffs (ElCom / VSE Standard)",
        "fr": "Tarifs lisibles par machine (ElCom / norme AES)",
        "it": "Tariffe leggibili da macchina (ElCom / standard AES)",
    },
    "tariff_level_high": {
        "de": "Hochtarif",
        "en": "High tariff",
        "fr": "Tarif haut",
        "it": "Tariffa alta",
    },
    "tariff_level_low": {
        "de": "Niedertarif",
        "en": "Low tariff",
        "fr": "Tarif bas",
        "it": "Tariffa bassa",
    },
    "tariff_level_medium": {
        "de": "Mitteltarif",
        "en": "Medium tariff",
        "fr": "Tarif moyen",
        "it": "Tariffa media",
    },
    "tariff_level_flat": {
        "de": "Einheitstarif",
        "en": "Flat tariff",
        "fr": "Tarif unique",
        "it": "Tariffa unica",
    },
    "tariff_level_dynamic": {
        "de": "Dynamischer Tarif",
        "en": "Dynamic tariff",
        "fr": "Tarif dynamique",
        "it": "Tariffa dinamica",
    },
    "next_period_notification_title": {
        "de": "Neue Stromtarife ab {date}",
        "en": "New electricity tariffs from {date}",
        "fr": "Nouveaux tarifs d'électricité dès le {date}",
        "it": "Nuove tariffe elettriche dal {date}",
    },
    "next_period_notification": {
        "de": (
            "{operator} hat die Tarife ab {date} veröffentlicht. Energie + Netz ({energy_product} + {grid_product}), "
            "ohne Abgaben und MWST: Hochtarif {old_high:.2f} → {new_high:.2f} Rp/kWh ({high_pct:+.1f} %), "
            "Niedertarif {old_low:.2f} → {new_low:.2f} Rp/kWh ({low_pct:+.1f} %). "
            "Details im Sensor «Strompreis nächste Tarifperiode»."
        ),
        "en": (
            "{operator} has published its tariffs from {date}. Energy + grid ({energy_product} + {grid_product}), "
            "before levies and VAT: high tariff {old_high:.2f} → {new_high:.2f} Rp/kWh ({high_pct:+.1f} %), "
            "low tariff {old_low:.2f} → {new_low:.2f} Rp/kWh ({low_pct:+.1f} %). "
            "Details in the sensor \"Electricity Price Next Tariff Period\"."
        ),
        "fr": (
            "{operator} a publié ses tarifs dès le {date}. Énergie + réseau ({energy_product} + {grid_product}), "
            "hors redevances et TVA : tarif haut {old_high:.2f} → {new_high:.2f} ct./kWh ({high_pct:+.1f} %), "
            "tarif bas {old_low:.2f} → {new_low:.2f} ct./kWh ({low_pct:+.1f} %). "
            "Détails dans le capteur « Prix de l'électricité prochaine période tarifaire »."
        ),
        "it": (
            "{operator} ha pubblicato le tariffe dal {date}. Energia + rete ({energy_product} + {grid_product}), "
            "senza oneri e IVA: tariffa alta {old_high:.2f} → {new_high:.2f} ct./kWh ({high_pct:+.1f} %), "
            "tariffa bassa {old_low:.2f} → {new_low:.2f} ct./kWh ({low_pct:+.1f} %). "
            "Dettagli nel sensore «Prezzo dell'elettricità prossimo periodo tariffario»."
        ),
    },
    "weekday_mo": {"de": "Montag", "en": "Monday", "fr": "Lundi", "it": "Lunedì"},
    "weekday_tu": {"de": "Dienstag", "en": "Tuesday", "fr": "Mardi", "it": "Martedì"},
    "weekday_we": {"de": "Mittwoch", "en": "Wednesday", "fr": "Mercredi", "it": "Mercoledì"},
    "weekday_th": {"de": "Donnerstag", "en": "Thursday", "fr": "Jeudi", "it": "Giovedì"},
    "weekday_fr": {"de": "Freitag", "en": "Friday", "fr": "Vendredi", "it": "Venerdì"},
    "weekday_sa": {"de": "Samstag", "en": "Saturday", "fr": "Samedi", "it": "Sabato"},
    "weekday_su": {"de": "Sonntag", "en": "Sunday", "fr": "Dimanche", "it": "Domenica"},
    "operator_direct_hint": {
        "de": " (direkter Link)",
        "en": " (direct link)",
        "fr": " (lien direct)",
        "it": " (link diretto)",
    },
    "operator_uncertain_hint": {
        "de": " (Auto-Erkennung, evtl. nicht möglich)",
        "en": " (auto-detect, may not work)",
        "fr": " (détection automatique, incertaine)",
        "it": " (rilevamento automatico, incerto)",
    },
    # {cantonal_part} and {exempt_part} are empty unless the entry has
    # cantonal levies / an amount exempt from VAT (see sensor.py), so the
    # text of an entry without them reads as it always did.
    "calculation_formula": {
        "de": (
            "{energy_rp:.2f} Rp Energie ({energy_product}) + {grid_rp:.2f} Rp Netz ({grid_product}) "
            "+ {municipality_rp:.2f} Rp Gemeindeabgabe ({municipality}) + {national_rp:.2f} Rp nationale Abgaben{cantonal_part} "
            "= {subtotal_rp:.2f} Rp, × {factor:.3f} ({vat:g}% MWST){exempt_part} "
            "= {final_rp:.2f} Rp/kWh = {final_chf:.4f} CHF/kWh"
        ),
        "en": (
            "{energy_rp:.2f} Rp energy ({energy_product}) + {grid_rp:.2f} Rp grid ({grid_product}) "
            "+ {municipality_rp:.2f} Rp municipality levy ({municipality}) + {national_rp:.2f} Rp national levies{cantonal_part} "
            "= {subtotal_rp:.2f} Rp, × {factor:.3f} ({vat:g}% VAT){exempt_part} "
            "= {final_rp:.2f} Rp/kWh = {final_chf:.4f} CHF/kWh"
        ),
        "fr": (
            "{energy_rp:.2f} Rp énergie ({energy_product}) + {grid_rp:.2f} Rp réseau ({grid_product}) "
            "+ {municipality_rp:.2f} Rp taxe communale ({municipality}) + {national_rp:.2f} Rp redevances nationales{cantonal_part} "
            "= {subtotal_rp:.2f} Rp, × {factor:.3f} ({vat:g}% TVA){exempt_part} "
            "= {final_rp:.2f} Rp/kWh = {final_chf:.4f} CHF/kWh"
        ),
        "it": (
            "{energy_rp:.2f} Rp energia ({energy_product}) + {grid_rp:.2f} Rp rete ({grid_product}) "
            "+ {municipality_rp:.2f} Rp tassa comunale ({municipality}) + {national_rp:.2f} Rp oneri nazionali{cantonal_part} "
            "= {subtotal_rp:.2f} Rp, × {factor:.3f} ({vat:g}% IVA){exempt_part} "
            "= {final_rp:.2f} Rp/kWh = {final_chf:.4f} CHF/kWh"
        ),
    },
    "calculation_cantonal_part": {
        "de": " + {cantonal_rp:.3f} Rp kantonale Abgaben",
        "en": " + {cantonal_rp:.3f} Rp cantonal levies",
        "fr": " + {cantonal_rp:.3f} Rp taxes cantonales",
        "it": " + {cantonal_rp:.3f} Rp tasse cantonali",
    },
    "calculation_exempt_part": {
        "de": " = {taxed_rp:.3f} Rp + {exempt_rp:.3f} Rp Abgaben ohne MWST",
        "en": " = {taxed_rp:.3f} Rp + {exempt_rp:.3f} Rp levies exempt from VAT",
        "fr": " = {taxed_rp:.3f} Rp + {exempt_rp:.3f} Rp taxes hors TVA",
        "it": " = {taxed_rp:.3f} Rp + {exempt_rp:.3f} Rp tasse esenti da IVA",
    },
    "calculation_formula_manual": {
        "de": (
            "{tariff_rp:.2f} Rp manuell eingegebener Tarif + {national_rp:.2f} Rp nationale Abgaben "
            "= {subtotal_rp:.2f} Rp, × {factor:.3f} ({vat:g}% MWST){exempt_part} "
            "= {final_rp:.2f} Rp/kWh = {final_chf:.4f} CHF/kWh"
        ),
        "en": (
            "{tariff_rp:.2f} Rp manually entered tariff + {national_rp:.2f} Rp national levies "
            "= {subtotal_rp:.2f} Rp, × {factor:.3f} ({vat:g}% VAT){exempt_part} "
            "= {final_rp:.2f} Rp/kWh = {final_chf:.4f} CHF/kWh"
        ),
        "fr": (
            "{tariff_rp:.2f} Rp tarif saisi manuellement + {national_rp:.2f} Rp redevances nationales "
            "= {subtotal_rp:.2f} Rp, × {factor:.3f} ({vat:g}% TVA){exempt_part} "
            "= {final_rp:.2f} Rp/kWh = {final_chf:.4f} CHF/kWh"
        ),
        "it": (
            "{tariff_rp:.2f} Rp tariffa inserita manualmente + {national_rp:.2f} Rp oneri nazionali "
            "= {subtotal_rp:.2f} Rp, × {factor:.3f} ({vat:g}% IVA){exempt_part} "
            "= {final_rp:.2f} Rp/kWh = {final_chf:.4f} CHF/kWh"
        ),
    },
}

TARIFF_LEVEL_KEY_MAP: dict[str, str] = {
    "high": "tariff_level_high",
    "low": "tariff_level_low",
    "medium": "tariff_level_medium",
    "flat": "tariff_level_flat",
    "dynamic": "tariff_level_dynamic",
}


def get_language(hass: HomeAssistant) -> str:
    lang = (hass.config.language or "en").lower().split("-")[0]
    return lang if lang in SUPPORTED_LANGUAGES else "en"


def t(key: str, hass: HomeAssistant, **kwargs: object) -> str:
    """Look up a localized string by key, formatted with kwargs."""
    lang = get_language(hass)
    template = STRINGS.get(key, {}).get(lang) or STRINGS.get(key, {}).get("en") or key
    return template.format(**kwargs) if kwargs else template


def tariff_level_text(level: str | None, hass: HomeAssistant) -> str | None:
    """Translate a canonical tariff-level key ("high"/"low"/"medium"/"flat"/"dynamic") for display."""
    if not level:
        return None
    key = TARIFF_LEVEL_KEY_MAP.get(level)
    return t(key, hass) if key else level
