"""Sensors for the Swiss Electricity Price (ElCom) integration — all tariff
products (rate, high/low reference prices, monthly base fee) + metering fees
+ municipality and cantonal levies + combined price, for the selected grid
operator."""
from __future__ import annotations

import hashlib
import re
from datetime import date, datetime
from typing import Any
from urllib.parse import urlsplit

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util
from homeassistant.util import slugify

from .const import (
    CONF_CANTONAL_LEVIES,
    CONF_CANTONAL_LEVIES_VAT_EXEMPT,
    CONF_ENERGY_PRODUCT,
    CONF_GRID_INCLUDES_LEVIES,
    CONF_GRID_PRODUCT,
    CONF_MANUAL_HIGH_RP,
    CONF_MUNICIPALITY,
    DOMAIN,
)
from .coordinator import ElcomTariffCoordinator, current_rate, level_rate, standard_in_force
from .device import device_info, entity_id_prefix
from .levies import Levies, entry_levies
from .levies import level_rp as _level_rp
from .localization import t, tariff_level_text
from .municipal_levy import levy_attributes, levy_of_entry
from .price_schedule import (
    combined_price_at,
    extreme_of_day,
    level_at,
    level_change_attributes,
    entry_level_at,
    level_in_force,
    localized,
    manual_price_at,
    municipal_rate,
    schedule_attributes,
)

_YEAR_RE = re.compile(r"(20\d{2})")

# Units the VSE tariff format uses for flat fees (prices.base.priceUnit),
# spelled out for display. Anything unknown is shown as the file has it.
_FEE_UNITS = {
    "CHF/M": "CHF/month",
    "CHF/MONAT": "CHF/month",
    "CHF/MONTH": "CHF/month",
    "CHF/J": "CHF/year",
    "CHF/A": "CHF/year",
    "CHF/Y": "CHF/year",
    "CHF/JAHR": "CHF/year",
    "CHF/YEAR": "CHF/year",
    "CHF/D": "CHF/day",
    "CHF/TAG": "CHF/day",
    "CHF/DAY": "CHF/day",
}

# The same for the power price (prices.power.priceUnit).
_POWER_UNITS = {
    "CHF/KW/M": "CHF/kW/month",
    "CHF/KW/MONAT": "CHF/kW/month",
    "CHF/KW/MONTH": "CHF/kW/month",
    "CHF/KW/J": "CHF/kW/year",
    "CHF/KW/A": "CHF/kW/year",
    "CHF/KW/Y": "CHF/kW/year",
    "CHF/KW/JAHR": "CHF/kW/year",
    "CHF/KW/YEAR": "CHF/kW/year",
}

# Read from the coordinator; nothing is requested per entity.
PARALLEL_UPDATES = 0


# What follows the product's id in the ids of its further entities.
_PRODUCT_SUFFIXES = ("_high", "_low", "_base_fee", "_power_price", "_storage_refund")

# The kinds of entity named after a product the operator may rename with the year.
_YEARLY_CATEGORIES = ("energy", "grid", "metering")

_SLUG_YEAR = re.compile(r"(?<!\d)20\d\d(?!\d)")


def _without_year(slug: str) -> str:
    """A slug without the year in it, to tell "profil_energie_2027" is
    "profil_energie" (or "profil_2026_energie") a year on."""
    return re.sub(r"_+", "_", _SLUG_YEAR.sub("", slug)).strip("_")


def _fee_unit(raw: str | None) -> str:
    """Display unit of a flat fee; CHF/month when the file names none."""
    if not raw:
        return "CHF/month"
    return _FEE_UNITS.get(raw.strip().upper(), raw.strip())


