"""Swiss Electricity Price (ElCom) integration."""
from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv, issue_registry as ir
from homeassistant.helpers.typing import ConfigType

from .const import CONF_ENERGY_PRODUCT, CONF_GRID_PRODUCT, CONF_MANUAL_HIGH_RP, DOMAIN
from .coordinator import (
    ElcomManualTariffCoordinator,
    ElcomTariffCoordinator,
    levy_issue_id,
    implausible_issue_id,
    national_levies_issue_id,
    percent_issue_id,
    manual_issue_id,
    selection_issue_id,
    shared_issue_id,
)
from .frontend import async_serve_card

type ElcomConfigEntry = ConfigEntry[ElcomTariffCoordinator | ElcomManualTariffCoordinator]
from .services import async_register_services

_LOGGER = logging.getLogger(__name__)

PLATFORMS = ["sensor", "binary_sensor", "calendar", "number"]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions, which take the config entry as a field, and serve the card."""
    async_register_services(hass)
    try:
        await async_serve_card(hass)
    except Exception:  # noqa: BLE001 - serving the card must never block the prices
        _LOGGER.exception("Serving the bundled card failed")
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """v1 -> v2: the energy and grid tariff product used for the combined
    price sensors are now picked directly by the user (see config_flow.py)
    instead of both being derived from a single "customer_type" selection
    via a naming-convention guess (f"{customer_type} Energie"/" Netz") that
    doesn't reliably hold across operators. Reproduce that same guess here
    for already-configured entries, so setups where it happened to match
    (like most real ones) keep working unchanged; entries where it didn't
    match anything keep behaving exactly as before (no combined-price
    sensors) — this migration only renames the stored keys, it does not
    change matching behavior for existing entries either way.
    """
    if entry.version > 1:
        return True
    data = {**entry.data}
    customer_type = data.pop("customer_type", None)
    if customer_type is not None:
        data[CONF_ENERGY_PRODUCT] = f"{customer_type} Energie"
        data[CONF_GRID_PRODUCT] = f"{customer_type} Netz"
    hass.config_entries.async_update_entry(entry, data=data, version=2)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ElcomConfigEntry) -> bool:
    coordinator = (
        ElcomManualTariffCoordinator(hass, entry)
        if CONF_MANUAL_HIGH_RP in entry.data
        else ElcomTariffCoordinator(hass, entry)
    )
    entry.runtime_data = coordinator
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    # The tariff-window timer (see coordinator.py) is armed by every
    # successful refresh, the first one included — so its cancel hook is
    # registered before that first refresh runs.
    entry.async_on_unload(coordinator.async_cancel_switch_timer)

    # Every platform is forwarded once, and only after the first refresh has
    # succeeded. Forwarding any platform earlier looks tempting — the
    # national-levies/VAT number entities are plain config-entry-option
    # values that never touch the network, so they could in principle come
    # up while the operator's tariff-file host is briefly unreachable — but
    # it breaks recovery: when the first refresh raises ConfigEntryNotReady,
    # Home Assistant retries the entry without unloading the platforms it
    # already forwarded, so the retry forwards "number" a second time and
    # EntityComponent raises "config entry has already been set up!". That
    # error surfaces as SETUP_ERROR, which is terminal — the entry then
    # stops retrying altogether and only a manual reload brings it back.
    # A short "unavailable" window on two option entities is the far
    # smaller price.
    await coordinator.async_config_entry_first_refresh()

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    if isinstance(coordinator, ElcomTariffCoordinator):
        # One question to ElCom, which must not hold up the start.
        entry.async_create_background_task(
            hass, coordinator.async_check_national_levies(), f"{DOMAIN} national levies {entry.entry_id}"
        )
    return True


async def _async_update_listener(hass: HomeAssistant, entry: ElcomConfigEntry) -> None:
    """Push the coordinator's already-fetched data to every entity again
    when options (national levies / VAT rate) change, so the combined-price
    sensors — which read entry.options live on every access but only get
    polled again on the next 24h coordinator refresh — pick up the new rate
    immediately. A full async_reload() would also work, but re-fetches the
    operator's tariff file over the network and briefly drops every entity
    to "unavailable" just to update two locally-computed numbers."""
    if isinstance(entry.runtime_data, ElcomTariffCoordinator):
        entry.runtime_data.async_note_national_levies()
    entry.runtime_data.async_update_listeners()


async def async_unload_entry(hass: HomeAssistant, entry: ElcomConfigEntry) -> bool:
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        # The "working tariff file found" repair issue belongs to the
        # running link check of a manual entry. A reload raises it again
        # right after setup if it still applies; an entry on its way out
        # must not leave it behind.
        ir.async_delete_issue(hass, DOMAIN, manual_issue_id(entry))
        ir.async_delete_issue(hass, DOMAIN, selection_issue_id(entry))
        ir.async_delete_issue(hass, DOMAIN, levy_issue_id(entry))
        ir.async_delete_issue(hass, DOMAIN, implausible_issue_id(entry))
        ir.async_delete_issue(hass, DOMAIN, national_levies_issue_id(entry))
        ir.async_delete_issue(hass, DOMAIN, percent_issue_id(entry))
        ir.async_delete_issue(hass, DOMAIN, shared_issue_id(entry))
    return unload_ok


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Entry deleted: withdraw the repair issues that belonged to it."""
    ir.async_delete_issue(hass, DOMAIN, manual_issue_id(entry))
    ir.async_delete_issue(hass, DOMAIN, selection_issue_id(entry))
    ir.async_delete_issue(hass, DOMAIN, levy_issue_id(entry))
    ir.async_delete_issue(hass, DOMAIN, implausible_issue_id(entry))
    ir.async_delete_issue(hass, DOMAIN, national_levies_issue_id(entry))
    ir.async_delete_issue(hass, DOMAIN, percent_issue_id(entry))
    ir.async_delete_issue(hass, DOMAIN, shared_issue_id(entry))
