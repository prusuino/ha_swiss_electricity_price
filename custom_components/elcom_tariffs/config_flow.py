"""Config and options flow for the Swiss Electricity Price (ElCom) integration.

Multi-instance: one config entry per grid operator + municipality + customer
tariff combination. Setup starts with a name search rather than one long
scrollable list of ~600 operators. The search field and the operator picker
live together in a single step/form (rather than as two separate steps) —
an earlier version used separate steps and hit a frontend issue where
switching from a select-only screen back to a text-only screen left the text
field unresponsive; keeping both fields in the same form throughout avoids
that transition entirely. Retyping the search and resubmitting re-filters
the list; picking an operator from the current list proceeds. Since not
every operator's registered link actually resolves to a usable
machine-readable tariff file (see directory.py), each match is labeled with
a direct-link or auto-detect hint so the user knows what to expect before
choosing.
"""
from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.helpers import entity_registry as er
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.util import dt as dt_util

try:  # Home Assistant 2026.10 and newer validate with probatio
    import probatio as vol
except ImportError:  # pragma: no cover - older Home Assistant
    import voluptuous as vol  # type: ignore[no-redef]

# Whether the entry's update listener reloads the entry on a change (then a
# reconfigure must not reload again, see _finish). Here it only pushes the
# data to the entities again, so a reconfigure schedules the reload itself.
_LISTENER_RELOADS = False

from .const import (
    CONF_ACCESS_KEY,
    CONF_CANTONAL_LEVIES,
    CONF_CANTONAL_LEVIES_VAT_EXEMPT,
    CONF_ENERGY_PRODUCT,
    CONF_GRID_INCLUDES_LEVIES,
    CONF_GRID_PRODUCT,
    CONF_MANUAL_GRID_FEE_CHF,
    CONF_MANUAL_HIGH_FROM,
    CONF_MANUAL_HIGH_RP,
    CONF_MANUAL_HIGH_TO,
    CONF_MANUAL_HIGH_WEEKDAYS,
    CONF_MANUAL_LOW_RP,
    CONF_METERING_CODE,
    CONF_MUNICIPAL_LEVIES,
    CONF_MUNICIPALITY,
    CONF_NATIONAL_LEVIES_RP,
    CONF_OPERATOR_ID,
    CONF_OPERATOR_NAME,
    CONF_TARIFF_URL,
    CONF_URL_IS_MANUAL,
    CONF_MUNICIPAL_LEVY_VAT_EXEMPT_RP,
    CONF_VAT_EXEMPT_LEVIES_RP,
    CONF_VAT_PERCENT,
    DEFAULT_MANUAL_HIGH_FROM,
    DEFAULT_MANUAL_HIGH_TO,
    DEFAULT_MANUAL_HIGH_WEEKDAYS,
    DEFAULT_NATIONAL_LEVIES_RP,
    DEFAULT_MUNICIPAL_LEVY_VAT_EXEMPT_RP,
    DEFAULT_VAT_EXEMPT_LEVIES_RP,
    DEFAULT_VAT_PERCENT,
    DOMAIN,
    OPERATOR_REQUEST_HEADERS,
)
from .coordinator import WEEKDAY_ABBR, ElcomTariffCoordinator, async_fetch_raw_tariffs, is_priced
from .directory import (
    async_fetch_grid_working_prices,
    async_fetch_operator_directory,
    async_fetch_operator_url,
    async_resolve_tariff_url,
    async_verify_direct_links,
    grid_contains_levies,
)
from .dynamic_prices import (
    COMPONENTS,
    AccessDenied,
    async_fetch_meter_slots,
    async_fetch_slots,
    clean_access_key,
    clean_metering_code,
    dynamic_url,
    is_dynamic,
    needs_access,
    shared_address,
)
from .levies import national_levies_of
from .localization import t
from .municipal_levy import choice_records, is_levy_product, needs_choice, offers_choice, record_labels
from .tariff_period import select_current_tariffs

_LOGGER = logging.getLogger(__name__)

CONF_OPERATOR_SEARCH = "operator_search"
CONF_MANUAL_URL = "manual_url"
_MAX_RESULTS = 60


def _time_str(value: str) -> str:
    """Validate a HH:MM string (same format the coordinator's time-window match expects)."""
    try:
        h, m = value.split(":")
        if not (0 <= int(h) <= 23 and 0 <= int(m) <= 59):
            raise ValueError
    except ValueError as err:
        raise vol.Invalid("invalid_time") from err
    return value


def _current_tariffs(raw: dict[str, Any]) -> list[dict[str, Any]]:
    """The file's records valid today — operators often ship this year's
    and next year's tariffs in one file under the same product names, and
    the picker must list exactly what the coordinator will later parse."""
    return select_current_tariffs(raw.get("tariffs", []), dt_util.now().date())[0]


def _choosable(products: dict[str, Any], chosen: str | None) -> list[str]:
    """The parsed products on offer in the Configure dialog: all of them
    but a municipal levy published as a product, unless the entry is
    already set to it."""
    return [name for name, product in products.items() if not product.get("municipal_levy") or name == chosen]


def _list_products(raw: dict[str, Any], tariff_type: str) -> list[str]:
    """Tariff product names (tariffName, verbatim) of the given type
    (electricity or grid) — used to let the user pick their own energy and
    grid product directly, rather than trying to auto-pair them by name
    convention or by their customerType text, neither of which operators
    fill in consistently enough to match reliably (verified against real
    operator data: same-segment customerType text can differ in wording
    between an operator's own energy and grid product, and two different
    energy products can share one customerType)."""
    names: list[str] = []
    current = _current_tariffs(raw)
    # Without a municipality section, a record named as the municipal levy
    # is that levy and not a product to choose (see municipal_levy.py).
    levy_as_product = not any(t.get("tariffType") == "regional_fees" for t in current)
    for tariff in current:
        if tariff.get("tariffType") != tariff_type or (levy_as_product and is_levy_product(tariff)):
            continue
        if not is_priced(tariff):
            # Neither price windows nor an address of dynamic prices: the
            # coordinator leaves the product out, so it is not offered.
            continue
        name = tariff.get("tariffName", "")
        if name and name not in names:
            names.append(name)
    return names