class _SlugBook:
    """Hands out one id slug per (category, name) and keeps it for the life
    of the entry. slugify() drops characters like "<", "=" and ">", so two
    products that differ only in them — BKW's "Benutzungsdauer <= 3500h/a"
    and "... > 3500h/a" — would collapse into one unique_id and the second
    entity would be refused by Home Assistant. The first name to claim a
    slug keeps it plain (so ids created by earlier versions stay as they
    are); a later name landing on a taken slug gets a short hash of its
    full name appended. Names arriving in one batch are claimed in sorted
    order, so the outcome does not depend on the order within the file.

    Some operators write the year into the product name, which makes "Profil
    Energie 2026" a new product "Profil Energie 2027" every January: a new
    entity each year and a dead one left behind. `registered` holds the
    slugs the entry's entities already have, with the time each was
    created. A name whose slug differs from a registered one in the year
    only, and which no product of today claims, is that product a year on
    and takes over its slug, so the entity, its id and its history go on.
    Where an earlier version has already made the new entity, the older one
    is the one that goes on and the newer is listed in `superseded`, for
    the caller to remove. A slug handed out since the start belongs to an
    entity that is loaded and is never taken over: what appears at midnight
    is a new entity until the next start."""

    def __init__(self, registered: dict[str, dict[str, datetime]] | None = None) -> None:
        self._slugs: dict[tuple[str, str], str] = {}
        self._taken: set[tuple[str, str]] = set()
        self._registered = registered or {}
        self.superseded: list[tuple[str, str]] = []

    def _a_year_ago(self, category: str, slug: str, own: set[str]) -> str | None:
        """The registered slug of the product `slug` was before the year in
        its name changed, if it is to go on in its place."""
        registered = self._registered.get(category, {})
        earlier = [
            other
            for other in registered
            if other != slug
            and other not in own
            and (category, other) not in self._taken
            and _without_year(other) == _without_year(slug)
            and (slug not in registered or registered[other] < registered[slug])
        ]
        return max(earlier, key=lambda other: registered[other]) if earlier else None

    def claim(self, category: str, names: list[str]) -> None:
        own = {slugify(name) for name in names}
        for name in sorted(n for n in names if (category, n) not in self._slugs):
            slug = slugify(name)
            earlier = self._a_year_ago(category, slug, own)
            if earlier is not None and (category, slug) not in self._taken:
                if slug in self._registered.get(category, {}):
                    self.superseded.append((category, slug))
                slug = earlier
            if (category, slug) in self._taken:
                slug = f"{slug}_{hashlib.sha1(name.encode('utf-8')).hexdigest()[:6]}"
            self._taken.add((category, slug))
            self._slugs[(category, name)] = slug

    def get(self, category: str, name: str) -> str:
        return self._slugs[(category, name)]


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: ElcomTariffCoordinator = entry.runtime_data
    prefix = entity_id_prefix(entry)

    if CONF_MANUAL_HIGH_RP in entry.data:
        async_add_entities(_manual_entities(hass, coordinator, entry, prefix))
        return

    entities: list[SensorEntity] = [
        ElcomDiagnosticHostSensor(hass, coordinator, entry, prefix),
        ElcomDiagnosticPathSensor(hass, coordinator, entry, prefix),
        ElcomDiagnosticFilenameSensor(hass, coordinator, entry, prefix),
        ElcomDiagnosticYearSensor(hass, coordinator, entry, prefix),
        ElcomDiagnosticLastCheckedSensor(hass, coordinator, entry, prefix),
    ]
    # The municipality may be empty (operator file without a municipality section).
    if entry.data.get(CONF_ENERGY_PRODUCT) and entry.data.get(CONF_GRID_PRODUCT):
        entities.append(ElcomTariffStatusSensor(hass, coordinator, entry, prefix))
        entities.append(ElcomPriceCurrentSensor(hass, coordinator, entry, prefix))
        entities.append(ElcomPriceLevelSensor(hass, coordinator, entry, "high", prefix))
        entities.append(ElcomPriceLevelSensor(hass, coordinator, entry, "low", prefix))
        entities.append(ElcomNextPeriodPriceSensor(hass, coordinator, entry, prefix))
    async_add_entities(entities)

    # Product, base-fee, metering-fee and municipality entities follow the operator's
    # file: whatever the latest fetch contains and hasn't been created yet
    # is added (a product that first appears in next year's file shows up
    # without a reload). Entities whose key later disappears from the file
    # are kept while Home Assistant runs and report unavailable (see the
    # `available` properties). The entities of energy and grid products
    # that are gone are removed at the next start, when the file is one
    # that can be trusted (see _remove_products_gone); metering-fee and
    # levy entities stay.
    known: set[tuple[str, ...] | str] = set()
    registry = er.async_get(hass)
    registered: dict[str, dict[str, datetime]] = {}
    for registry_entry in er.async_entries_for_config_entry(registry, entry.entry_id):
        for category in _YEARLY_CATEGORIES:
            head = f"{entry.entry_id}_{category}_"
            if registry_entry.domain == "sensor" and registry_entry.unique_id.startswith(head):
                registered.setdefault(category, {})[registry_entry.unique_id[len(head) :]] = registry_entry.created_at
    slugs = _SlugBook(registered)
    first = True

    def _remove(unique_id: str) -> None:
        if entity_id := registry.async_get_entity_id("sensor", DOMAIN, unique_id):
            registry.async_remove(entity_id)

    @callback
    def _async_add_dynamic_entities() -> None:
        nonlocal first
        data = coordinator.data or {}
        new: list[SensorEntity] = []
        for category in ("energy", "grid"):
            slugs.claim(category, list(data.get(category, {})))
            if first:
                # At the start only, while none of these is loaded: the
                # high and low rate sensors of a product that has one rate
                # now (they would stay unavailable for good).
                for name, d in data.get(category, {}).items():
                    if d.get("high_rp_kwh") is None:
                        for suffix in ("high", "low"):
                            _remove(f"{entry.entry_id}_{category}_{slugs.get(category, name)}_{suffix}")
            selected = entry.data.get(CONF_ENERGY_PRODUCT if category == "energy" else CONF_GRID_PRODUCT)
            for name, d in data.get(category, {}).items():
                if d.get("dynamic") and name != selected:
                    # A dynamic product's prices are read only for the entry
                    # that is set to it; elsewhere it would be an entity
                    # without a value.
                    continue
                slug = slugs.get(category, name)
                if (category, name) not in known:
                    known.add((category, name))
                    new.append(ElcomTariffSensor(hass, coordinator, entry, category, name, prefix, slug))
                if d.get("high_rp_kwh") is not None and (category, name, "levels") not in known:
                    known.add((category, name, "levels"))
                    new.append(ElcomTariffLevelSensor(hass, coordinator, entry, category, name, "high_rp_kwh", prefix, slug))
                    new.append(ElcomTariffLevelSensor(hass, coordinator, entry, category, name, "low_rp_kwh", prefix, slug))
                if (d.get("base_price_chf_month") or 0) > 0 and (category, name, "base_fee") not in known:
                    known.add((category, name, "base_fee"))
                    new.append(ElcomBaseFeeSensor(hass, coordinator, entry, category, name, prefix, slug))
                if (d.get("power_price_chf_kw") or 0) > 0 and (category, name, "power_price") not in known:
                    known.add((category, name, "power_price"))
                    new.append(ElcomPowerPriceSensor(hass, coordinator, entry, category, name, prefix, slug))
                if (d.get("storage_refund_chf_kwh") or 0) > 0 and (category, name, "storage_refund") not in known:
                    known.add((category, name, "storage_refund"))
                    new.append(ElcomStorageRefundSensor(hass, coordinator, entry, category, name, prefix, slug))
        if (
            "extremes" not in known
            and entry.data.get(CONF_ENERGY_PRODUCT)
            and entry.data.get(CONF_GRID_PRODUCT)
            and any(
                data.get(category, {}).get(entry.data[key], {}).get("dynamic")
                for category, key in (("energy", CONF_ENERGY_PRODUCT), ("grid", CONF_GRID_PRODUCT))
            )
        ):
            # An entry on a dynamic product: when today's price is lowest and highest.
            known.add("extremes")
            new.append(ElcomPriceExtremeSensor(hass, coordinator, entry, prefix, lowest=True))
            new.append(ElcomPriceExtremeSensor(hass, coordinator, entry, prefix, lowest=False))
        slugs.claim("metering", list(data.get("metering", {})))
        # The entity an earlier version made for a product that only has
        # another year in its name: the one from before goes on (see _SlugBook).
        for category, slug in slugs.superseded:
            for suffix in ("", *_PRODUCT_SUFFIXES):
                _remove(f"{entry.entry_id}_{category}_{slug}{suffix}")
        slugs.superseded.clear()
        if first:
            _remove_products_gone(data)
        first = False
        for name in data.get("metering", {}):
            if ("metering", name) not in known:
                known.add(("metering", name))
                new.append(ElcomMeteringSensor(hass, coordinator, entry, name, prefix, slugs.get("metering", name)))
        slugs.claim("municipality", list(data.get("municipalities", {})))
        for name in data.get("municipalities", {}):
            if ("municipality", name) not in known:
                known.add(("municipality", name))
                new.append(
                    ElcomMunicipalityLevySensor(hass, coordinator, entry, name, prefix, slugs.get("municipality", name))
                )
        slugs.claim("cantonal", list(data.get("cantonal", {})))
        for name in data.get("cantonal", {}):
            if ("cantonal", name) not in known:
                known.add(("cantonal", name))
                new.append(ElcomCantonalLevySensor(hass, coordinator, entry, name, prefix, slugs.get("cantonal", name)))
        if new:
            async_add_entities(new)

    def _remove_products_gone(data: dict[str, Any]) -> None:
        """At the start: the entities of energy and grid products the
        operator's file no longer has. Operators replace products from one
        year to the next, and the old ones would stay unavailable for
        good. Only with a file that has this year's tariffs and both
        products of the entry — another file, or a broken one, at the
        registered address must not cost the entities and their history —
        and never a product of next year's set."""
        chosen = {"energy": entry.data.get(CONF_ENERGY_PRODUCT), "grid": entry.data.get(CONF_GRID_PRODUCT)}
        if data.get("tariff_selection") != "current" or any(
            not name or name not in data.get(category, {}) for category, name in chosen.items()
        ):
            return
        upcoming = data.get("next_period") or {}
        for category in ("energy", "grid"):
            kept = {slugs.get(category, name) for name in data.get(category, {})}
            kept_without_year = {_without_year(slug) for slug in kept} | {
                _without_year(slugify(name)) for name in upcoming.get(category, {})
            }
            for slug in list(registered.get(category, {})):
                # The id of a product, or of one of its further entities.
                product = next(
                    (slug[: -len(suffix)] for suffix in _PRODUCT_SUFFIXES if slug.endswith(suffix)), slug
                )
                if {slug, product} & kept or {_without_year(slug), _without_year(product)} & kept_without_year:
                    continue
                _remove(f"{entry.entry_id}_{category}_{slug}")

    _async_add_dynamic_entities()
    entry.async_on_unload(coordinator.async_add_listener(_async_add_dynamic_entities))


