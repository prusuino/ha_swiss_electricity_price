"""Directly adjustable values: national electricity levies, VAT rate and
the levy amount exempt from VAT."""
from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    CONF_ENERGY_PRODUCT,
    CONF_GRID_PRODUCT,
    CONF_MANUAL_HIGH_RP,
    CONF_NATIONAL_LEVIES_RP,
    CONF_MUNICIPAL_LEVY_VAT_EXEMPT_RP,
    CONF_VAT_EXEMPT_LEVIES_RP,
    CONF_VAT_PERCENT,
    DEFAULT_NATIONAL_LEVIES_RP,
    DEFAULT_MUNICIPAL_LEVY_VAT_EXEMPT_RP,
    DEFAULT_VAT_EXEMPT_LEVIES_RP,
    DEFAULT_VAT_PERCENT,
)
from .device import device_info, entity_id_prefix

# One change at a time.
PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    # The municipality may be empty (a file without a municipality section,
    # or a municipality that is not listed): the price is there all the same.
    has_location = entry.data.get(CONF_ENERGY_PRODUCT) and entry.data.get(CONF_GRID_PRODUCT)
    is_manual = CONF_MANUAL_HIGH_RP in entry.data
    if has_location or is_manual:
        prefix = entity_id_prefix(entry)
        numbers: list[NumberEntity] = [
            NationalLeviesNumber(hass, entry, prefix),
            VatNumber(hass, entry, prefix),
            VatExemptLeviesNumber(hass, entry, prefix),
        ]
        if has_location:
            # a manually entered tariff has no municipal levy to split; an
            # entry without a municipality may have one published as a product
            numbers.append(MunicipalLevyVatExemptNumber(hass, entry, prefix))
        async_add_entities(numbers)


class _OptionNumber(NumberEntity):
    """Base class: reads/writes a config entry option value. Pushed rather
    than polled: the state is rewritten right after a write here and
    whenever the entry is updated elsewhere (the options dialog)."""

    _attr_has_entity_name = True
    _attr_mode = NumberMode.BOX
    _attr_should_poll = False

    _option_key: str
    _default: float

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self._entry = entry
        self._attr_device_info = device_info(hass, entry)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._entry.add_update_listener(self._async_entry_updated))

    async def _async_entry_updated(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.async_write_ha_state()

    @property
    def native_value(self) -> float:
        value: float = self._entry.options.get(self._option_key, self._default)
        return value

    async def async_set_native_value(self, value: float) -> None:
        new_options = {**self._entry.options, self._option_key: value}
        self.hass.config_entries.async_update_entry(self._entry, options=new_options)
        self.async_write_ha_state()


class NationalLeviesNumber(_OptionNumber):
    """National electricity levies: grid surcharge Art. 35, system services,
    strategic reserve, solidarity network costs."""

    _attr_native_unit_of_measurement = "Rp/kWh"
    _attr_native_min_value = 0
    _attr_native_max_value = 20
    _attr_native_step = 0.01
    _attr_translation_key = "national_levies"
    _option_key = CONF_NATIONAL_LEVIES_RP
    _default = DEFAULT_NATIONAL_LEVIES_RP

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, prefix: str) -> None:
        super().__init__(hass, entry)
        self._attr_unique_id = f"{entry.entry_id}_national_levies"
        self.entity_id = f"number.{prefix}_national_levies"


class VatNumber(_OptionNumber):
    """Current VAT rate."""

    _attr_native_unit_of_measurement = "%"
    _attr_native_min_value = 0
    _attr_native_max_value = 20
    _attr_native_step = 0.1
    _attr_translation_key = "vat"
    _option_key = CONF_VAT_PERCENT
    _default = DEFAULT_VAT_PERCENT

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, prefix: str) -> None:
        super().__init__(hass, entry)
        self._attr_unique_id = f"{entry.entry_id}_vat"
        self.entity_id = f"number.{prefix}_vat_percent"


class VatExemptLeviesNumber(_OptionNumber):
    """Levies exempt from VAT, in Rp/kWh, added to the price after VAT —
    a cantonal tax the operator's file does not carry (Vaud's 0.6 Rp/kWh
    renewable-energy tax, for one). 0 by default; the cantonal levies the
    file does carry are chosen in the Configure dialog instead."""

    _attr_native_unit_of_measurement = "Rp/kWh"
    _attr_native_min_value = 0
    _attr_native_max_value = 20
    _attr_native_step = 0.001
    _attr_translation_key = "vat_exempt_levies"
    _option_key = CONF_VAT_EXEMPT_LEVIES_RP
    _default = DEFAULT_VAT_EXEMPT_LEVIES_RP

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, prefix: str) -> None:
        super().__init__(hass, entry)
        self._attr_unique_id = f"{entry.entry_id}_vat_exempt_levies"
        self.entity_id = f"number.{prefix}_vat_exempt_levies"


class MunicipalLevyVatExemptNumber(_OptionNumber):
    """The part of the municipal levy that is billed without VAT, in
    Rp/kWh. A municipality can put a tax (no VAT) and a fee (with VAT)
    into the one figure the operator publishes, and the tariff file does
    not tell them apart. The amount is taken out of the sum VAT is
    charged on and added back after it; the levy itself does not change.
    0 by default, and never more than the levy."""

    _attr_native_unit_of_measurement = "Rp/kWh"
    _attr_native_min_value = 0
    _attr_native_max_value = 20
    _attr_native_step = 0.001
    _attr_translation_key = "municipal_levy_vat_exempt"
    _option_key = CONF_MUNICIPAL_LEVY_VAT_EXEMPT_RP
    _default = DEFAULT_MUNICIPAL_LEVY_VAT_EXEMPT_RP

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, prefix: str) -> None:
        super().__init__(hass, entry)
        self._attr_unique_id = f"{entry.entry_id}_municipal_levy_vat_exempt"
        self.entity_id = f"number.{prefix}_municipal_levy_vat_exempt"