def _dynamic_record(raw: dict[str, Any], tariff_type: str, name: str) -> dict[str, Any] | None:
    """The record of a chosen product when it is a dynamic one — the last
    of that name, the one the coordinator keeps."""
    found = None
    for tariff in _current_tariffs(raw):
        if tariff.get("tariffType") == tariff_type and tariff.get("tariffName", "") == name:
            found = tariff
    return found if found is not None and is_dynamic(found) and is_priced(found) else None


# The choice "my municipality is not in the list". An operator's file names
# only the municipalities that charge a levy (WWZ lists four of eleven), so
# a customer elsewhere in its area has none to pick. Stored as an empty
# municipality, which is what an entry of an operator without a
# municipality section has: no municipal levy is added.
NOT_LISTED = "__not_listed__"


def _municipality_selector(hass: HomeAssistant, municipalities: list[str], current: str | None) -> tuple[SelectSelector, Any]:
    """The file's municipalities and, last, the choice for one that is not
    among them. Defaults to the stored municipality while the file has it,
    to "not listed" for an entry stored without one, to the first at setup.
    A stored one that is gone leaves the field empty (see _select)."""
    selector = SelectSelector(
        SelectSelectorConfig(
            options=[SelectOptionDict(value=name, label=name) for name in municipalities]
            + [SelectOptionDict(value=NOT_LISTED, label=t("municipality_not_listed", hass))],
            mode=SelectSelectorMode.DROPDOWN,
            sort=False,
        )
    )
    if current in municipalities:
        return selector, str(current)
    if current:
        return selector, vol.UNDEFINED
    return selector, NOT_LISTED if current == "" else municipalities[0]


def _chosen_municipality(value: str | None) -> str:
    """The municipality to store for a value of the selector."""
    return "" if value in (None, NOT_LISTED) else value


def _list_municipalities(raw: dict[str, Any]) -> list[str]:
    names: set[str] = set()
    for tariff in _current_tariffs(raw):
        if tariff.get("tariffType") != "regional_fees":
            continue
        for m in tariff.get("prices", {}).get("municipalityTaxes", []):
            name = m.get("municipalityName")
            if name:
                names.add(name)
    return sorted(names)


def _list_cantonal(raw: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The file's cantonal levies valid today, parsed as the coordinator
    will parse them (same names, same rates)."""
    cantonal: dict[str, dict[str, Any]] = ElcomTariffCoordinator._parse_tariff_records(_current_tariffs(raw))["cantonal"]
    return cantonal


def _municipal_levy(raw: dict[str, Any], municipality: str, grid_product: str) -> dict[str, Any] | None:
    """The municipality's levy as the coordinator will parse it for this
    grid product, before any choice of the customer."""
    if not municipality:
        return None
    parsed = ElcomTariffCoordinator._parse_tariff_records(_current_tariffs(raw), grid_product=grid_product)
    levy: dict[str, Any] | None = parsed["municipalities"].get(municipality)
    return levy


def _municipal_selector(levy: dict[str, Any]) -> SelectSelector:
    """The municipality's levy records for ticking, each with its rate."""
    return SelectSelector(
        SelectSelectorConfig(
            options=[
                SelectOptionDict(value=key, label=label)
                for key, label in record_labels(choice_records(levy)).items()
            ],
            multiple=True,
            mode=SelectSelectorMode.LIST,
            sort=False,
        )
    )


def _cantonal_label(name: str, levy: dict[str, Any]) -> str:
    """A cantonal levy as listed for choosing: its name and its rate(s)."""
    high, low = levy.get("high_rp_kwh"), levy.get("low_rp_kwh")
    if high is not None and low is not None:
        return f"{name} ({high:g} / {low:g} Rp/kWh)"
    windows = levy.get("windows") or []
    rp = windows[0]["rp_kwh"] if windows else 0.0
    base = levy.get("base_price_chf_month") or 0
    if not rp and base:
        return f"{name} ({base:g} {levy.get('base_price_unit') or 'CHF/M'})"
    return f"{name} ({rp:g} Rp/kWh)"


def _cantonal_selector(cantonal: dict[str, dict[str, Any]]) -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(
            options=[SelectOptionDict(value=name, label=_cantonal_label(name, levy)) for name, levy in cantonal.items()],
            multiple=True,
            mode=SelectSelectorMode.LIST,
            sort=False,
        )
    )


def _access_schema(metering_code: str, has_key: bool) -> vol.Schema:
    """The key and the metering point number. A stored key is not sent to
    the browser: the field stays empty then, and may be left so."""
    key_field = vol.Optional(CONF_ACCESS_KEY) if has_key else vol.Required(CONF_ACCESS_KEY)
    return vol.Schema(
        {
            key_field: TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="off")),
            vol.Required(CONF_METERING_CODE, default=metering_code): str,
        }
    )


async def _async_check_access(
    hass: HomeAssistant, user_input: dict[str, Any], stored: Mapping[str, Any], components: Iterable[str], prices_needed: bool = True
) -> tuple[dict[str, str], str | None]:
    """Try what was entered on the platform itself: the values to store,
    and the error to show, if any. `prices_needed` is False where only the
    key is in question: a contract may have no prices on a given day."""
    metering_code = clean_metering_code(user_input[CONF_METERING_CODE])
    if metering_code is None:
        return {}, "invalid_metering_code"
    access_key = clean_access_key(user_input.get(CONF_ACCESS_KEY) or "") or stored.get(CONF_ACCESS_KEY, "")
    if not access_key:
        return {}, "invalid_auth"
    session = async_get_clientsession(hass)
    for component in components:
        try:
            slots = await async_fetch_meter_slots(
                session, component, dt_util.now(), access_key, metering_code, OPERATOR_REQUEST_HEADERS
            )
        except AccessDenied:
            return {}, "invalid_auth"
        except Exception as err:  # noqa: BLE001 - any other failure is reported the same way
            _LOGGER.debug("Prices of the metering point not readable: %s", err)
            return {}, "access_cannot_connect"
        if not slots and prices_needed:
            return {}, "access_no_prices"
    return {CONF_ACCESS_KEY: access_key, CONF_METERING_CODE: metering_code}, None