class ElcomTariffSensor(CoordinatorEntity[ElcomTariffCoordinator], SensorEntity):
    """Currently active rate (CHF/kWh) for an energy or grid tariff product.
    The active window is resolved against the clock on every read (and the
    coordinator rewrites the state at every window boundary), not frozen at
    fetch time."""

    _attr_has_entity_name = True
    _attr_native_unit_of_measurement = "CHF/kWh"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self, hass: HomeAssistant, coordinator: ElcomTariffCoordinator, entry: ConfigEntry,
        category: str, name: str, prefix: str, slug: str,
    ) -> None:
        super().__init__(coordinator)
        self._hass_ref = hass
        self._category = category
        self._name_key = name
        self._attr_translation_key = "tariff_rate"
        self._attr_translation_placeholders = {"product": name}
        self._attr_unique_id = f"{entry.entry_id}_{category}_{slug}"
        self._attr_device_info = device_info(hass, entry)
        self.entity_id = f"sensor.{prefix}_{category}_{slug}"

    def _data(self) -> dict[str, Any]:
        product: dict[str, Any] = (self.coordinator.data or {}).get(self._category, {}).get(self._name_key, {})
        return product

    @property
    def available(self) -> bool:
        # Unavailable, not "unknown", once the product has vanished from the operator's file.
        return super().available and bool(self._data())

    @property
    def native_value(self) -> float | None:
        rp, _ = current_rate(self._data(), dt_util.now())
        return round(rp / 100, 5) if rp is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        d = self._data()
        if not d:
            return {}
        _, level = current_rate(d, dt_util.now())
        attributes: dict[str, Any] = {
            "current_level": tariff_level_text(level, self._hass_ref),
            "base_price_chf_month": d.get("base_price_chf_month"),
            "customer_type": d.get("customer_type"),
            "valid_from": d.get("valid_from"),
            "valid_to": d.get("valid_to"),
            "schedule": d.get("schedule"),
        }
        if d.get("dynamic"):
            slots = d.get("slots") or []
            attributes["dynamic"] = True
            attributes["prices_until"] = slots[-1]["end"].isoformat() if slots else None
            if d.get("standard"):
                # Where the operator says what applies while its prices are
                # missing: the standard product in force right now, if any.
                standard = standard_in_force(d, dt_util.now())
                attributes["standard_tariff_in_force"] = standard["name"] if standard else None
        return attributes


class ElcomTariffLevelSensor(CoordinatorEntity[ElcomTariffCoordinator], SensorEntity):
    """High-tariff or low-tariff reference price of a tariff product:
    independent of the time of day, and for rates that change with the
    season the one of the current month."""

    _attr_has_entity_name = True
    _attr_native_unit_of_measurement = "CHF/kWh"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self, hass: HomeAssistant, coordinator: ElcomTariffCoordinator, entry: ConfigEntry,
        category: str, name: str, level_key: str, prefix: str, slug: str,
    ) -> None:
        super().__init__(coordinator)
        self._category = category
        self._name_key = name
        self._level_key = level_key
        suffix = "high" if level_key == "high_rp_kwh" else "low"
        self._attr_translation_key = f"tariff_rate_{suffix}"
        self._attr_translation_placeholders = {"product": name}
        self._attr_unique_id = f"{entry.entry_id}_{category}_{slug}_{suffix}"
        self._attr_device_info = device_info(hass, entry)
        self.entity_id = f"sensor.{prefix}_{category}_{slug}_{suffix}"

    def _data(self) -> dict[str, Any]:
        product: dict[str, Any] = (self.coordinator.data or {}).get(self._category, {}).get(self._name_key, {})
        return product

    @property
    def available(self) -> bool:
        return super().available and bool(self._data())

    @property
    def native_value(self) -> float | None:
        # For rates that change with the season: those of this month.
        rp = level_rate(self._data(), self._level_key, dt_util.now())
        return round(rp / 100, 5) if rp is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        d = self._data()
        if not d:
            return {}
        return {
            "customer_type": d.get("customer_type"),
            "valid_from": d.get("valid_from"),
            "valid_to": d.get("valid_to"),
        }


class ElcomBaseFeeSensor(CoordinatorEntity[ElcomTariffCoordinator], SensorEntity):
    """Fixed base fee of an energy or grid tariff product (CHF/month as a
    rule; the unit follows the operator's file). Created only for products
    whose base price is above zero. Only the products chosen at setup start
    enabled — an operator can publish dozens of products, and the base fee
    of a product you are not on is rarely of interest; the others can be
    enabled in their entity settings. The fee is not part of the per-kWh
    price sensors, which is why it is a separate entity."""

    _attr_has_entity_name = True

    def __init__(
        self, hass: HomeAssistant, coordinator: ElcomTariffCoordinator, entry: ConfigEntry,
        category: str, name: str, prefix: str, slug: str,
    ) -> None:
        super().__init__(coordinator)
        self._category = category
        self._name_key = name
        self._attr_translation_key = "base_fee"
        self._attr_translation_placeholders = {"product": name}
        selected = entry.data.get(CONF_ENERGY_PRODUCT if category == "energy" else CONF_GRID_PRODUCT)
        self._attr_entity_registry_enabled_default = not selected or name == selected
        self._attr_unique_id = f"{entry.entry_id}_{category}_{slug}_base_fee"
        self._attr_device_info = device_info(hass, entry)
        self.entity_id = f"sensor.{prefix}_{category}_{slug}_base_fee"

    def _data(self) -> dict[str, Any]:
        product: dict[str, Any] = (self.coordinator.data or {}).get(self._category, {}).get(self._name_key, {})
        return product

    @property
    def available(self) -> bool:
        return super().available and bool(self._data())

    @property
    def native_unit_of_measurement(self) -> str:
        return _fee_unit(self._data().get("base_price_unit"))

    @property
    def native_value(self) -> float | None:
        return self._data().get("base_price_chf_month")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        d = self._data()
        if not d:
            return {}
        return {
            "price_unit": d.get("base_price_unit"),
            "customer_type": d.get("customer_type"),
            "valid_from": d.get("valid_from"),
            "valid_to": d.get("valid_to"),
        }


def _diagnostic_filename(data: dict[str, Any]) -> str | None:
    tariff_url = data.get("tariff_url")
    return tariff_url.rsplit("/", 1)[-1] if tariff_url else None


def _diagnostic_host(data: dict[str, Any]) -> str | None:
    tariff_url = data.get("tariff_url")
    return urlsplit(tariff_url).netloc if tariff_url else None


def _diagnostic_path(data: dict[str, Any]) -> str | None:
    """Directory portion of the resolved URL, without the filename (which
    has its own sensor) — split out from the host so neither line runs too
    long to fit the diagnostics card."""
    tariff_url = data.get("tariff_url")
    if not tariff_url:
        return None
    path = urlsplit(tariff_url).path
    directory = path.rsplit("/", 1)[0] if "/" in path else ""
    return directory or "/"


