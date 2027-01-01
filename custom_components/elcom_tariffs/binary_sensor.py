"""High-tariff binary sensor: on while the configured energy tariff is on
its high rate. The tariff-level sensor shows the same thing as text; a
binary sensor is the handier form for automation conditions and
dashboard conditional cards. Only created for tariffs that actually have
more than one level."""
from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import CONF_ENERGY_PRODUCT, CONF_MANUAL_HIGH_RP, DOMAIN
from .coordinator import ElcomTariffCoordinator, current_rate
from .device import device_info, entity_id_prefix
from .price_schedule import level_at, level_change_attributes, localized

# Read from the coordinator; nothing is requested per entity.
PARALLEL_UPDATES = 0


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator: ElcomTariffCoordinator = entry.runtime_data
    prefix = entity_id_prefix(entry)
    data = coordinator.data or {}
    if CONF_MANUAL_HIGH_RP in entry.data:
        if data.get("low_rp_kwh") is not None:
            async_add_entities([ElcomHighTariffBinarySensor(hass, coordinator, entry, prefix, None)])
        return
    product = entry.data.get(CONF_ENERGY_PRODUCT)
    if not product:
        return
    if (now := data.get("energy", {}).get(product)) and not _has_levels(now):
        # One rate now: the sensor of the years with two would stay
        # unavailable for good.
        registry = er.async_get(hass)
        if entity_id := registry.async_get_entity_id("binary_sensor", DOMAIN, f"{entry.entry_id}_high_tariff"):
            registry.async_remove(entity_id)
    added = False

    @callback
    def _async_follow_tariff() -> None:
        """The tariff may get its second rate with a new year: the sensor
        is added then, without a reload."""
        nonlocal added
        if not added and _has_levels((coordinator.data or {}).get("energy", {}).get(product) or {}):
            added = True
            async_add_entities([ElcomHighTariffBinarySensor(hass, coordinator, entry, prefix, product)])

    _async_follow_tariff()
    entry.async_on_unload(coordinator.async_add_listener(_async_follow_tariff))


def _has_levels(product: dict[str, Any]) -> bool:
    return product.get("high_rp_kwh") is not None and product.get("low_rp_kwh") is not None


class ElcomHighTariffBinarySensor(CoordinatorEntity[ElcomTariffCoordinator], BinarySensorEntity):
    """On while the energy tariff (the configured product, or the manually
    entered rates) is on its high rate — resolved against the clock on
    every read, refreshed at every window boundary like the sensors."""

    _attr_has_entity_name = True
    _attr_translation_key = "high_tariff"

    def __init__(
        self,
        hass: HomeAssistant,
        coordinator: ElcomTariffCoordinator,
        entry: ConfigEntry,
        prefix: str,
        product: str | None,
    ) -> None:
        super().__init__(coordinator)
        self._hass_ref = hass
        self._product = product
        self._attr_unique_id = f"{entry.entry_id}_high_tariff"
        self._attr_device_info = device_info(hass, entry)
        self.entity_id = f"binary_sensor.{prefix}_high_tariff"

    def _data(self) -> dict[str, Any]:
        data = self.coordinator.data or {}
        if self._product is None:
            return data
        product: dict[str, Any] = data.get("energy", {}).get(self._product, {})
        return product

    @property
    def available(self) -> bool:
        # Not while the tariff has one rate (it may lose the second with
        # a new year): "off" would say low tariff.
        return super().available and _has_levels(self._data())

    @property
    def is_on(self) -> bool | None:
        _, level = current_rate(self._data(), dt_util.now())
        return None if level is None else level == "high"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        d = self._data()
        if not d:
            return {}
        return localized(level_change_attributes(level_at(d), [d], dt_util.now()), self._hass_ref)
