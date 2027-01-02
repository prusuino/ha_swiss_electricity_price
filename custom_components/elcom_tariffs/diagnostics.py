"""Diagnostics download (Settings → Devices & services → entry menu →
Download diagnostics): what the entry is configured with and what was
parsed from the operator's file, so an issue report can carry the facts
instead of a description of them. The file contents themselves are not
stored by the coordinator; the resolved URL is, and the file is public.

The entry title and unique id are redacted, and so are the key and the
metering point number of an entry that has them. The municipality stays in the
entry data: the levy and the product selection cannot be checked without it."""
from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import CONF_ACCESS_KEY, CONF_METERING_CODE, CONF_MUNICIPALITY, DOMAIN, USER_AGENT

_TO_REDACT = {CONF_ACCESS_KEY, CONF_METERING_CODE}


def _dynamic_summary(d: dict[str, Any]) -> dict[str, Any]:
    """A dynamic product: where its prices are read and how far they reach."""
    if not d.get("dynamic"):
        return {}
    slots = d.get("slots") or []
    return {
        "dynamic": True,
        "dynamic_url": d.get("dynamic_url"),
        "dynamic_component": d.get("dynamic_component"),
        "dynamic_access": bool(d.get("dynamic_access")),
        "dynamic_shared": bool(d.get("dynamic_shared")),
        "dynamic_read": bool(d.get("dynamic_active")),
        "dynamic_slots": len(slots),
        "dynamic_first": slots[0]["start"].isoformat() if slots else None,
        "dynamic_last": slots[-1]["end"].isoformat() if slots else None,
        "dynamic_read_at": d["read_at"].isoformat() if d.get("read_at") else None,
        "dynamic_standard": (d.get("standard") or {}).get("name"),
    }


def _product_summary(products: dict[str, dict[str, Any]]) -> dict[str, Any]:
    return {
        name: {
            "high_rp_kwh": d.get("high_rp_kwh"),
            "low_rp_kwh": d.get("low_rp_kwh"),
            "base_price": d.get("base_price_chf_month"),
            "base_price_unit": d.get("base_price_unit"),
            "power_price": d.get("power_price_chf_kw"),
            "power_price_unit": d.get("power_price_unit"),
            "storage_refund": d.get("storage_refund_chf_kwh"),
            "customer_type": d.get("customer_type"),
            "voltage_level": d.get("voltage_level"),
            "valid_from": d.get("valid_from"),
            "valid_to": d.get("valid_to"),
            "schedule": d.get("schedule"),
            **_dynamic_summary(d),
        }
        for name, d in products.items()
    }


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, Any]:
    coordinator = getattr(entry, "runtime_data", None)
    data = (coordinator.data if coordinator is not None else None) or {}
    municipalities = data.get("municipalities", {})
    next_period = data.get("next_period") or {}
    return {
        "integration": USER_AGENT,
        "entry": {
            "title": "**REDACTED**",
            "version": entry.version,
            "unique_id": "**REDACTED**" if entry.unique_id else None,
            "data": async_redact_data(dict(entry.data), _TO_REDACT),
            "options": dict(entry.options),
        },
        "coordinator": {
            "loaded": coordinator is not None,
            "last_update_success": coordinator.last_update_success if coordinator is not None else None,
            "dso_name": data.get("dso_name"),
            "registered_url": data.get("registered_url"),
            "tariff_url": data.get("tariff_url"),
            "last_checked": data.get("last_checked"),
            # Why the last read failed, when the file as last read is in use.
            "read_problem": data.get("read_problem"),
            "tariff_valid_from": data.get("tariff_valid_from"),
            "tariff_valid_to": data.get("tariff_valid_to"),
            "tariff_period_end": data.get("tariff_period_end"),
            "tariff_selection": data.get("tariff_selection"),
            "selection_changes": data.get("selection_changes"),
            "energy_products": _product_summary(data.get("energy", {})),
            "grid_products": _product_summary(data.get("grid", {})),
            "metering": data.get("metering", {}),
            "municipality_count": len(municipalities),
            "municipality_names_sample": sorted(municipalities)[:20],
            # The chosen municipality's levy with every record the file has for it.
            "municipal_levy": municipalities.get(entry.data.get(CONF_MUNICIPALITY) or ""),
            # The levy of an operator without a municipality section, published as a product.
            "product_levy": data.get("product_levy"),
            "cantonal_levies": _product_summary(data.get("cantonal", {})),
            "next_period": {
                "valid_from": next_period.get("valid_from"),
                "energy_products": sorted(next_period.get("energy", {})),
                "grid_products": sorted(next_period.get("grid", {})),
                "municipality_count": len(next_period.get("municipalities", {})),
            }
            if next_period
            else None,
            # Manual entry: its own windows.
            "manual_windows": data.get("windows") if "windows" in data else None,
        },
    }