def _diagnostic_tariff_year(data: dict[str, Any]) -> str | None:
    """The tariff data's own validity year (from its startDate), falling
    back to a year found in the file name only when the data carries no
    startDate. Operators commonly publish next year's tariffs months in
    advance, so a file dated e.g. August 2025 can (and often does) contain
    tariffs valid from 2026, not 2025 — which is why startDate wins."""
    valid_from = data.get("tariff_valid_from")
    match = _YEAR_RE.search(valid_from) if valid_from else None
    if match:
        return match.group(1)
    filename = _diagnostic_filename(data)
    match = _YEAR_RE.search(filename) if filename else None
    return match.group(1) if match else None


class ElcomPowerPriceSensor(ElcomBaseFeeSensor):
    """Power price of a tariff product: what the operator charges per kW of
    the highest power drawn in the billing period (CHF/kW/month as a rule;
    the unit follows the operator's file). Created only for products whose
    power price is above zero, and enabled like the base fee. It depends on
    the peak, not on the energy, so it is not part of the per-kWh price
    sensors. Where the operator has several rates, the state is the highest
    and the attribute `schedule` lists them."""

    def __init__(
        self, hass: HomeAssistant, coordinator: ElcomTariffCoordinator, entry: ConfigEntry,
        category: str, name: str, prefix: str, slug: str,
    ) -> None:
        super().__init__(hass, coordinator, entry, category, name, prefix, slug)
        self._attr_translation_key = "power_price"
        self._attr_unique_id = f"{entry.entry_id}_{category}_{slug}_power_price"
        self.entity_id = f"sensor.{prefix}_{category}_{slug}_power_price"

    @property
    def native_unit_of_measurement(self) -> str:
        raw = self._data().get("power_price_unit")
        if not raw:
            return "CHF/kW/month"
        return _POWER_UNITS.get(raw.strip().upper(), raw.strip())

    @property
    def native_value(self) -> float | None:
        return self._data().get("power_price_chf_kw")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        d = self._data()
        if not d:
            return {}
        return {
            "price_unit": d.get("power_price_unit"),
            "customer_type": d.get("customer_type"),
            "valid_from": d.get("valid_from"),
            "valid_to": d.get("valid_to"),
            **({"schedule": d["power_schedule"]} if d.get("power_schedule") else {}),
        }


class ElcomStorageRefundSensor(ElcomBaseFeeSensor):
    """Storage refund of a grid product: what the operator pays back of
    the grid price for each kWh a storage (a battery) returns to the grid,
    in CHF/kWh, before VAT and as the operator's file gives it. Created
    only for products with a refund above zero, and enabled like the base
    fee. It is paid on what is returned, so it is not part of the price
    sensors."""

    _attr_native_unit_of_measurement = "CHF/kWh"
    _attr_suggested_display_precision = 4

    def __init__(
        self, hass: HomeAssistant, coordinator: ElcomTariffCoordinator, entry: ConfigEntry,
        category: str, name: str, prefix: str, slug: str,
    ) -> None:
        super().__init__(hass, coordinator, entry, category, name, prefix, slug)
        self._attr_translation_key = "storage_refund"
        self._attr_unique_id = f"{entry.entry_id}_{category}_{slug}_storage_refund"
        self.entity_id = f"sensor.{prefix}_{category}_{slug}_storage_refund"

    @property
    def native_unit_of_measurement(self) -> str:
        return "CHF/kWh"

    @property
    def native_value(self) -> float | None:
        return self._data().get("storage_refund_chf_kwh")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        d = self._data()
        if not d:
            return {}
        return {
            "rp_kwh": round(d.get("storage_refund_chf_kwh", 0) * 100, 4),
            "customer_type": d.get("customer_type"),
            "valid_from": d.get("valid_from"),
            "valid_to": d.get("valid_to"),
        }


class _ElcomDiagnosticSensorBase(CoordinatorEntity[ElcomTariffCoordinator], SensorEntity):
    """Shared setup for the individual diagnostic sensors below — each shows
    exactly one piece of source info about the operator's tariff file as its
    own visible entity (rather than bundled as hidden attributes on a single
    sensor), so they show up as separate rows under the device's
    Diagnostics section."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self, hass: HomeAssistant, coordinator: ElcomTariffCoordinator, entry: ConfigEntry,
        prefix: str, id_suffix: str,
    ) -> None:
        super().__init__(coordinator)
        self._attr_translation_key = f"diagnostics_{id_suffix}"
        self._attr_unique_id = f"{entry.entry_id}_diagnostics_{id_suffix}"
        self._attr_device_info = device_info(hass, entry)
        self.entity_id = f"sensor.{prefix}_diagnostics_{id_suffix}"


class ElcomDiagnosticHostSensor(_ElcomDiagnosticSensorBase):
    """The host of the tariff-file URL actually being fetched (after
    resolving the operator's registered link, which may itself point at a
    landing page rather than the file directly). Split out from the path and
    filename, which have their own sensors, so no single value runs too long
    to fit the diagnostics card. The full URL is available as an attribute
    for copy-pasting."""


    def __init__(self, hass: HomeAssistant, coordinator: ElcomTariffCoordinator, entry: ConfigEntry, prefix: str) -> None:
        super().__init__(hass, coordinator, entry, prefix, "host")

    @property
    def native_value(self) -> str | None:
        return _diagnostic_host(self.coordinator.data or {})

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data or {}
        return {
            "tariff_file_url": data.get("tariff_url"),
            "registered_url": data.get("registered_url"),
        }


class ElcomDiagnosticPathSensor(_ElcomDiagnosticSensorBase):
    """Directory portion of the resolved tariff-file URL (without the
    filename, which has its own sensor). Disabled by default: the host
    sensor carries the full URL as an attribute."""

    _attr_entity_registry_enabled_default = False


    def __init__(self, hass: HomeAssistant, coordinator: ElcomTariffCoordinator, entry: ConfigEntry, prefix: str) -> None:
        super().__init__(hass, coordinator, entry, prefix, "path")

    @property
    def native_value(self) -> str | None:
        return _diagnostic_path(self.coordinator.data or {})


class ElcomDiagnosticFilenameSensor(_ElcomDiagnosticSensorBase):
    """The current tariff file's name, taken from the resolved URL.
    Disabled by default: the host sensor carries the full URL as an
    attribute."""

    _attr_entity_registry_enabled_default = False


    def __init__(self, hass: HomeAssistant, coordinator: ElcomTariffCoordinator, entry: ConfigEntry, prefix: str) -> None:
        super().__init__(hass, coordinator, entry, prefix, "filename")

    @property
    def native_value(self) -> str | None:
        return _diagnostic_filename(self.coordinator.data or {})


class ElcomDiagnosticYearSensor(_ElcomDiagnosticSensorBase):
    """The tariff data's own validity year — from the electricity tariffs'
    startDate, not any date that might appear in the file name (operators
    commonly publish next year's tariffs months in advance, so those can
    disagree). Falls back to a year found in the filename only if the data
    itself has no startDate."""


    def __init__(self, hass: HomeAssistant, coordinator: ElcomTariffCoordinator, entry: ConfigEntry, prefix: str) -> None:
        super().__init__(hass, coordinator, entry, prefix, "year")

    @property
    def native_value(self) -> str | None:
        return _diagnostic_tariff_year(self.coordinator.data or {})

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data or {}
        valid_to = data.get("tariff_valid_to")
        return {"valid_to": valid_to} if valid_to else {}


class ElcomDiagnosticLastCheckedSensor(_ElcomDiagnosticSensorBase):
    """When the tariff file was last successfully fetched and parsed."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, hass: HomeAssistant, coordinator: ElcomTariffCoordinator, entry: ConfigEntry, prefix: str) -> None:
        super().__init__(hass, coordinator, entry, prefix, "last_checked")

    @property
    def native_value(self) -> datetime | None:
        last_checked = (self.coordinator.data or {}).get("last_checked")
        return dt_util.parse_datetime(last_checked) if last_checked else None