class ElcomTariffConfigFlow(ConfigFlow, domain=DOMAIN):
    """Setup wizard: search + pick a grid operator, then a municipality + customer tariff."""

    VERSION = 2

    def __init__(self) -> None:
        self._operators: list[dict[str, Any]] = []
        self._entry: ConfigEntry | None = None  # the entry being reconfigured, if any
        self._matches: list[dict[str, Any]] = []
        self._selected: dict[str, Any] | None = None
        self._raw: dict[str, Any] | None = None
        self._verified: set[str] = set()
        self._location: dict[str, Any] | None = None
        # Whether the operator's grid prices contain the national levies, as
        # far as its report to ElCom tells; asked once per operator.
        self._levies_in_grid: bool | None = None
        self._levies_asked_for: str | None = None
        # What the operator hands out per metering point, of the chosen products.
        self._access_components: list[str] = []

    # ------------------------------------------------------------ reauthentication

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """The operator refuses the customer's key."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            # An empty key means "the same one": a wrong metering point
            # number is refused in the same way as a wrong key.
            access, error = await _async_check_access(self.hass, user_input, entry.data, ["grid"], prices_needed=False)
            if error is None:
                self.hass.config_entries.async_update_entry(entry, data={**entry.data, **access})
                self.hass.config_entries.async_schedule_reload(entry.entry_id)
                return self.async_abort(reason="reauth_successful")
            errors["base"] = error
        typed = (user_input or {}).get(CONF_METERING_CODE)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=_access_schema(typed or entry.data.get(CONF_METERING_CODE, ""), CONF_ACCESS_KEY in entry.data),
            errors=errors,
            description_placeholders={"operator": entry.data[CONF_OPERATOR_NAME]},
        )

    # ------------------------------------------------------------ reconfigure

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Change the entry with the same steps as its setup. The entry
        keeps its id, so its entities keep their ids and history; the
        entities of a station or location that is no longer selected are
        removed and the reload creates the new ones."""
        self._entry = self._get_reconfigure_entry()
        return await self.async_step_user()

    def _default(self, key: str, fallback: Any) -> Any:
        """A form default: the entry's current value while reconfiguring."""
        if self._entry is not None and key in self._entry.data:
            return self._entry.data[key]
        return fallback

    def _abort_if_taken(self) -> None:
        """Like _abort_if_unique_id_configured, except that the entry being
        reconfigured may keep its own unique id."""
        if self._entry is None or self.unique_id != self._entry.unique_id:
            self._abort_if_unique_id_configured()

    def _finish(self, *, title: str, data: dict[str, Any], options: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Create the entry, or update the one being reconfigured in place."""
        if self._entry is None:
            if options is not None:
                return self.async_create_entry(title=title, data=data, options=options)
            return self.async_create_entry(title=title, data=data)
        entry = self._entry
        if self.unique_id != entry.unique_id:
            # Another station, location or operator: the entities of the old
            # one would stay behind as orphans. Drop their registry rows; the
            # reload creates the new entities, and one whose unique id comes
            # back gets its entity id back as well.
            registry = er.async_get(self.hass)
            for reg_entry in list(er.async_entries_for_config_entry(registry, entry.entry_id)):
                registry.async_remove(reg_entry.entity_id)
        # Update, then let the entry's update listener reload it (Home
        # Assistant asks integrations with a listener to do it that way).
        # Where the listener only refreshes, the reload is scheduled here.
        self.hass.config_entries.async_update_entry(
            entry,
            unique_id=self.unique_id,
            title=title,
            data=data,
            options=self._reconfigured_options(entry, options),
        )
        if not _LISTENER_RELOADS:
            self.hass.config_entries.async_schedule_reload(entry.entry_id)
        return self.async_abort(reason="reconfigure_successful")

    def _reconfigured_options(self, entry: ConfigEntry, options: dict[str, Any] | None) -> dict[str, Any]:
        """The options to keep on a reconfigure: the user's current ones."""
        return dict(entry.options)

    async def _async_verify_matches(self) -> None:
        """Live-check the direct links of the operators about to be shown
        (at most _MAX_RESULTS), not the whole ~600-operator directory:
        verifying everything up front meant one GET against every
        operator's host as soon as the dialog opened, just to label
        entries the user never scrolls to. Each operator is checked at
        most once per flow."""
        pending = [o for o in self._matches if o["id"] not in self._verified]
        if not pending:
            return
        await async_verify_direct_links(self.hass, pending)
        self._verified.update(o["id"] for o in pending)

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}

        if not self._operators:
            try:
                self._operators = await async_fetch_operator_directory(self.hass, verify=False)
            except Exception as err:  # noqa: BLE001 - any failure ends the flow with the same abort
                _LOGGER.debug("ElCom operator directory could not be retrieved: %s", err)
                return self.async_abort(reason="cannot_connect")
            if not self._operators:
                return self.async_abort(reason="no_data")

        query = ""
        if user_input is not None:
            query = user_input.get(CONF_OPERATOR_SEARCH, "").strip()
            query_lower = query.lower()
            matches = (
                [o for o in self._operators if query_lower in o["name"].lower()]
                if query_lower
                else list(self._operators)
            )
            if not matches:
                errors["base"] = "no_matches"
                self._matches = []
            else:
                self._matches = matches[:_MAX_RESULTS]
                chosen_id = user_input.get(CONF_OPERATOR_ID)
                operator = (
                    next((o for o in self._matches if o["id"] == chosen_id), None)
                    if chosen_id
                    else None
                )
                manual_url = user_input.get(CONF_MANUAL_URL, "").strip()
                if manual_url and operator is None:
                    errors["base"] = "manual_url_needs_operator"
                elif operator is not None:
                    url_to_use = manual_url or operator["url"]
                    try:
                        try:
                            resolved_url = await async_resolve_tariff_url(self.hass, url_to_use)
                            self._raw = await async_fetch_raw_tariffs(self.hass, resolved_url)
                        except Exception:
                            if manual_url:
                                raise
                            # The registration for this year is unusable;
                            # from autumn on the operator may already have
                            # registered next year's (often newer) link.
                            next_year_url = await async_fetch_operator_url(
                                self.hass, operator["id"], dt_util.now().year + 1
                            )
                            if not next_year_url or next_year_url == url_to_use:
                                raise
                            resolved_url = await async_resolve_tariff_url(self.hass, next_year_url)
                            self._raw = await async_fetch_raw_tariffs(self.hass, resolved_url)
                            url_to_use = next_year_url
                    except Exception as err:  # noqa: BLE001 - any failure leads to the manual fallback
                        # Neither the operator's registered link nor a supplied
                        # manual URL worked — offer manual rate entry instead
                        # of a dead-end error.
                        _LOGGER.debug("Tariff file for %s not usable via %s: %s", operator["name"], url_to_use, err)
                        self._selected = {**operator, "url": url_to_use, "resolved_url": None}
                        return await self.async_step_manual()
                    else:
                        # A file without a municipality section is fine
                        # (no municipal levy is added then); without energy
                        # or grid products there is nothing to combine.
                        if not _list_products(self._raw, "electricity") or not _list_products(self._raw, "grid"):
                            self._selected = {**operator, "url": url_to_use, "resolved_url": resolved_url}
                            return await self.async_step_manual()
                        else:
                            self._selected = {
                                **operator,
                                "url": url_to_use,
                                "resolved_url": resolved_url,
                                "is_manual_url": bool(manual_url),
                            }
                            return await self.async_step_location()
        else:
            self._matches = self._operators[:_MAX_RESULTS]

        # A suggestion, not a default: Home Assistant leaves an emptied field out
        # of the answer, and a default would bring the old text back.
        fields: dict[Any, Any] = {vol.Optional(CONF_OPERATOR_SEARCH, description={"suggested_value": query}): str}
        if self._matches:
            await self._async_verify_matches()
            options = [
                SelectOptionDict(
                    value=o["id"],
                    label=o["name"]
                    + (
                        t("operator_direct_hint", self.hass)
                        if o["likely_direct"]
                        else t("operator_uncertain_hint", self.hass)
                    ),
                )
                for o in self._matches
            ]
            fields[vol.Optional(CONF_OPERATOR_ID)] = SelectSelector(
                SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN, sort=False)
            )
            fields[vol.Optional(CONF_MANUAL_URL, default="")] = str

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(fields),
            errors=errors,
            description_placeholders={"count": str(len(self._matches))},
        )

    async def _async_dynamic_prices_missing(self, energy_product: str, grid_product: str) -> str | None:
        """The name of a chosen dynamic product whose prices cannot be read
        right now, or None. Asked before the entry is created, so that a
        product the operator lists but does not publish prices for does
        not end in an entry without a price. Prices handed out per
        metering point are checked in the step that asks for the key."""
        assert self._raw is not None
        session = async_get_clientsession(self.hass)
        for tariff_type, name in (("electricity", energy_product), ("grid", grid_product)):
            record = _dynamic_record(self._raw, tariff_type, name)
            if record is None:
                continue
            url = dynamic_url(record)
            if url is None:
                # The record has rates of its own but names no address that
                # can be used: there is nowhere to read its prices from.
                _LOGGER.debug("Dynamic prices of %s not readable: the tariff file names no usable address", name)
                return name
            if needs_access(url):
                continue
            try:
                slots = await async_fetch_slots(session, url, COMPONENTS[tariff_type], dt_util.now(), OPERATOR_REQUEST_HEADERS)
            except Exception as err:  # noqa: BLE001 - any failure is reported the same way
                _LOGGER.debug("Dynamic prices of %s not readable: %s", name, err)
                slots = []
            if not slots:
                return name
        return None

    async def _async_levies_in_grid(self) -> bool | None:
        """Whether the grid prices of the chosen operator's file contain
        the national levies (see grid_contains_levies); None when that
        cannot be told or ElCom does not answer. It only sets what the
        form proposes."""
        assert self._selected is not None and self._raw is not None
        if self._levies_asked_for == self._selected["id"]:
            return self._levies_in_grid
        self._levies_asked_for = self._selected["id"]
        self._levies_in_grid = None
        try:
            reported = await async_fetch_grid_working_prices(self.hass, self._selected["id"])
            products = {
                str(record.get("tariffName")): [
                    window["rp_kwh"] for window in ElcomTariffCoordinator._parse_time_tariff(record)["windows"]
                ]
                for record in _current_tariffs(self._raw)
                if record.get("tariffType") == "grid" and is_priced(record)
            }
            self._levies_in_grid = grid_contains_levies(reported, products, national_levies_of(dt_util.now().year))
        except Exception as err:  # noqa: BLE001 - a proposal only; the form works without it
            _LOGGER.debug("No comparison with the prices reported to ElCom: %s", type(err).__name__)
        return self._levies_in_grid

    async def async_step_location(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        assert self._selected is not None and self._raw is not None
        municipalities = _list_municipalities(self._raw)
        energy_products = _list_products(self._raw, "electricity")
        grid_products = _list_products(self._raw, "grid")
        errors: dict[str, str] = {}
        placeholders = {
            "operator": self._selected["name"],
            "levies": f"{national_levies_of(dt_util.now().year):.2f}",
        }
        levies_in_grid = await self._async_levies_in_grid()
        placeholders["levies_hint"] = (
            ""
            if levies_in_grid is None
            else t(
                "levies_hint_included" if levies_in_grid else "levies_hint_not_included",
                self.hass,
                operator=placeholders["operator"],
                levies=placeholders["levies"],
            )
        )

        if user_input is not None:
            # A dynamic product the file gives the address of another one:
            # the prices read there would be the other product's.
            shared = shared_address(_current_tariffs(self._raw))
            for tariff_type, field in (("electricity", CONF_ENERGY_PRODUCT), ("grid", CONF_GRID_PRODUCT)):
                if (tariff_type, user_input[field]) in shared:
                    errors["base"] = "dynamic_prices_shared"
                    placeholders["product"] = user_input[field]
        if user_input is not None and not errors:
            missing = await self._async_dynamic_prices_missing(
                user_input[CONF_ENERGY_PRODUCT], user_input[CONF_GRID_PRODUCT]
            )
            if missing is not None:
                errors["base"] = "dynamic_prices_unavailable"
                placeholders["product"] = missing
        if user_input is not None and not errors:
            grid_includes_levies = bool(user_input.get(CONF_GRID_INCLUDES_LEVIES, True))
            # Empty when the operator's file has no municipality section:
            # no municipal levy is added to the combined price then.
            municipality = _chosen_municipality(user_input.get(CONF_MUNICIPALITY)) if municipalities else ""
            await self.async_set_unique_id(
                _unique_id(
                    self._selected["id"], municipality, user_input[CONF_ENERGY_PRODUCT], user_input[CONF_GRID_PRODUCT]
                )
            )
            self._abort_if_taken()
            self._location = {
                "title": _entry_title(self.hass, self._selected["name"], municipality, user_input[CONF_ENERGY_PRODUCT]),
                "data": {
                    CONF_OPERATOR_ID: self._selected["id"],
                    CONF_OPERATOR_NAME: self._selected["name"],
                    CONF_TARIFF_URL: self._selected["url"],
                    CONF_URL_IS_MANUAL: self._selected.get("is_manual_url", False),
                    CONF_MUNICIPALITY: municipality,
                    CONF_ENERGY_PRODUCT: user_input[CONF_ENERGY_PRODUCT],
                    CONF_GRID_PRODUCT: user_input[CONF_GRID_PRODUCT],
                    CONF_GRID_INCLUDES_LEVIES: grid_includes_levies,
                    CONF_MUNICIPAL_LEVIES: [],
                    CONF_CANTONAL_LEVIES: [],
                    CONF_CANTONAL_LEVIES_VAT_EXEMPT: [],
                },
                "options": {
                    # The VSE tariff format defines the grid price as including
                    # the federal levies, so nothing is added on top in that
                    # case; operators publishing a net grid price get the
                    # published levy total added. Adjustable later either way.
                    CONF_NATIONAL_LEVIES_RP: 0.0 if grid_includes_levies else national_levies_of(dt_util.now().year),
                    CONF_VAT_PERCENT: DEFAULT_VAT_PERCENT,
                    CONF_VAT_EXEMPT_LEVIES_RP: DEFAULT_VAT_EXEMPT_LEVIES_RP,
                },
            }
            self._access_components = [
                COMPONENTS[tariff_type]
                for tariff_type, field in (("electricity", CONF_ENERGY_PRODUCT), ("grid", CONF_GRID_PRODUCT))
                if (record := _dynamic_record(self._raw, tariff_type, user_input[field])) and needs_access(dynamic_url(record))
            ]
            if self._access_components:
                return await self.async_step_access()
            return await self._async_after_location()

        chosen = user_input or {}
        fields: dict[Any, Any] = {}
        if municipalities:
            selector, default = _municipality_selector(self.hass, municipalities, None)
            fields[vol.Required(CONF_MUNICIPALITY, default=chosen.get(CONF_MUNICIPALITY, default))] = selector
        fields[
            vol.Required(CONF_ENERGY_PRODUCT, default=chosen.get(CONF_ENERGY_PRODUCT, energy_products[0]))
        ] = vol.In(energy_products)
        fields[
            vol.Required(CONF_GRID_PRODUCT, default=chosen.get(CONF_GRID_PRODUCT, grid_products[0]))
        ] = vol.In(grid_products)
        fields[
            vol.Required(CONF_GRID_INCLUDES_LEVIES, default=chosen.get(CONF_GRID_INCLUDES_LEVIES, levies_in_grid is not False))
        ] = bool
        return self.async_show_form(
            step_id="location",
            data_schema=vol.Schema(fields),
            errors=errors,
            description_placeholders=placeholders,
        )

    async def async_step_access(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Only for a dynamic product whose prices the operator hands out
        to its customers alone: the key and the metering point number."""
        assert self._location is not None
        data = self._location["data"]
        stored = self._entry.data if self._entry is not None else {}
        errors: dict[str, str] = {}
        if user_input is not None:
            access, error = await _async_check_access(self.hass, user_input, stored, self._access_components)
            if error is None:
                data.update(access)
                return await self._async_after_location()
            errors["base"] = error
        typed = (user_input or {}).get(CONF_METERING_CODE)
        return self.async_show_form(
            step_id="access",
            data_schema=_access_schema(typed or stored.get(CONF_METERING_CODE, ""), CONF_ACCESS_KEY in stored),
            errors=errors,
            description_placeholders={"operator": data[CONF_OPERATOR_NAME]},
        )

    async def _async_after_location(self) -> ConfigFlowResult:
        assert self._raw is not None and self._location is not None
        data = self._location["data"]
        # Several municipal levies and nothing that tells which one
        # applies: ask. Also when reconfiguring an entry that carries
        # such a choice, so that it is not dropped silently.
        levy = _municipal_levy(self._raw, data[CONF_MUNICIPALITY], data[CONF_GRID_PRODUCT])
        if needs_choice(levy) or (offers_choice(levy) and self._kept_municipal_levies(levy)):
            return await self.async_step_municipal()
        return await self._async_after_municipal()

    def _create_location_entry(self) -> ConfigFlowResult:
        assert self._location is not None
        return self._finish(
            title=self._location["title"], data=self._location["data"], options=self._location["options"]
        )

    def _kept_municipal_levies(self, levy: dict[str, Any] | None) -> list[str]:
        """The records the entry being reconfigured has chosen, as far as
        this municipality still has them."""
        keys = [record["key"] for record in choice_records(levy)]
        return [key for key in self._default(CONF_MUNICIPAL_LEVIES, []) or [] if key in keys]

    async def _async_after_municipal(self) -> ConfigFlowResult:
        assert self._raw is not None
        if _list_cantonal(self._raw):
            return await self.async_step_cantonal()
        return self._create_location_entry()

    async def async_step_municipal(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Only where the file lists several municipal levies for the chosen
        municipality and the grid product does not tell which one applies:
        the customer ticks the one on the bill, or several that add up.
        Nothing is preselected for a new entry — a record per consumption
        band and levies that are charged side by side look the same in
        the file. Listed are the records of the grid product's network
        level."""
        assert self._selected is not None and self._raw is not None and self._location is not None
        data = self._location["data"]
        levy = _municipal_levy(self._raw, data[CONF_MUNICIPALITY], data[CONF_GRID_PRODUCT])
        assert levy is not None
        labels = record_labels(choice_records(levy))
        errors: dict[str, str] = {}
        if user_input is not None:
            chosen = [key for key in labels if key in user_input.get(CONF_MUNICIPAL_LEVIES, [])]
            if not chosen and needs_choice(levy):
                errors["base"] = "choose_levy"
            else:
                data[CONF_MUNICIPAL_LEVIES] = chosen
                return await self._async_after_municipal()
        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_MUNICIPAL_LEVIES, default=self._kept_municipal_levies(levy)
                ): _municipal_selector(levy)
            }
        )
        return self.async_show_form(
            step_id="municipal",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "operator": self._selected["name"],
                "municipality": data[CONF_MUNICIPALITY],
                "count": str(len(labels)),
            },
        )

    async def async_step_cantonal(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Only for a file with a `cantonalTaxes` section: which of its
        entries belong on this customer's bill, and which of those are
        billed without VAT. Nothing is preselected — operators put very
        different things under this heading (cantonal taxes, but also the
        federal levies or municipal fees), so a default would be wrong for
        somebody, and double-counting the federal levies would be the
        most likely error."""
        assert self._selected is not None and self._raw is not None and self._location is not None
        cantonal = _list_cantonal(self._raw)
        if user_input is not None:
            chosen = [n for n in user_input.get(CONF_CANTONAL_LEVIES, []) if n in cantonal]
            exempt = [n for n in user_input.get(CONF_CANTONAL_LEVIES_VAT_EXEMPT, []) if n in chosen]
            self._location["data"][CONF_CANTONAL_LEVIES] = chosen
            self._location["data"][CONF_CANTONAL_LEVIES_VAT_EXEMPT] = exempt
            return self._create_location_entry()
        schema = vol.Schema(
            {
                vol.Optional(CONF_CANTONAL_LEVIES, default=[]): _cantonal_selector(cantonal),
                vol.Optional(CONF_CANTONAL_LEVIES_VAT_EXEMPT, default=[]): _cantonal_selector(cantonal),
            }
        )
        return self.async_show_form(
            step_id="cantonal",
            data_schema=schema,
            description_placeholders={"operator": self._selected["name"], "count": str(len(cantonal))},
        )

    async def async_step_manual(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Fallback when neither the operator's registered link nor a
        supplied manual URL could be resolved/parsed: let the user enter
        their known rates by hand instead of a dead-end error."""
        assert self._selected is not None
        errors: dict[str, str] = {}

        if user_input is not None:
            try:
                high_from = _time_str(user_input[CONF_MANUAL_HIGH_FROM])
                high_to = _time_str(user_input[CONF_MANUAL_HIGH_TO])
            except vol.Invalid:
                errors["base"] = "invalid_time"
            else:
                await self.async_set_unique_id(f"{self._selected['id']}_manual")
                self._abort_if_taken()
                return self._finish(
                    title=t("device_name_manual", self.hass, operator=self._selected["name"]),
                    data={
                        CONF_OPERATOR_ID: self._selected["id"],
                        CONF_OPERATOR_NAME: self._selected["name"],
                        CONF_MANUAL_HIGH_RP: user_input[CONF_MANUAL_HIGH_RP],
                        CONF_MANUAL_LOW_RP: user_input.get(CONF_MANUAL_LOW_RP),
                        CONF_MANUAL_HIGH_FROM: high_from,
                        CONF_MANUAL_HIGH_TO: high_to,
                        CONF_MANUAL_HIGH_WEEKDAYS: user_input.get(
                            CONF_MANUAL_HIGH_WEEKDAYS, DEFAULT_MANUAL_HIGH_WEEKDAYS
                        ),
                        CONF_MANUAL_GRID_FEE_CHF: user_input.get(CONF_MANUAL_GRID_FEE_CHF),
                    },
                    options={
                        CONF_NATIONAL_LEVIES_RP: national_levies_of(dt_util.now().year),
                        CONF_VAT_PERCENT: DEFAULT_VAT_PERCENT,
                        CONF_VAT_EXEMPT_LEVIES_RP: DEFAULT_VAT_EXEMPT_LEVIES_RP,
                    },
                )

        weekday_options = [
            SelectOptionDict(value=d, label=t(f"weekday_{d.lower()}", self.hass)) for d in WEEKDAY_ABBR
        ]
        schema = vol.Schema(
            {
                vol.Required(CONF_MANUAL_HIGH_RP): vol.Coerce(float),
                vol.Optional(CONF_MANUAL_LOW_RP): vol.Coerce(float),
                vol.Optional(CONF_MANUAL_HIGH_FROM, default=DEFAULT_MANUAL_HIGH_FROM): str,
                vol.Optional(CONF_MANUAL_HIGH_TO, default=DEFAULT_MANUAL_HIGH_TO): str,
                vol.Optional(
                    CONF_MANUAL_HIGH_WEEKDAYS, default=DEFAULT_MANUAL_HIGH_WEEKDAYS
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=weekday_options, multiple=True, mode=SelectSelectorMode.DROPDOWN
                    )
                ),
                vol.Optional(CONF_MANUAL_GRID_FEE_CHF): vol.Coerce(float),
            }
        )
        return self.async_show_form(
            step_id="manual",
            data_schema=schema,
            errors=errors,
            description_placeholders={"operator": self._selected["name"]},
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> "ElcomTariffOptionsFlow":
        return ElcomTariffOptionsFlow()


def _entry_title(hass: HomeAssistant, operator: str, municipality: str, energy_product: str) -> str:
    if municipality:
        return t("device_name", hass, operator=operator, municipality=municipality, energy_product=energy_product)
    return t("device_name_no_municipality", hass, operator=operator, energy_product=energy_product)


def _unique_id(operator_id: str, municipality: str, energy_product: str, grid_product: str) -> str:
    return f"{operator_id}_{municipality}_{energy_product}_{grid_product}"


def _select(options: list[str], current: str | None) -> tuple[SelectSelector, Any]:
    """A dropdown over the operator's current names, defaulting to the
    stored choice when the file still has it. When that one was renamed or
    dropped, the field starts empty and has to be filled in: any name put
    there would be saved unnoticed, with another tariff's price. Only a
    name that is the single one on offer is put there."""
    selector = SelectSelector(
        SelectSelectorConfig(
            options=[SelectOptionDict(value=o, label=o) for o in options],
            mode=SelectSelectorMode.DROPDOWN,
            sort=False,
        )
    )
    if current in options:
        return selector, current
    return selector, options[0] if len(options) == 1 else vol.UNDEFINED


class ElcomTariffOptionsFlow(OptionsFlow):
    """Change the national levies / VAT rate after setup and, for an entry
    based on the operator's tariff file, re-select municipality and
    energy/grid product from the file as it is today. Operators rename
    products or restructure the file between years (TBF prefixed every
    product name with "TBF " and dropped the municipality section in
    November 2026), and the combined-price sensors stay unavailable until
    the current names are chosen — which used to take removing the entry
    and setting it up again, losing renames and history."""

    def __init__(self) -> None:
        # The checked input of the first step, while the key is asked for.
        self._pending: tuple[dict[str, Any], dict[str, Any]] | None = None
        self._access_components: list[str] = []

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self.config_entry
        errors: dict[str, str] = {}
        coordinator = getattr(entry, "runtime_data", None)
        data: dict[str, Any] = {}
        if CONF_MANUAL_HIGH_RP not in entry.data and coordinator is not None and coordinator.data:
            data = coordinator.data
        energy_products = _choosable(data.get("energy", {}), entry.data.get(CONF_ENERGY_PRODUCT))
        grid_products = _choosable(data.get("grid", {}), entry.data.get(CONF_GRID_PRODUCT))
        municipalities = sorted(data.get("municipalities", {}))
        cantonal = data.get("cantonal", {})
        selectable = bool(energy_products and grid_products)
        # The records of the entry's municipality, where it has several to
        # choose between (see municipal_levy.py).
        levy = data.get("municipalities", {}).get(entry.data.get(CONF_MUNICIPALITY) or "")
        levy_labels = record_labels(choice_records(levy)) if selectable and offers_choice(levy) else {}
        placeholders = {"operator": entry.data.get(CONF_OPERATOR_NAME, "")}

        if user_input is not None and selectable:
            for kind, field in (("energy", CONF_ENERGY_PRODUCT), ("grid", CONF_GRID_PRODUCT)):
                chosen_name = user_input[field]
                if chosen_name != entry.data.get(field) and data[kind].get(chosen_name, {}).get("dynamic_shared"):
                    errors["base"] = "dynamic_prices_shared"
                    placeholders["product"] = chosen_name
        if user_input is not None and not errors:
            options = {
                CONF_NATIONAL_LEVIES_RP: user_input[CONF_NATIONAL_LEVIES_RP],
                CONF_VAT_PERCENT: user_input[CONF_VAT_PERCENT],
                CONF_VAT_EXEMPT_LEVIES_RP: user_input[CONF_VAT_EXEMPT_LEVIES_RP],
            }
            # Kept out of the options while it is 0 and was never set, so
            # an entry that does not need it stays as it was.
            municipal_exempt = user_input.get(
                CONF_MUNICIPAL_LEVY_VAT_EXEMPT_RP, entry.options.get(CONF_MUNICIPAL_LEVY_VAT_EXEMPT_RP)
            )
            if municipal_exempt or CONF_MUNICIPAL_LEVY_VAT_EXEMPT_RP in entry.options:
                options[CONF_MUNICIPAL_LEVY_VAT_EXEMPT_RP] = municipal_exempt or 0.0
            if selectable:
                new_data = {
                    **entry.data,
                    CONF_ENERGY_PRODUCT: user_input[CONF_ENERGY_PRODUCT],
                    CONF_GRID_PRODUCT: user_input[CONF_GRID_PRODUCT],
                }
                if municipalities:
                    new_data[CONF_MUNICIPALITY] = _chosen_municipality(user_input[CONF_MUNICIPALITY])
                if levy_labels or CONF_MUNICIPAL_LEVIES in entry.data:
                    # The records listed were those of the municipality the
                    # entry had; another municipality starts without a choice.
                    same_place = new_data.get(CONF_MUNICIPALITY) == entry.data.get(CONF_MUNICIPALITY)
                    ticked = user_input.get(CONF_MUNICIPAL_LEVIES, []) if same_place else []
                    levies = [key for key in levy_labels if key in ticked]
                    if levies or CONF_MUNICIPAL_LEVIES in entry.data:
                        new_data[CONF_MUNICIPAL_LEVIES] = levies
                if cantonal:
                    chosen = [n for n in user_input.get(CONF_CANTONAL_LEVIES, []) if n in cantonal]
                    new_data[CONF_CANTONAL_LEVIES] = chosen
                    new_data[CONF_CANTONAL_LEVIES_VAT_EXEMPT] = [
                        n for n in user_input.get(CONF_CANTONAL_LEVIES_VAT_EXEMPT, []) if n in chosen
                    ]
                self._access_components = [
                    product["dynamic_component"]
                    for kind, field in (("energy", CONF_ENERGY_PRODUCT), ("grid", CONF_GRID_PRODUCT))
                    if (product := data[kind].get(new_data[field], {})).get("dynamic_access")
                ]
                if not self._access_components:
                    # No product that needs them: the key is not kept.
                    new_data.pop(CONF_ACCESS_KEY, None)
                    new_data.pop(CONF_METERING_CODE, None)
                if new_data != dict(entry.data) and any(
                    e.unique_id == self._new_unique_id(new_data) and e.entry_id != entry.entry_id
                    for e in self.hass.config_entries.async_entries(DOMAIN)
                ):
                    errors["base"] = "already_configured"
                elif self._access_components:
                    self._pending = (new_data, options)
                    return await self.async_step_access()
                else:
                    return self._save(new_data, options)
            if not errors:
                return self.async_create_entry(title="", data=options)

        current = entry.options
        fields: dict[Any, Any] = {}
        if selectable:
            if municipalities:
                selector, default = _municipality_selector(self.hass, municipalities, entry.data.get(CONF_MUNICIPALITY))
                fields[vol.Required(CONF_MUNICIPALITY, default=default)] = selector
            selector, default = _select(energy_products, entry.data.get(CONF_ENERGY_PRODUCT))
            fields[vol.Required(CONF_ENERGY_PRODUCT, default=default)] = selector
            selector, default = _select(grid_products, entry.data.get(CONF_GRID_PRODUCT))
            fields[vol.Required(CONF_GRID_PRODUCT, default=default)] = selector
            if levy_labels:
                ticked = [key for key in entry.data.get(CONF_MUNICIPAL_LEVIES) or [] if key in levy_labels]
                fields[vol.Optional(CONF_MUNICIPAL_LEVIES, default=ticked)] = _municipal_selector(levy)
            if cantonal:
                chosen = [n for n in entry.data.get(CONF_CANTONAL_LEVIES) or [] if n in cantonal]
                exempt = [n for n in entry.data.get(CONF_CANTONAL_LEVIES_VAT_EXEMPT) or [] if n in chosen]
                fields[vol.Optional(CONF_CANTONAL_LEVIES, default=chosen)] = _cantonal_selector(cantonal)
                fields[vol.Optional(CONF_CANTONAL_LEVIES_VAT_EXEMPT, default=exempt)] = _cantonal_selector(cantonal)
        fields[
            vol.Required(
                CONF_NATIONAL_LEVIES_RP,
                default=current.get(CONF_NATIONAL_LEVIES_RP, DEFAULT_NATIONAL_LEVIES_RP),
            )
        ] = vol.Coerce(float)
        fields[vol.Required(CONF_VAT_PERCENT, default=current.get(CONF_VAT_PERCENT, DEFAULT_VAT_PERCENT))] = vol.Coerce(
            float
        )
        fields[
            vol.Required(
                CONF_VAT_EXEMPT_LEVIES_RP,
                default=current.get(CONF_VAT_EXEMPT_LEVIES_RP, DEFAULT_VAT_EXEMPT_LEVIES_RP),
            )
        ] = vol.Coerce(float)
        if selectable:
            fields[
                vol.Optional(
                    CONF_MUNICIPAL_LEVY_VAT_EXEMPT_RP,
                    default=current.get(CONF_MUNICIPAL_LEVY_VAT_EXEMPT_RP, DEFAULT_MUNICIPAL_LEVY_VAT_EXEMPT_RP),
                )
            ] = vol.All(vol.Coerce(float), vol.Range(min=0))
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(fields),
            errors=errors,
            description_placeholders=placeholders,
        )

    @staticmethod
    def _new_unique_id(data: dict[str, Any]) -> str:
        return _unique_id(
            data[CONF_OPERATOR_ID], data.get(CONF_MUNICIPALITY, ""), data[CONF_ENERGY_PRODUCT], data[CONF_GRID_PRODUCT]
        )

    def _save(self, new_data: dict[str, Any], options: dict[str, Any]) -> ConfigFlowResult:
        entry = self.config_entry
        if new_data != dict(entry.data):
            self.hass.config_entries.async_update_entry(
                entry,
                data=new_data,
                unique_id=self._new_unique_id(new_data),
                title=_entry_title(
                    self.hass,
                    new_data[CONF_OPERATOR_NAME],
                    new_data.get(CONF_MUNICIPALITY, ""),
                    new_data[CONF_ENERGY_PRODUCT],
                ),
            )
            # The chosen products feed the combined-price sensors, the
            # base-fee defaults, the device name and the high-tariff binary
            # sensor: a reload applies them all.
            self.hass.config_entries.async_schedule_reload(entry.entry_id)
        return self.async_create_entry(title="", data=options)

    async def async_step_access(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The key and the metering point number, where a chosen product
        needs them. A stored key stays when its field is left empty."""
        assert self._pending is not None
        new_data, options = self._pending
        errors: dict[str, str] = {}
        if user_input is not None:
            access, error = await _async_check_access(self.hass, user_input, new_data, self._access_components)
            if error is None:
                return self._save({**new_data, **access}, options)
            errors["base"] = error
        typed = (user_input or {}).get(CONF_METERING_CODE)
        return self.async_show_form(
            step_id="access",
            data_schema=_access_schema(typed or new_data.get(CONF_METERING_CODE, ""), CONF_ACCESS_KEY in new_data),
            errors=errors,
            description_placeholders={"operator": new_data[CONF_OPERATOR_NAME]},
        )
