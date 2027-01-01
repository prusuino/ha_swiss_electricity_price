"""High-tariff binary sensor: on while the configured tariff is on its
high rate (the energy product's, or the grid product's where energy has
one rate). The tariff-level sensor shows the same thing as text; a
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
from .coordinator import ElcomTariffCoordinator
from .device import device_info, entity_id_prefix
from .price_schedule import entry_has_levels, entry_level_at, level_change_attributes, localized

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
    if data.get("energy", {}).get(product) and not entry_has_levels(coordinator, entry):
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
        if not added and entry_has_levels(coordinator, entry):
            added = True
            async_add_entities([ElcomHighTariffBinarySensor(hass, coordinator, entry, prefix, product)])

    _async_follow_tariff()
    entry.async_on_unload(coordinator.async_add_listener(_async_follow_tariff))


class ElcomHighTariffBinarySensor(CoordinatorEntity[ElcomTariffCoordinator], BinarySensorEntity):
    """On while the tariff (the configured products, or the manually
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
        self._entry = entry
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
        return super().available and bool(self._data()) and entry_has_levels(self.coordinator, self._entry)

    @property
    def is_on(self) -> bool | None:
        level = entry_level_at(self.coordinator, self._entry)
        key = level[0](dt_util.now()) if level else None
        # A season with one rate is neither high nor low tariff.
        return None if key in (None, "flat") else key == "high"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        level = entry_level_at(self.coordinator, self._entry)
        if not level:
            return {}
        return localized(level_change_attributes(*level, dt_util.now()), self._hass_ref)