class ElcomTariffStatusSensor(CoordinatorEntity[ElcomTariffCoordinator], SensorEntity):
    """Shows whether the configured customer tariff is currently on high or
    low tariff — resolved against the clock on every read."""

    _attr_has_entity_name = True

    def __init__(
        self, hass: HomeAssistant, coordinator: ElcomTariffCoordinator, entry: ConfigEntry, prefix: str
    ) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._hass_ref = hass
        self._attr_translation_key = "tariff_level"
        self._attr_unique_id = f"{entry.entry_id}_tariff_status"
        self._attr_device_info = device_info(hass, entry)
        self.entity_id = f"sensor.{prefix}_tariff_level"

    def _energy(self) -> dict[str, Any]:
        data = self.coordinator.data or {}
        product: dict[str, Any] = data.get("energy", {}).get(self._entry.data[CONF_ENERGY_PRODUCT], {})
        return product

    @property
    def available(self) -> bool:
        return super().available and bool(self._energy())

    @property
    def native_value(self) -> str | None:
        grid = (self.coordinator.data or {}).get("grid", {}).get(self._entry.data.get(CONF_GRID_PRODUCT)) or {}
        return tariff_level_text(level_in_force(self._energy(), grid, dt_util.now()), self._hass_ref)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        d = self._energy()
        if not d:
            return {}
        return {
            "energy_product": self._entry.data[CONF_ENERGY_PRODUCT],
            "schedule": d.get("schedule"),
            **localized(level_change_attributes(*(entry_level_at(self.coordinator, self._entry) or (level_at(d), [d])), dt_util.now()), self._hass_ref),
        }


class ElcomMeteringSensor(CoordinatorEntity[ElcomTariffCoordinator], SensorEntity):
    """Fixed metering fee (CHF/month as a rule; the unit follows the operator's file)."""

    _attr_has_entity_name = True

    def __init__(
        self, hass: HomeAssistant, coordinator: ElcomTariffCoordinator, entry: ConfigEntry,
        name: str, prefix: str, slug: str,
    ) -> None:
        super().__init__(coordinator)
        self._name_key = name
        self._attr_translation_key = "metering_fee"
        self._attr_translation_placeholders = {"product": name}
        self._attr_unique_id = f"{entry.entry_id}_metering_{slug}"
        self._attr_device_info = device_info(hass, entry)
        self.entity_id = f"sensor.{prefix}_metering_{slug}"

    def _data(self) -> dict[str, Any]:
        product: dict[str, Any] = (self.coordinator.data or {}).get("metering", {}).get(self._name_key, {})
        return product

    @property
    def available(self) -> bool:
        return super().available and bool(self._data())

    @property
    def native_unit_of_measurement(self) -> str:
        return _fee_unit(self._data().get("unit"))

    @property
    def native_value(self) -> float | None:
        return self._data().get("price_chf")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        d = self._data()
        if not d:
            return {}
        return {
            "customer_type": d.get("customer_type"),
            "valid_from": d.get("valid_from"),
            "valid_to": d.get("valid_to"),
        }


class ElcomMunicipalityLevySensor(CoordinatorEntity[ElcomTariffCoordinator], SensorEntity):
    """Municipality levy (Rp/kWh) for a single municipality served by the operator."""

    _attr_has_entity_name = True
    _attr_native_unit_of_measurement = "Rp/kWh"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self, hass: HomeAssistant, coordinator: ElcomTariffCoordinator, entry: ConfigEntry,
        name: str, prefix: str, slug: str,
    ) -> None:
        super().__init__(coordinator)
        self._name_key = name
        self._attr_translation_key = "municipality_levy"
        self._attr_translation_placeholders = {"municipality": name}
        # An operator can serve hundreds of municipalities; only the one the
        # entry was set up for starts enabled (all of them without a choice).
        selected = entry.data.get(CONF_MUNICIPALITY)
        self._attr_entity_registry_enabled_default = not selected or name == selected
        self._attr_unique_id = f"{entry.entry_id}_municipality_{slug}"
        self._attr_device_info = device_info(hass, entry)
        self.entity_id = f"sensor.{prefix}_municipality_levy_{slug}"

    def _data(self) -> dict[str, Any]:
        product: dict[str, Any] = (self.coordinator.data or {}).get("municipalities", {}).get(self._name_key, {})
        return product

    @property
    def available(self) -> bool:
        return super().available and bool(self._data())

    @property
    def native_value(self) -> float | None:
        return self._data().get("rp_kwh")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        d = self._data()
        if not d:
            return {}
        return {
            "base_price_chf_month": d.get("base_price_chf"),
            "valid_from": d.get("valid_from"),
            "valid_to": d.get("valid_to"),
            "comment": d.get("comment"),
            # Which record of the file this is, how it was found and,
            # where the file has several for the municipality, all of them.
            **levy_attributes(d),
        }


class ElcomCantonalLevySensor(CoordinatorEntity[ElcomTariffCoordinator], SensorEntity):
    """One entry of the operator file's `cantonalTaxes` section: its rate
    in force (Rp/kWh — Geneva's PCP has a high and a low rate), with the
    canton, the operator's label and whether this entry adds it to the
    combined price (chosen at setup / in the Configure dialog) and with or
    without VAT. Shown for every entry so the choice can be checked
    against a bill; only the chosen ones, or all of them when the file
    has a handful, start enabled."""

    _attr_has_entity_name = True
    _attr_native_unit_of_measurement = "Rp/kWh"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self, hass: HomeAssistant, coordinator: ElcomTariffCoordinator, entry: ConfigEntry,
        name: str, prefix: str, slug: str,
    ) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._name_key = name
        self._attr_translation_key = "cantonal_levy"
        self._attr_translation_placeholders = {"levy": name}
        chosen = entry.data.get(CONF_CANTONAL_LEVIES) or []
        count = len((coordinator.data or {}).get("cantonal", {}))
        self._attr_entity_registry_enabled_default = name in chosen or count <= 4
        self._attr_unique_id = f"{entry.entry_id}_cantonal_{slug}"
        self._attr_device_info = device_info(hass, entry)
        self.entity_id = f"sensor.{prefix}_cantonal_levy_{slug}"

    def _data(self) -> dict[str, Any]:
        product: dict[str, Any] = (self.coordinator.data or {}).get("cantonal", {}).get(self._name_key, {})
        return product

    @property
    def available(self) -> bool:
        return super().available and bool(self._data())

    @property
    def native_value(self) -> float | None:
        d = self._data()
        if not d:
            return None
        rp, _level = current_rate(d, dt_util.now())
        return rp

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        d = self._data()
        if not d:
            return {}
        return {
            "canton": d.get("canton"),
            "comment": d.get("comment"),
            "tariff_name": d.get("tariff_name"),
            "high_rp_kwh": d.get("high_rp_kwh"),
            "low_rp_kwh": d.get("low_rp_kwh"),
            "base_price": d.get("base_price_chf_month"),
            "base_price_unit": d.get("base_price_unit"),
            "schedule": d.get("schedule"),
            "valid_from": d.get("valid_from"),
            "valid_to": d.get("valid_to"),
            "included_in_price": self._name_key in (self._entry.data.get(CONF_CANTONAL_LEVIES) or []),
            "vat_exempt": self._name_key in (self._entry.data.get(CONF_CANTONAL_LEVIES_VAT_EXEMPT) or []),
        }


def _calculation_attributes(
    hass: HomeAssistant, levies: Levies, b: dict[str, Any], *, energy_product: str, grid_product: str, municipality: str
) -> dict[str, Any]:
    """The `calculation` text and the per-component attributes shared by
    the combined-price sensors, from a `Levies.breakdown()`. The cantonal
    and VAT-exempt parts appear in the text only when they are non-zero,
    so an entry without them reads exactly as before."""
    cantonal_part = t("calculation_cantonal_part", hass, cantonal_rp=b["cantonal_rp"]) if b["cantonal_rp"] else ""
    exempt_total = b["municipality_exempt_rp"] + b["cantonal_exempt_rp"] + b["exempt_rp"]
    exempt_part = (
        t("calculation_exempt_part", hass, taxed_rp=b["taxed_rp"], exempt_rp=exempt_total) if exempt_total else ""
    )
    calculation = t(
        "calculation_formula",
        hass,
        **b,
        cantonal_part=cantonal_part,
        exempt_part=exempt_part,
        energy_product=energy_product,
        grid_product=grid_product,
        municipality=municipality or t("no_municipality", hass),
    )
    return {
        "calculation": calculation,
        "energy_rp_kwh": b["energy_rp"],
        "grid_rp_kwh": b["grid_rp"],
        "municipality_rp_kwh": b["municipality_total_rp"],
        "cantonal_levies_rp_kwh": b["cantonal_rp"],
        "cantonal_levies_vat_exempt_rp_kwh": b["cantonal_exempt_rp"],
        **levies.attributes(),
        "municipality": municipality,
        "energy_product": energy_product,
        "grid_product": grid_product,
    }


def _standard_attributes(components: dict[str, Any], now: datetime) -> dict[str, Any]:
    """`standard_tariff_in_force` for the combined price of an entry on a
    dynamic product whose operator says what applies while its prices are
    missing: the names of the standard products the price is worked out
    with right now (empty while the published prices are used). Nothing
    for every other entry."""
    products = [components["energy"], components["grid"]]
    if not any(product.get("standard") for product in products):
        return {}
    in_force = [standard_in_force(product, now) for product in products]
    return {"standard_tariff_in_force": [standard["name"] for standard in in_force if standard]}


def _calculation_components(coordinator: ElcomTariffCoordinator, entry: ConfigEntry) -> dict[str, Any] | None:
    data = coordinator.data or {}
    municipality = entry.data.get(CONF_MUNICIPALITY, "")
    energy = data.get("energy", {}).get(entry.data[CONF_ENERGY_PRODUCT])
    grid = data.get("grid", {}).get(entry.data[CONF_GRID_PRODUCT])
    # None when the chosen municipality vanished from the file: unavailable,
    # not a price without its levy. A file without a municipality section
    # gives the levy it publishes as a product, or none.
    municipality_data = levy_of_entry(data, municipality)
    if not energy or not grid or not municipality_data:
        return None
    return {
        "energy": energy,
        "grid": grid,
        "municipality": municipality_data,
        "municipal_rate": municipal_rate(data, municipality),
    }


class ElcomPriceCurrentSensor(CoordinatorEntity[ElcomTariffCoordinator], SensorEntity):
    """Combined current electricity price for the configured municipality +
    customer tariff, including the levies and VAT (see levies.py). The
    energy and grid rates are the ones active right now (resolved on every
    read)."""

    _attr_has_entity_name = True
    _attr_native_unit_of_measurement = "CHF/kWh"
    _attr_state_class = SensorStateClass.MEASUREMENT
    # The price curve is for charts and automations reading the entity as
    # it is now; written to the database with every state it would only
    # grow it (a dynamic price changes 96 times a day).
    _unrecorded_attributes = frozenset({"raw_today", "raw_tomorrow"})

    def __init__(
        self, hass: HomeAssistant, coordinator: ElcomTariffCoordinator, entry: ConfigEntry, prefix: str
    ) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._hass_ref = hass
        self._attr_translation_key = "price_current"
        self._attr_unique_id = f"{entry.entry_id}_price_current"
        self._attr_device_info = device_info(hass, entry)
        self.entity_id = f"sensor.{prefix}_price_current"

    def _levies(self) -> Levies:
        return entry_levies(self._entry, self.coordinator.data)

    def _components(self) -> dict[str, Any] | None:
        return _calculation_components(self.coordinator, self._entry)

    @property
    def available(self) -> bool:
        # The configured product or municipality vanished from the file: unavailable, not a stale price.
        return super().available and self._components() is not None

    @property
    def native_value(self) -> float | None:
        c = self._components()
        if not c:
            return None
        now = dt_util.now()
        energy_rp, grid_rp = current_rate(c["energy"], now)[0], current_rate(c["grid"], now)[0]
        if energy_rp is None or grid_rp is None:
            # A dynamic product without a published price for this moment.
            return None
        return self._levies().total_chf(energy_rp, grid_rp, c["municipality"]["rp_kwh"] or 0, when=now)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        c = self._components()
        if not c:
            return {}
        now = dt_util.now()
        levies = self._levies()
        energy_rp_now = current_rate(c["energy"], now)[0]
        grid_rp_now = current_rate(c["grid"], now)[0]
        municipality_rp = c["municipality"]["rp_kwh"] or 0
        if energy_rp_now is None or grid_rp_now is None:
            # No price for this moment: nothing to break down, but the
            # curve of what is published stays.
            return localized(
                schedule_attributes(
                    combined_price_at(c["energy"], c["grid"], c["municipal_rate"], levies),
                    [c["energy"], c["grid"]],
                    now,
                ),
                self._hass_ref,
            )
        breakdown = levies.breakdown(energy_rp_now, grid_rp_now, municipality_rp, when=now)
        return {
            **_calculation_attributes(
                self._hass_ref,
                levies,
                breakdown,
                energy_product=self._entry.data[CONF_ENERGY_PRODUCT],
                grid_product=self._entry.data[CONF_GRID_PRODUCT],
                municipality=self._entry.data.get(CONF_MUNICIPALITY) or c["municipality"].get("product_name", ""),
            ),
            "tariff_level": tariff_level_text(level_in_force(c["energy"], c["grid"], now), self._hass_ref),
            # None for entries created before 1.5.0 (the choice did not exist yet).
            "grid_includes_national_levies": self._entry.data.get(CONF_GRID_INCLUDES_LEVIES),
            **_standard_attributes(c, now),
            **localized(
                schedule_attributes(
                    combined_price_at(c["energy"], c["grid"], c["municipal_rate"], levies),
                    [c["energy"], c["grid"]],
                    now,
                ),
                self._hass_ref,
            ),
        }


class ElcomPriceLevelSensor(CoordinatorEntity[ElcomTariffCoordinator], SensorEntity):
    """Combined high-tariff or low-tariff reference price: independent of
    the time of day, and for rates that change with the season the one of
    the current month."""

    _attr_has_entity_name = True
    _attr_native_unit_of_measurement = "CHF/kWh"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self, hass: HomeAssistant, coordinator: ElcomTariffCoordinator, entry: ConfigEntry, level: str, prefix: str
    ) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._hass_ref = hass
        self._level = level
        self._attr_translation_key = f"price_{level}"
        self._attr_unique_id = f"{entry.entry_id}_price_{level}"
        self._attr_device_info = device_info(hass, entry)
        self.entity_id = f"sensor.{prefix}_price_{level}"

    def _levies(self) -> Levies:
        return entry_levies(self._entry, self.coordinator.data)

    def _components(self) -> dict[str, Any] | None:
        return _calculation_components(self.coordinator, self._entry)

    def _key(self) -> str:
        return "high_rp_kwh" if self._level == "high" else "low_rp_kwh"

    def _rates(self, c: dict[str, Any]) -> tuple[float, float] | None:
        """The energy and the grid rate of this level. A product with one
        rate has that rate at both levels (high and low tariff for energy
        with one grid price is a common pair). None when neither product
        has two rates, and for a dynamic product, which has no fixed ones."""
        energy, grid = c["energy"], c["grid"]
        if energy.get("dynamic") or grid.get("dynamic"):
            return None
        if energy.get(self._key()) is None and grid.get(self._key()) is None:
            return None
        return _level_rp(energy, self._key()), _level_rp(grid, self._key())

    @property
    def available(self) -> bool:
        return super().available and self._components() is not None

    @property
    def native_value(self) -> float | None:
        c = self._components()
        rates = self._rates(c) if c else None
        if not c or rates is None:
            return None
        energy_rp, grid_rp = rates
        return self._levies().total_chf(energy_rp, grid_rp, c["municipality"]["rp_kwh"] or 0, level_key=self._key())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        c = self._components()
        rates = self._rates(c) if c else None
        if not c or rates is None:
            return {}
        energy_rp, grid_rp = rates
        levies = self._levies()
        breakdown = levies.breakdown(energy_rp, grid_rp, c["municipality"]["rp_kwh"] or 0, level_key=self._key())
        return _calculation_attributes(
            self._hass_ref,
            levies,
            breakdown,
            energy_product=self._entry.data[CONF_ENERGY_PRODUCT],
            grid_product=self._entry.data[CONF_GRID_PRODUCT],
            municipality=self._entry.data.get(CONF_MUNICIPALITY) or c["municipality"].get("product_name", ""),
        )


class ElcomPriceExtremeSensor(CoordinatorEntity[ElcomTariffCoordinator], SensorEntity):
    """When today's combined price is lowest (or highest): the start of
    that stretch as a moment in time, so that it can be the `at:` of a
    time trigger. Only for an entry on a dynamic product; its end and the
    price are attributes. Follows the prices as far as they are published
    and moves on to the next day at midnight."""

    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(
        self, hass: HomeAssistant, coordinator: ElcomTariffCoordinator, entry: ConfigEntry, prefix: str, lowest: bool
    ) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._lowest = lowest
        key = "price_lowest_start" if lowest else "price_highest_start"
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = device_info(hass, entry)
        self.entity_id = f"sensor.{prefix}_{key}"

    def _extreme(self) -> dict[str, Any] | None:
        c = _calculation_components(self.coordinator, self._entry)
        if not c:
            return None
        levies = entry_levies(self._entry, self.coordinator.data)
        price_at = combined_price_at(c["energy"], c["grid"], c["municipal_rate"], levies)
        return extreme_of_day(price_at, dt_util.now(), self._lowest)

    @property
    def available(self) -> bool:
        return super().available and _calculation_components(self.coordinator, self._entry) is not None

    @property
    def native_value(self) -> datetime | None:
        extreme = self._extreme()
        return extreme["start"] if extreme else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        extreme = self._extreme()
        if not extreme:
            return {}
        return {"end": extreme["end"].isoformat(), "price": extreme["value"]}


class ElcomNextPeriodPriceSensor(CoordinatorEntity[ElcomTariffCoordinator], SensorEntity):
    """Preview of the combined price under the operator's NEXT tariff
    period (next year's tariffs, which operators publish months ahead):
    the same formula as the current price sensor, evaluated with the
    upcoming set at this very moment, so the two are directly comparable.
    Attributes carry the fixed high/low prices of both periods and the
    change in percent. Without a value ("unknown") while the operator has
    published no upcoming set or the configured products are not in it:
    that is the normal state for most of the year, not a fault."""

    _attr_has_entity_name = True
    _attr_native_unit_of_measurement = "CHF/kWh"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self, hass: HomeAssistant, coordinator: ElcomTariffCoordinator, entry: ConfigEntry, prefix: str
    ) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._hass_ref = hass
        self._attr_translation_key = "price_next_period"
        self._attr_unique_id = f"{entry.entry_id}_price_next_period"
        self._attr_device_info = device_info(hass, entry)
        self.entity_id = f"sensor.{prefix}_price_next_period"

    def _components(self) -> dict[str, Any] | None:
        """Next period's energy/grid product and municipal levy (next
        period's own levy when it publishes one, else today's), and the
        levies with the next period's cantonal section (today's when the
        upcoming set has none)."""
        data = self.coordinator.data or {}
        upcoming = data.get("next_period")
        if not upcoming:
            return None
        energy = upcoming.get("energy", {}).get(self._entry.data.get(CONF_ENERGY_PRODUCT))
        grid = upcoming.get("grid", {}).get(self._entry.data.get(CONF_GRID_PRODUCT))
        if not energy or not grid:
            return None
        if energy.get("dynamic") or grid.get("dynamic"):
            # Next year's dynamic prices are published a day ahead like
            # this year's: there is nothing to preview.
            return None
        municipality = self._entry.data.get(CONF_MUNICIPALITY, "")
        levy = levy_of_entry(upcoming, municipality, data)
        if levy is None:
            return None
        cantonal_source = upcoming if upcoming.get("cantonal") else data
        return {
            "energy": energy,
            "grid": grid,
            "municipality_rp": levy.get("rp_kwh") or 0.0,
            "valid_from": upcoming["valid_from"],
            "levies": entry_levies(self._entry, data, cantonal_source, date.fromisoformat(upcoming["valid_from"])),
        }

    @property
    def available(self) -> bool:
        # Unavailable with the current price (a chosen product or the
        # municipality is gone from the file); nothing to preview yet is
        # "unknown".
        return super().available and (
            self._components() is not None or _calculation_components(self.coordinator, self._entry) is not None
        )

    @property
    def native_value(self) -> float | None:
        c = self._components()
        if not c:
            return None
        now = dt_util.now()
        levies: Levies = c["levies"]
        return levies.total_chf(
            current_rate(c["energy"], now)[0] or 0, current_rate(c["grid"], now)[0] or 0, c["municipality_rp"], when=now
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        c = self._components()
        if not c:
            return {}
        current = _calculation_components(self.coordinator, self._entry)
        current_levies = entry_levies(self._entry, self.coordinator.data)
        attrs: dict[str, Any] = {
            "valid_from": c["valid_from"],
            "energy_product": self._entry.data.get(CONF_ENERGY_PRODUCT),
            "grid_product": self._entry.data.get(CONF_GRID_PRODUCT),
            "municipality": self._entry.data.get(CONF_MUNICIPALITY, ""),
            "energy_rp_kwh_high": _level_rp(c["energy"], "high_rp_kwh"),
            "energy_rp_kwh_low": _level_rp(c["energy"], "low_rp_kwh"),
            "grid_rp_kwh_high": _level_rp(c["grid"], "high_rp_kwh"),
            "grid_rp_kwh_low": _level_rp(c["grid"], "low_rp_kwh"),
            "municipality_rp_kwh": c["municipality_rp"],
        }
        for level in ("high", "low"):
            key = f"{level}_rp_kwh"
            new = c["levies"].total_chf(
                _level_rp(c["energy"], key), _level_rp(c["grid"], key), c["municipality_rp"], level_key=key
            )
            attrs[f"price_{level}"] = new
            if current:
                old = current_levies.total_chf(
                    _level_rp(current["energy"], key),
                    _level_rp(current["grid"], key),
                    current["municipality"]["rp_kwh"] or 0,
                    level_key=key,
                )
                attrs[f"current_price_{level}"] = old
                attrs[f"change_{level}_percent"] = round((new - old) / old * 100, 1) if old else None
        return attrs


def _manual_entities(
    hass: HomeAssistant, coordinator: ElcomTariffCoordinator, entry: ConfigEntry, prefix: str
) -> list[SensorEntity]:
    """Entities for a manually-entered tariff (no operator tariff file could be resolved)."""
    data = coordinator.data or {}
    entities: list[SensorEntity] = [ElcomManualPriceCurrentSensor(hass, coordinator, entry, prefix)]
    if data.get("low_rp_kwh") is not None:
        entities.append(ElcomManualTariffLevelSensor(hass, coordinator, entry, prefix))
        entities.append(ElcomManualPriceLevelSensor(hass, coordinator, entry, "high", prefix))
        entities.append(ElcomManualPriceLevelSensor(hass, coordinator, entry, "low", prefix))
    if data.get("grid_fee_chf_month") is not None:
        entities.append(ElcomManualGridFeeSensor(hass, coordinator, entry, prefix))
    return entities


class ElcomManualTariffLevelSensor(CoordinatorEntity[ElcomTariffCoordinator], SensorEntity):
    """Shows whether the manually entered tariff is currently on high or low
    tariff — resolved against the clock on every read."""

    _attr_has_entity_name = True

    def __init__(
        self, hass: HomeAssistant, coordinator: ElcomTariffCoordinator, entry: ConfigEntry, prefix: str
    ) -> None:
        super().__init__(coordinator)
        self._hass_ref = hass
        self._attr_translation_key = "tariff_level"
        self._attr_unique_id = f"{entry.entry_id}_tariff_status"
        self._attr_device_info = device_info(hass, entry)
        self.entity_id = f"sensor.{prefix}_tariff_level"

    @property
    def native_value(self) -> str | None:
        _, level = current_rate(self.coordinator.data or {}, dt_util.now())
        return tariff_level_text(level, self._hass_ref)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        d = self.coordinator.data or {}
        if not d:
            return {}
        return {
            "schedule": d.get("schedule"),
            **localized(level_change_attributes(level_at(d), [d], dt_util.now()), self._hass_ref),
        }


class ElcomManualPriceCurrentSensor(CoordinatorEntity[ElcomTariffCoordinator], SensorEntity):
    """Combined current price for a manually entered tariff, including
    national levies and VAT."""

    _attr_has_entity_name = True
    _attr_native_unit_of_measurement = "CHF/kWh"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self, hass: HomeAssistant, coordinator: ElcomTariffCoordinator, entry: ConfigEntry, prefix: str
    ) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._hass_ref = hass
        self._attr_translation_key = "price_current"
        self._attr_unique_id = f"{entry.entry_id}_price_current"
        self._attr_device_info = device_info(hass, entry)
        self.entity_id = f"sensor.{prefix}_price_current"

    def _levies(self) -> Levies:
        return entry_levies(self._entry, self.coordinator.data)

    @property
    def native_value(self) -> float | None:
        rp, _ = current_rate(self.coordinator.data or {}, dt_util.now())
        if rp is None:
            return None
        return self._levies().total_chf(rp, 0.0)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        now = dt_util.now()
        rp, level = current_rate(self.coordinator.data or {}, now)
        if rp is None:
            return {}
        levies = self._levies()
        b = levies.breakdown(rp, 0.0)
        exempt_part = t("calculation_exempt_part", self._hass_ref, taxed_rp=b["taxed_rp"], exempt_rp=b["exempt_rp"]) if b["exempt_rp"] else ""
        calculation = t("calculation_formula_manual", self._hass_ref, tariff_rp=rp, exempt_part=exempt_part, **b)
        data = self.coordinator.data or {}
        return {
            "calculation": calculation,
            "tariff_level": tariff_level_text(level, self._hass_ref),
            "tariff_rp_kwh": rp,
            **levies.attributes(),
            **localized(schedule_attributes(manual_price_at(data, levies), [data], now), self._hass_ref),
        }


class ElcomManualPriceLevelSensor(CoordinatorEntity[ElcomTariffCoordinator], SensorEntity):
    """Combined fixed high-tariff or low-tariff reference price for a
    manually entered tariff (same formula, fixed rate instead of current)."""

    _attr_has_entity_name = True
    _attr_native_unit_of_measurement = "CHF/kWh"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self, hass: HomeAssistant, coordinator: ElcomTariffCoordinator, entry: ConfigEntry, level: str, prefix: str
    ) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._level = level
        self._attr_translation_key = f"price_{level}"
        self._attr_unique_id = f"{entry.entry_id}_price_{level}"
        self._attr_device_info = device_info(hass, entry)
        self.entity_id = f"sensor.{prefix}_price_{level}"

    @property
    def native_value(self) -> float | None:
        key = "high_rp_kwh" if self._level == "high" else "low_rp_kwh"
        rp = (self.coordinator.data or {}).get(key)
        if rp is None:
            return None
        return entry_levies(self._entry, self.coordinator.data).total_chf(rp, 0.0)


class ElcomManualGridFeeSensor(CoordinatorEntity[ElcomTariffCoordinator], SensorEntity):
    """Manually entered monthly grid/metering fee."""

    _attr_has_entity_name = True
    _attr_native_unit_of_measurement = "CHF/month"

    def __init__(
        self, hass: HomeAssistant, coordinator: ElcomTariffCoordinator, entry: ConfigEntry, prefix: str
    ) -> None:
        super().__init__(coordinator)
        self._attr_translation_key = "manual_base_fee"
        self._attr_unique_id = f"{entry.entry_id}_grid_fee"
        self._attr_device_info = device_info(hass, entry)
        self.entity_id = f"sensor.{prefix}_base_fee"

    @property
    def native_value(self) -> float | None:
        return (self.coordinator.data or {}).get("grid_fee_chf_month")
