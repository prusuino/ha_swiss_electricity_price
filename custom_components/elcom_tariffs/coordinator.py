"""DataUpdateCoordinator for a Swiss grid operator's machine-readable tariff file.

Every Swiss grid operator's tariff file follows the same standardized format
(the VSE API Definition), so this parsing logic works for any operator, not
just one specific utility — only the resolved download URL differs per
operator, see directory.py.

Time-of-day handling: the coordinator only fetches and parses the tariff
file (every 24 h — tariffs change once a year). Which time window is
currently active is NOT frozen into the fetched data; the entities resolve
it against the current time on every read via current_rate(), and the
coordinator arms a point-in-time timer at the next window boundary (e.g.
22:00 and 06:00) that pushes the already-fetched data to every entity
again, so a high/low switch shows up at the minute it happens rather than
at the next 24 h fetch.

Validity periods: operators commonly keep more than one year's tariffs in
one file (next year's appended to this year's). Only the records valid
today are parsed, see tariff_period.py; on the day another set applies
(New Year, typically) it is selected at midnight from the file as last
read, without asking the operator, and the file is read again later. The
price curve looks past that day with the set that applies then.

A read that fails leaves the entities on the file as last read — its
tariffs are published for a period, a year as a rule, and do not change
because the operator's server is down — and is repeated after a quarter
of an hour, then at growing intervals.
"""
from __future__ import annotations

import json
import logging
import random
from collections.abc import Iterable
from datetime import date, datetime, timedelta, timezone
from typing import Any

from aiohttp import ClientSession, ClientTimeout

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_point_in_time
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CONF_ACCESS_KEY,
    CONF_CANTONAL_LEVIES,
    CONF_ENERGY_PRODUCT,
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
    CONF_NATIONAL_LEVIES_YEAR,
    CONF_NEXT_PERIOD_NOTIFIED,
    CONF_OPERATOR_ID,
    CONF_OPERATOR_NAME,
    CONF_TARIFF_URL,
    CONF_URL_IS_MANUAL,
    DEFAULT_MANUAL_HIGH_FROM,
    DEFAULT_MANUAL_HIGH_TO,
    DEFAULT_MANUAL_HIGH_WEEKDAYS,
    DEFAULT_NATIONAL_LEVIES_RP,
    DOMAIN,
    NATIONAL_LEVIES_RP,
    OPERATOR_REQUEST_HEADERS,
    UPDATE_INTERVAL_HOURS,
)
from .directory import (
    async_fetch_grid_working_prices,
    async_fetch_operator_url,
    async_other_tariff_urls,
    async_resolve_tariff_url,
    grid_contains_levies,
)
from .dynamic_prices import (
    COMPONENTS,
    LEVEL_DYNAMIC,
    AccessDenied,
    async_fetch_meter_slots,
    async_fetch_slots,
    correct_tariff_types,
    dynamic_url,
    is_dynamic,
    merge_slots,
    needs_access,
    next_read_delay,
    shared_address,
    slot_at,
    standard_applies,
    standard_product_name,
    standard_rule,
)
from .localization import t
from .municipal_levy import applied_text, assign_keys, choice_records, is_levy_product, needs_choice, record_labels
from .municipal_levy import resolve as resolve_municipal_levy
from .tariff_period import (
    is_secondary_meter_fee,
    name_in_set,
    next_selection_change,
    parse_iso_date,
    records_ahead,
    select_current_tariffs,
    select_upcoming_tariffs,
    tariff_validity_end,
    with_records_ahead,
)

_LOGGER = logging.getLogger(__name__)

MONTH_ABBR = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
WEEKDAY_ABBR = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]

_MINUTES_PER_DAY = 24 * 60

# After a read of the tariff file that failed: the wait until the next one,
# doubled with every further failure up to the last figure.
_RETRY_FIRST = timedelta(minutes=15)
_RETRY_LAST = timedelta(hours=4)
# While the file holds no tariffs for today (the operator has not replaced
# last year's yet), it is looked at more often than once a day.
_OUTDATED_INTERVAL = timedelta(hours=6)
# From this month on, next year's registration is looked up: operators
# have to publish next year's tariffs by 31 August.
_NEXT_YEAR_FROM_MONTH = 8

# What reading a record of a file that does not follow the format raises.
# ValueError covers time windows whose from/to are not HH:MM strings
# (int() in _parse_hhmm raises it).
_MALFORMED = (KeyError, AttributeError, TypeError, IndexError, ValueError)

# The VSE format prescribes English two-letter weekday abbreviations, but
# a share of operators writes German ones — "So" for Sunday above all,
# found in 6 of the first 22 files surveyed in 11/2026 — and the file
# then has no window at all on those days, so the price fell back to the
# levies alone every Sunday. Spellings per language, canonical index 0..6
# (Monday..Sunday); "Di" and "Do" are ambiguous (German Tuesday/Thursday,
# French Sunday / Italian Sunday) and are resolved by the language that
# recognises most of the product's weekday tokens.
_WEEKDAY_SPELLINGS: dict[str, dict[str, int]] = {
    "en": {"mo": 0, "tu": 1, "we": 2, "th": 3, "fr": 4, "sa": 5, "su": 6,
           "mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6},
    "de": {"mo": 0, "di": 1, "mi": 2, "do": 3, "fr": 4, "sa": 5, "so": 6},
    "fr": {"lu": 0, "ma": 1, "me": 2, "je": 3, "ve": 4, "sa": 5, "di": 6},
    "it": {"lu": 0, "ma": 1, "me": 2, "gi": 3, "ve": 4, "sa": 5, "do": 6},
}
_MONTH_SPELLINGS: dict[str, int] = {
    **{m.lower(): i for i, m in enumerate(MONTH_ABBR)},
    "mär": 2, "mrz": 2, "mai": 4, "okt": 9, "dez": 11,  # de
    "fév": 1, "fev": 1, "avr": 3, "juin": 5, "juil": 6, "aoû": 7, "aou": 7, "déc": 11,  # fr
    "gen": 0, "mag": 4, "giu": 5, "lug": 6, "ago": 7, "set": 8, "ott": 9, "dic": 11,  # it
}


def _weekday_tokens(raw: list[Any] | None) -> list[str]:
    return [str(t).strip().rstrip(".").lower() for t in (raw or []) if str(t).strip()]


def weekday_language(windows: list[dict[str, Any]]) -> str:
    """The spelling that recognises most of the weekday tokens across all
    of a product's windows — judged over the whole product, since a single
    window such as ["Sa", "Di"] is ambiguous on its own. Ties go to
    English, then German (dict order)."""
    tokens = [t for w in windows for t in _weekday_tokens(w.get("weekdays"))]
    scores = {lang: sum(1 for t in tokens if t in table) for lang, table in _WEEKDAY_SPELLINGS.items()}
    return max(_WEEKDAY_SPELLINGS, key=lambda lang: scores[lang])


def normalize_weekdays(raw: list[Any] | None, language: str = "en") -> list[str] | None:
    """Weekday tokens as the file spells them -> canonical WEEKDAY_ABBR
    list, or None when the window applies to every day (empty, "all", or
    a spelling nobody recognises — a window must not silently vanish).
    `language` (see weekday_language) decides the ambiguous tokens."""
    tokens = _weekday_tokens(raw)
    if not tokens or any(t in ("all", "alle", "tous", "tutti", "*") for t in tokens):
        return None
    preferred = language if language in _WEEKDAY_SPELLINGS else "en"
    days: set[int] = set()
    for token in tokens:
        if token in _WEEKDAY_SPELLINGS[preferred]:
            days.add(_WEEKDAY_SPELLINGS[preferred][token])
            continue
        for table in _WEEKDAY_SPELLINGS.values():
            if token in table:
                days.add(table[token])
                break
        else:
            _LOGGER.debug("Unknown weekday spelling %r in tariff window; window applies to all days", token)
            return None
    return [WEEKDAY_ABBR[i] for i in sorted(days)]


def normalize_months(raw: list[Any] | None) -> list[str] | None:
    """Month tokens as the file spells them -> canonical MONTH_ABBR list,
    or None when the window applies all year (or a spelling is unknown)."""
    if not raw:
        return None
    months: set[int] = set()
    for token in raw:
        key = str(token).strip().rstrip(".").lower()
        index = _MONTH_SPELLINGS.get(key, _MONTH_SPELLINGS.get(key[:3]))
        if index is None:
            _LOGGER.debug("Unknown month spelling %r in tariff window; window applies all year", token)
            return None
        months.add(index)
    return [MONTH_ABBR[i] for i in sorted(months)] if len(months) < 12 else None


def manual_issue_id(entry: ConfigEntry) -> str:
    """Repair-issue id raised for a manual entry once the operator's own
    tariff file starts working (see ElcomManualTariffCoordinator)."""
    return f"manual_link_available_{entry.entry_id}"


def selection_issue_id(entry: ConfigEntry) -> str:
    """Repair-issue id raised when the chosen product or municipality is
    no longer in the operator's file (see _async_check_selection)."""
    return f"selection_missing_{entry.entry_id}"


def levy_issue_id(entry: ConfigEntry) -> str:
    """Repair-issue id raised when the file lists several municipal levies
    for the chosen municipality and nothing tells which one applies (see
    _async_check_municipal_levy)."""
    return f"municipal_levy_ambiguous_{entry.entry_id}"


def percent_issue_id(entry: ConfigEntry) -> str:
    """Repair-issue id raised when the file gives the municipal levy of the
    chosen municipality as a percentage only (see
    _async_check_percent_levy)."""
    return f"municipal_levy_percent_{entry.entry_id}"


def national_levies_issue_id(entry: ConfigEntry) -> str:
    """Repair-issue id raised when the entry's national levies contradict
    what the operator reported to ElCom (see async_check_national_levies)."""
    return f"national_levies_{entry.entry_id}"


# No energy or grid rate of a Swiss tariff comes near this; the files that
# exceed it have one rate ten times its neighbours (a slipped decimal point).
IMPLAUSIBLE_RP_KWH = 60.0


def implausible_issue_id(entry: ConfigEntry) -> str:
    """Repair-issue id raised when a rate of the entry's energy or grid
    product is implausibly high in the file (see _async_check_plausible)."""
    return f"price_implausible_{entry.entry_id}"


def shared_issue_id(entry: ConfigEntry) -> str:
    """Repair-issue id raised when the file gives the entry's dynamic
    product the address of another product, so that its prices cannot be
    told (see _async_check_shared_address)."""
    return f"dynamic_address_shared_{entry.entry_id}"


def percent_levy_note(levy: dict[str, Any] | None) -> str | None:
    """The operator's wording of a municipal levy that the file carries
    without an amount: price and base price are zero and the comment names
    a percentage ("Konzessionsgebühren auf Netznutzung: Hochdorf 8,5%").
    Such a levy is charged on the bill but cannot be added to a price per
    kWh from the file alone."""
    if not levy or levy.get("rp_kwh") or levy.get("base_price_chf"):
        return None
    comment = str(levy.get("comment") or "")
    return comment if "%" in comment else None


def _parse_hhmm(value: str) -> int:
    """HH:MM -> minutes since midnight. "24:00" is accepted as end of day
    (1440), which the window math below treats like "00:00"."""
    h, m = (int(x) for x in value.split(":"))
    return h * 60 + m


def _time_in_window(now_min: int, from_min: int, to_min: int) -> bool:
    if from_min == 0 and to_min == 0:
        return True
    if from_min <= to_min:
        return from_min <= now_min < to_min
    return now_min >= from_min or now_min < to_min


def _current_window(windows: list[dict[str, Any]], now: datetime) -> dict[str, Any] | None:
    weekday = WEEKDAY_ABBR[now.weekday()]
    month = MONTH_ABBR[now.month - 1]
    now_min = now.hour * 60 + now.minute
    for w in windows:
        weekdays = w.get("weekdays")
        if weekdays and weekday not in weekdays:
            continue
        months = w.get("months")
        if months and month not in months:
            continue
        if _time_in_window(now_min, w["from_min"], w["to_min"]):
            return w
    # No window covers this moment — the operator's file leaves a gap
    # (a seasonal set missing a season, a weekday set missing a day).
    # The product's lowest rate is the least wrong answer: off-peak is
    # what operators leave implicit, and a price of zero would be worse.
    return min(windows, key=lambda w: w["rp_kwh"]) if windows else None


def current_rate(product: dict[str, Any], now: datetime) -> tuple[float | None, str | None]:
    """The (Rp/kWh, level key) of a parsed product that applies at `now`,
    or (None, None) when none of its windows covers that moment. Evaluated
    by the entities on every read — never cached in coordinator data.

    A dynamic product (see dynamic_prices.py) has no windows: its rate is
    the one the operator published for the quarter of an hour, and there
    is none while that has not been read.

    A product carries the one that takes its place when the file's next
    set applies (`following`), so a moment beyond New Year has next
    year's rate."""
    following = product.get("following")
    if following and now >= following["from"]:
        product = following["product"]
    if product.get("dynamic"):
        slot = slot_at(product.get("slots") or [], now)
        if slot:
            return slot["rp_kwh"], LEVEL_DYNAMIC
        standard = standard_in_force(product, now)
        return current_rate(standard["product"], now) if standard else (None, None)
    active = _current_window(product.get("windows", []), now)
    if active is None:
        return None, None
    if product.get("seasonal"):
        # Rates that change with the season: high and low are the highest
        # and the lowest rate of this month, not of the whole year.
        rates = rates_in_month(product, now.month)
        if active["rp_kwh"] in rates:
            return active["rp_kwh"], _price_level(rates, active["rp_kwh"])
    return active["rp_kwh"], active["level"]


def rates_in_month(product: dict[str, Any], month: int) -> list[float]:
    """The distinct rates (Rp/kWh, ascending) of the product's windows
    that apply in the month (1-12). Every rate of the product where no
    window applies in it (a file that leaves a season out)."""
    windows = product.get("windows") or []
    abbr = MONTH_ABBR[month - 1]
    rates = {w["rp_kwh"] for w in windows if not w.get("months") or abbr in w["months"]}
    return sorted(rates or {w["rp_kwh"] for w in windows})


def level_rate(product: dict[str, Any], key: str, when: datetime) -> float | None:
    """The product's high or low reference rate (`high_rp_kwh` /
    `low_rp_kwh`): the fixed one, or for rates that change with the season
    the highest or lowest of the month of `when`. A season with one rate
    has that rate at both levels. None for a product with one rate."""
    fixed: float | None = product.get(key)
    if fixed is None or not product.get("seasonal"):
        return fixed
    rates = rates_in_month(product, when.month)
    return rates[-1] if key == "high_rp_kwh" else rates[0]


def standard_in_force(product: dict[str, Any], now: datetime) -> dict[str, Any] | None:
    """For a dynamic product without a published price at `now`: the
    operator's standard product that applies in its place (`name`,
    `product`), where the operator has such a rule and its hour has passed
    (see dynamic_prices.standard_applies). None otherwise, and None while
    the price of that moment is known."""
    standard = product.get("standard")
    if not product.get("dynamic") or not standard or slot_at(product.get("slots") or [], now):
        return None
    return standard if standard_applies(now, product.get("read_at"), standard["hour"]) else None


def next_switch_time(products: Iterable[dict[str, Any]], now: datetime) -> datetime:
    """The next wall-clock moment at which the active window of any of the
    given products can change: the earliest from/to boundary after `now`.
    Midnight is always included, since weekday- or month-restricted windows
    switch there without any from/to boundary of their own. A dynamic
    product the entry is set to can change at every quarter of an hour."""
    boundaries = {0}
    for product in products:
        if product.get("dynamic_active"):
            boundaries.update(range(0, _MINUTES_PER_DAY, 15))
        following = (product.get("following") or {}).get("product") or {}
        for w in (*product.get("windows", []), *following.get("windows", [])):
            boundaries.add(w["from_min"] % _MINUTES_PER_DAY)
            boundaries.add(w["to_min"] % _MINUTES_PER_DAY)
    candidates = []
    for minute in boundaries:
        candidate = now.replace(hour=minute // 60, minute=minute % 60, second=0, microsecond=0, fold=0)
        repeated = candidate.replace(fold=1)
        if _instant(candidate) <= _instant(now) < _instant(repeated):
            # The hour that comes twice in autumn: this is its second time.
            candidate = repeated
        if _instant(candidate) <= _instant(now):
            candidate = candidate.replace(fold=0) + timedelta(days=1)
        candidates.append(candidate)
    return min(candidates, key=_instant)


def _instant(moment: datetime) -> datetime:
    """A local time as a point in time that can be compared across a clock
    change (two times of one zone are compared by the clock on the wall)."""
    return moment.astimezone(timezone.utc) if moment.tzinfo is not None else moment


def is_priced(record: dict[str, Any]) -> bool:
    """True for an energy or grid record a price can be worked out for:
    it has price windows that are not all zero, or it is a dynamic product
    that names the address of its prices."""
    raw_windows = (record.get("prices") or {}).get("energy") or []
    if raw_windows and any(w.get("price") for w in raw_windows):
        return True
    return is_dynamic(record) and dynamic_url(record) is not None


def _price_level(all_prices: list[float], price: float) -> str:
    """Canonical (language-independent) tariff-level key. Translate for
    display via localization.tariff_level_text."""
    if len(set(all_prices)) <= 1:
        return "flat"
    if price >= max(all_prices):
        return "high"
    if price <= min(all_prices):
        return "low"
    return "medium"


def _in_chf(prices: list[float]) -> list[float]:
    """The prices of a product that has values above 3, all in CHF/kWh.
    Those above 3 are Rp/kWh. Each of the others is read the way that
    brings it closer to them: one operator entered a single window in Rp
    and the rest in CHF (0.1644 next to 10.62), another a whole product
    in Rp with rates on both sides of 3 (2.85 and 3.15)."""
    certain = sorted(p for p in prices if p > 3)
    reference = certain[len(certain) // 2]

    def distance(rappen: float) -> float:
        return max(rappen, reference) / min(rappen, reference)

    return [
        round(p / 100, 6) if p > 3 or (p > 0 and distance(p) <= distance(p * 100)) else p
        for p in prices
    ]


def _windows_in_use(raw_windows: list[dict[str, Any]], language: str) -> list[dict[str, Any]]:
    """The windows of a product that apply at some moment of the year, in
    their order. Where several cover a moment the first one applies (see
    _current_window); one that earlier windows cover entirely never does,
    and is left out. All of them when none would be left."""
    if len(raw_windows) < 2:
        return raw_windows
    parsed = [
        (
            _parse_hhmm(w["from"]),
            _MINUTES_PER_DAY if _parse_hhmm(w["to"]) == _MINUTES_PER_DAY - 1 else _parse_hhmm(w["to"]),
            normalize_weekdays(w.get("weekdays"), language),
            normalize_months(w.get("months")),
        )
        for w in raw_windows
    ]
    # The first window can only change where a window starts or ends.
    minutes = sorted({0} | {edge % _MINUTES_PER_DAY for start, end, _weekdays, _months in parsed for edge in (start, end)})
    months: list[str | None] = [*MONTH_ABBR] if any(own for *_rest, own in parsed) else [None]
    used: set[int] = set()
    for month in months:
        for weekday in WEEKDAY_ABBR:
            for minute in minutes:
                for index, (start, end, weekdays, own) in enumerate(parsed):
                    if weekdays and weekday not in weekdays:
                        continue
                    if own and month not in own:
                        continue
                    if _time_in_window(minute, start, end):
                        used.add(index)
                        break
    return [w for index, w in enumerate(raw_windows) if index in used] or raw_windows


def _storage_refund(raw: Any) -> float:
    """The `prices.refundStorage` figure of a grid product in CHF/kWh, 0
    without one. Entered in Rp/kWh by some (above 3, as with the prices)."""
    price = raw.get("price") if isinstance(raw, dict) else None
    if not isinstance(price, (int, float)) or isinstance(price, bool) or price <= 0:
        return 0
    return round(price / 100, 6) if price > 3 else price


def _power_windows(raw: Any, language: str) -> list[dict[str, Any]]:
    """The power price windows of a grid product (`prices.power`), those
    with a number as price; a single record is read as one window."""
    records = [raw] if isinstance(raw, dict) else raw if isinstance(raw, list) else []
    return [
        {
            "from": w.get("from"),
            "to": w.get("to"),
            "weekdays": normalize_weekdays(w.get("weekdays"), language) or ["all"],
            "months": normalize_months(w.get("months")),
            "chf_kw": w["price"],
            "unit": w.get("priceUnit"),
        }
        for w in records
        if isinstance(w, dict) and isinstance(w.get("price"), (int, float)) and not isinstance(w.get("price"), bool)
    ]


async def async_fetch_raw_tariffs(hass: HomeAssistant, json_url: str) -> dict[str, Any]:
    """Fetch the tariff JSON from an already-resolved direct URL."""
    session = async_get_clientsession(hass)
    async with session.get(json_url, headers=OPERATOR_REQUEST_HEADERS, timeout=ClientTimeout(total=25)) as resp:
        resp.raise_for_status()
        body = await resp.read()
    return decode_tariff_file(body)


def decode_tariff_file(body: bytes) -> dict[str, Any]:
    """Parse an operator's file. The format is JSON, hence UTF-8, but a
    few operators export it in a Windows code page (two Romandy utilities
    in the 11/2026 survey), which otherwise fails on the first accent."""
    try:
        text = body.decode("utf-8-sig")
    except UnicodeDecodeError:
        _LOGGER.warning("Tariff file is not UTF-8, reading it as Windows-1252")
        text = body.decode("cp1252", errors="replace")
    documents = _json_documents(text)
    data: dict[str, Any] = documents[0]
    if not isinstance(data, dict):
        # A list, a text or a number: JSON, but not a tariff file.
        raise ValueError("the address returns JSON that is not a tariff file")
    if len(documents) > 1:
        # IWB (12/2026) writes next year's file and this year's one after
        # the other into one file, each a complete document of its own.
        # Their records are joined; the one valid today is picked later,
        # as for a single file holding both years.
        _LOGGER.debug("Tariff file holds %s JSON documents, joining their records", len(documents))
        data = dict(data)
        for extra in documents[1:]:
            if not isinstance(extra, dict):
                continue
            for key, value in extra.items():
                if isinstance(value, list) and isinstance(data.get(key), list):
                    data[key] = [*data[key], *value]
                else:
                    data.setdefault(key, value)
    if isinstance(data, dict):
        correct_tariff_types(data.get("tariffs"))
    return data


def _json_documents(text: str) -> list[Any]:
    """All JSON documents in the text, one after the other. Almost always
    one; json.loads refuses a second one with "Extra data"."""
    decoder = json.JSONDecoder()
    documents: list[Any] = []
    index = 0
    end = len(text)
    while True:
        while index < end and text[index].isspace():
            index += 1
        if index >= end:
            break
        document, index = decoder.raw_decode(text, index)
        documents.append(document)
    if not documents:
        # Same error an empty file gave before.
        json.loads(text)
    return documents


class _ElcomBaseCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Shared by both coordinators: per-entry naming, and the timer that
    re-pushes the fetched data to the entities at every window boundary."""

    # Always created for an entry (see __init__), never without one.
    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, update_interval: timedelta) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN} {entry.title}",
            update_interval=update_interval,
            config_entry=entry,
        )
        self._unsub_switch_timer: CALLBACK_TYPE | None = None

    async def _async_fetch_data(self) -> dict[str, Any]:
        raise NotImplementedError

    def _switch_products(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        """The parsed products whose windows decide when the timer fires."""
        raise NotImplementedError

    def _data_expired(self, data: dict[str, Any]) -> bool:
        """True when another set of the fetched records applies now, so
        that pushing the data to the entities again is not enough."""
        return False

    @callback
    def _async_period_changed(self) -> None:
        """Called at the midnight _data_expired() turns true."""

    @callback
    def _async_follow_national_levies(self) -> None:
        """In a new year: national levies left at the official amount of
        the year before take the new official amount, once — what the
        customer sets afterwards stays."""
        entry = self.config_entry
        year = dt_util.now().year
        checked = entry.data.get(CONF_NATIONAL_LEVIES_YEAR, min(NATIONAL_LEVIES_RP))
        if year <= checked:
            return
        from .levies import national_levies_in  # levies.py imports from this module

        old = entry.options.get(CONF_NATIONAL_LEVIES_RP, DEFAULT_NATIONAL_LEVIES_RP)
        new = national_levies_in(entry, year)
        options = dict(entry.options)
        if new != old:
            options[CONF_NATIONAL_LEVIES_RP] = new
            _LOGGER.info("%s: national levies changed from %s to %s Rp/kWh for %s", entry.title, old, new, year)
        self.hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_NATIONAL_LEVIES_YEAR: year}, options=options
        )

    async def _async_update_data(self) -> dict[str, Any]:
        self._async_follow_national_levies()
        data = await self._async_fetch_data()
        self._async_arm_switch_timer(data)
        return data

    @callback
    def _async_arm_switch_timer(self, data: dict[str, Any]) -> None:
        self._async_drop_switch_timer()
        when = next_switch_time(self._switch_products(data), dt_util.now())
        self._unsub_switch_timer = async_track_point_in_time(self.hass, self._async_switch_fired, when)

    @callback
    def _async_switch_fired(self, _now: datetime) -> None:
        """A window boundary was reached: rewrite every entity's state from
        the already-fetched data (no network), then arm the next one."""
        self._unsub_switch_timer = None
        self._async_follow_national_levies()
        if self.data is not None and self._data_expired(self.data):
            self._async_period_changed()
            return
        self.async_update_listeners()
        if self.data is not None:
            self._async_arm_switch_timer(self.data)

    @callback
    def _async_drop_switch_timer(self) -> None:
        if self._unsub_switch_timer is not None:
            self._unsub_switch_timer()
            self._unsub_switch_timer = None

    @callback
    def async_cancel_switch_timer(self) -> None:
        """Registered with entry.async_on_unload so no timer outlives the entry."""
        self._async_drop_switch_timer()


class ElcomTariffCoordinator(_ElcomBaseCoordinator):
    """Resolves the operator's tariff file URL (periodically, in case it
    changes) and fetches/parses the tariff data."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, entry, timedelta(hours=UPDATE_INTERVAL_HOURS))
        # The published quarter-hour prices of the dynamic products this
        # entry is set to, by (address, component). They outlive the daily
        # read of the tariff file, which builds the products anew.
        self._dynamic_store: dict[tuple[str, str], list[dict[str, Any]]] = {}
        self._dynamic_failed: set[tuple[str, str]] = set()
        self._dynamic_denied = False
        self._dynamic_read_at: dict[tuple[str, str], datetime] = {}
        # The tariff file as last read (`raw`), with where and when.
        self._file: dict[str, Any] | None = None
        self._failures = 0
        # Next year's records out of the file registered for next year.
        self._ahead: list[dict[str, Any]] = []
        # What has been logged about the file, so that it is said once.
        self._selection_logged = "current"
        # Whether the file's grid prices contain the national levies, from
        # the comparison with ElCom at the start; None when it tells nothing.
        self._levies_in_grid: bool | None = None
        self._unreadable_logged: list[str] = []
        self._unsub_dynamic_timer: CALLBACK_TYPE | None = None

    def _switch_products(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        return [*data.get("energy", {}).values(), *data.get("grid", {}).values()]

    def _dynamic_products(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        """The dynamic products among the two this entry is set to. The
        operator's other dynamic products are never read."""
        entry_data = self.config_entry.data
        chosen = (
            data.get("energy", {}).get(entry_data.get(CONF_ENERGY_PRODUCT) or ""),
            data.get("grid", {}).get(entry_data.get(CONF_GRID_PRODUCT) or ""),
        )
        return [product for product in chosen if product and product.get("dynamic")]

    @staticmethod
    def _standard_product(data: dict[str, Any], product: dict[str, Any]) -> dict[str, Any] | None:
        """The operator's standard product that applies while this dynamic
        product's prices are missing, where the operator has such a rule
        (see dynamic_prices._STANDARD_RULES) and the file holds the product."""
        rule = standard_rule(product.get("dynamic_url"))
        if rule is None:
            return None
        component = product["dynamic_component"]
        group = data.get("energy" if component == "electricity" else "grid", {})
        own = next((name for name, candidate in group.items() if candidate is product), None)
        if own is None:
            return None
        fixed = [name for name, candidate in group.items() if not candidate.get("dynamic") and candidate.get("windows")]
        name = standard_product_name(rule, component, own, fixed)
        return {"name": name, "hour": rule["hour"], "product": group[name]} if name else None

    async def _async_read_dynamic(self, data: dict[str, Any]) -> None:
        """Read the quarter-hour prices of the entry's dynamic products
        and hand them to the products. A read that fails keeps what is
        known: the prices of the hours ahead were published before. It is
        logged once, and once more when the prices are back. A product
        that shares its address with another one is not read: the answer
        may well be the other one's prices. Where the operator refuses the
        customer's key, a new one is asked for."""
        now = dt_util.now()
        denied = False
        session = async_get_clientsession(self.hass)
        for product in self._readable_dynamic_products(data):
            key = (product["dynamic_url"], product["dynamic_component"])
            problem: str | None = None
            fresh: list[dict[str, Any]] = []
            try:
                if product.get("dynamic_access"):
                    fresh = await self._async_fetch_with_access(session, key[1], now)
                else:
                    fresh = await async_fetch_slots(session, key[0], key[1], now, OPERATOR_REQUEST_HEADERS)
            except AccessDenied as err:
                problem = str(err)
                denied = True
            except Exception as err:  # noqa: BLE001 - any failure means "keep the prices already known"
                problem = f"{type(err).__name__}: {err}"
            else:
                if not fresh:
                    problem = f"the answer holds no {key[1]} price per kWh"
            self._dynamic_store[key] = merge_slots(self._dynamic_store.get(key, []), fresh, now)
            if problem is not None:
                if key not in self._dynamic_failed:
                    self._dynamic_failed.add(key)
                    _LOGGER.warning("%s: dynamic prices could not be read from %s (%s)", self.config_entry.title, key[0], problem)
            elif key in self._dynamic_failed:
                self._dynamic_failed.discard(key)
                _LOGGER.info("%s: dynamic prices are being read again from %s", self.config_entry.title, key[0])
            self._dynamic_read_at[key] = now
        self._dynamic_denied = denied
        if denied:
            self.config_entry.async_start_reauth(self.hass)
        self._apply_dynamic(data)

    async def _async_fetch_with_access(self, session: ClientSession, component: str, now: datetime) -> list[dict[str, Any]]:
        """The prices of the entry's metering point. An entry without a
        key is one whose product came to need it with a new file."""
        entry_data = self.config_entry.data
        access_key, metering_code = entry_data.get(CONF_ACCESS_KEY), entry_data.get(CONF_METERING_CODE)
        if not access_key or not metering_code:
            raise AccessDenied("the operator's key and the metering point number are missing")
        return await async_fetch_meter_slots(session, component, now, access_key, metering_code, OPERATOR_REQUEST_HEADERS)

    def _readable_dynamic_products(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        return [product for product in self._dynamic_products(data) if not product.get("dynamic_shared")]

    @callback
    def _apply_dynamic(self, data: dict[str, Any]) -> None:
        """Hand the prices read so far to the entry's dynamic products."""
        for product in self._dynamic_products(data):
            product["dynamic_active"] = True
            if product.get("dynamic_shared"):
                continue
            key = (product["dynamic_url"], product["dynamic_component"])
            product["slots"] = self._dynamic_store.get(key, [])
            product["read_at"] = self._dynamic_read_at.get(key)
            product["standard"] = self._standard_product(data, product)

    @callback
    def _async_arm_dynamic_timer(self, data: dict[str, Any]) -> None:
        """Plan the next read of the dynamic prices; no timer for an entry
        without a dynamic product. A few seconds chosen at random keep the
        installations from asking the operator all at the same moment."""
        self._async_cancel_dynamic_timer()
        products = self._readable_dynamic_products(data)
        if not products:
            return
        now = dt_util.now()
        delay = min(
            next_read_delay(product.get("slots") or [], now) if product.get("read_at") else timedelta(0)
            for product in products
        )
        if self._dynamic_denied:
            # Asking again with the same key is of little use; a new one
            # reloads the entry.
            delay = max(delay, timedelta(hours=1))
        when = now + delay + timedelta(seconds=random.uniform(5, 120))
        self._unsub_dynamic_timer = async_track_point_in_time(self.hass, self._async_dynamic_due, when)

    @callback
    def _async_dynamic_due(self, _now: datetime) -> None:
        self._unsub_dynamic_timer = None
        self.config_entry.async_create_background_task(
            self.hass, self._async_dynamic_refresh(), name=f"{DOMAIN} dynamic prices"
        )

    async def _async_dynamic_refresh(self) -> None:
        """Between two reads of the tariff file: fetch the dynamic prices
        again and push them to the entities."""
        await self._async_read_dynamic(self.data)
        # The data may have been replaced while the answer was awaited.
        data = self.data
        self._apply_dynamic(data)
        self.async_update_listeners()
        self._async_arm_switch_timer(data)
        self._async_arm_dynamic_timer(data)

    @callback
    def _async_cancel_dynamic_timer(self) -> None:
        if self._unsub_dynamic_timer is not None:
            self._unsub_dynamic_timer()
            self._unsub_dynamic_timer = None

    @callback
    def async_cancel_switch_timer(self) -> None:
        """Registered with entry.async_on_unload so no timer outlives the entry."""
        super().async_cancel_switch_timer()
        self._async_cancel_dynamic_timer()

    def _data_expired(self, data: dict[str, Any]) -> bool:
        changes: str | None = data.get("selection_changes")
        return changes is not None and dt_util.now().date() >= date.fromisoformat(changes)

    @callback
    def _async_period_changed(self) -> None:
        """Another set of records applies from this midnight on. It is
        selected from the file as last read: every installation reaches
        this moment in the same second, and an operator that cannot answer
        them all must not leave them without a price. The file itself is
        read again some time later in the day, or within minutes when it
        holds nothing for the new period."""
        assert self._file is not None
        try:
            data = self._build_data(self._file)
        except UpdateFailed as err:
            _LOGGER.debug("%s: nothing usable in the file as last read (%s), reading it again", self.config_entry.title, err)
            self.hass.async_create_task(self.async_request_refresh())
            return
        self._apply_dynamic(data)
        outdated = data["tariff_selection"] == "expired"
        self.update_interval = timedelta(seconds=random.uniform(30, 600) if outdated else random.uniform(3600, 82800))
        self._async_arm_switch_timer(data)
        self._async_arm_dynamic_timer(data)
        self.async_set_updated_data(data)

    async def _async_fetch_from_registration(self, registered_url: str) -> tuple[str, dict[str, Any]]:
        """Resolve a registered URL and fetch the file behind it. If that
        fails, fall back once to the URL the operator registered for NEXT
        year (if any, and if different): from autumn on, many operators
        have already reported next year's link — often the only one that
        still works once they have moved this year's file — and that file
        typically carries the current year's tariffs as well. The fallback
        is used for this fetch only; the stored registration is left alone
        and re-checked on the next cycle as usual."""
        try:
            json_url = await async_resolve_tariff_url(self.hass, registered_url)
            return json_url, await async_fetch_raw_tariffs(self.hass, json_url)
        except Exception as err:  # noqa: BLE001 - try next year's registration before giving up
            if self.config_entry.data.get(CONF_URL_IS_MANUAL):
                raise
            try:
                next_year_url = await async_fetch_operator_url(
                    self.hass, self.config_entry.data[CONF_OPERATOR_ID], dt_util.now().year + 1
                )
            except Exception as directory_err:  # noqa: BLE001 - the directory is down: report the original problem
                _LOGGER.debug("Next-year registration lookup failed: %s", directory_err)
                raise err from None
            if not next_year_url or next_year_url == registered_url:
                raise
            _LOGGER.debug(
                "Registered URL %s not usable (%s), trying next year's registration %s",
                registered_url,
                err,
                next_year_url,
            )
            json_url = await async_resolve_tariff_url(self.hass, next_year_url)
            return json_url, await async_fetch_raw_tariffs(self.hass, json_url)

    async def _async_refresh_registered_url(self) -> None:
        """Re-check ElCom's registry for this operator's current-year
        registration on every cycle — operators re-report annually, so the
        registered URL itself can change (e.g. switching hosting), not just
        the file it points to. Skipped entirely for a user-supplied manual
        URL override, which is never auto-corrected."""
        entry = self.config_entry
        if entry.data.get(CONF_URL_IS_MANUAL):
            return
        try:
            current_registered = await async_fetch_operator_url(self.hass, entry.data[CONF_OPERATOR_ID])
        except Exception as err:  # noqa: BLE001 - any failure here means "keep the existing registration"
            _LOGGER.debug("ElCom registry check skipped, directory unreachable: %s", err)
            return
        if not current_registered or current_registered == entry.data[CONF_TARIFF_URL]:
            return
        try:
            resolved = await async_resolve_tariff_url(self.hass, current_registered)
            await async_fetch_raw_tariffs(self.hass, resolved)
        except Exception as err:  # noqa: BLE001 - newly registered link doesn't work (yet), keep the old one
            _LOGGER.debug("Newly registered URL %s not usable yet, keeping the old one: %s", current_registered, err)
            return
        _LOGGER.info(
            "Operator's ElCom registration changed, switching to the new registered URL: %s",
            current_registered,
        )
        self.hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_TARIFF_URL: current_registered}
        )

    async def _async_fetch_data(self) -> dict[str, Any]:
        problem: str | None = None
        try:
            file = await self._async_read_file()
            data = self._build_data(file)
        except UpdateFailed as err:
            self._failures += 1
            wait = min(_RETRY_FIRST * 2 ** min(self._failures - 1, 10), _RETRY_LAST)
            self.update_interval = wait + timedelta(seconds=random.uniform(0, 120))
            if self._file is None:
                raise
            problem = str(err)
            data = self._build_data(self._file)
            if self._failures == 1:
                _LOGGER.warning("%s: %s; using the tariff file as last read", self.config_entry.title, problem)
        else:
            self._file = file
            if self._failures:
                _LOGGER.info("%s: the operator's tariff file is being read again", self.config_entry.title)
            self._failures = 0
            self.update_interval = (
                _OUTDATED_INTERVAL if data["tariff_selection"] == "expired" else timedelta(hours=UPDATE_INTERVAL_HOURS)
            )
        data["read_problem"] = problem
        await self._async_read_dynamic(data)
        self._async_arm_dynamic_timer(data)
        return data

    async def _async_read_file(self) -> dict[str, Any]:
        """The operator's tariff file as it is now (`raw`), with the
        address it is registered under, the one it was read from and when."""
        await self._async_refresh_registered_url()

        # Always re-discover the actual tariff-file link fresh on every
        # cycle rather than caching a once-resolved URL — the same
        # always-rediscover approach used for single-utility integrations.
        # This matters even when the registered URL itself hasn't changed:
        # an "auto-detect" operator's page can keep the same address while
        # the .json file it links to gets swapped for a new year, and a
        # cached link would just keep re-fetching stale content forever
        # without ever failing.
        registered_url = self.config_entry.data[CONF_TARIFF_URL]
        try:
            json_url, raw = await self._async_fetch_from_registration(registered_url)
        except Exception as err:
            # aiohttp's ClientResponseError carries the HTTP status in its
            # text, so a 403 (bot protection) reads differently from a
            # timeout or a DNS failure in the log.
            raise UpdateFailed(f"Operator tariff data unreachable: {err}") from err
        if not isinstance(raw, dict):
            raise UpdateFailed("Operator tariff data unreadable: not a tariff file")
        json_url, raw = await self._async_prefer_file_of_today(registered_url, json_url, raw)
        raw = await self._async_add_next_year(registered_url, json_url, raw)

        return {
            "registered_url": registered_url,
            "tariff_url": json_url,
            "read_at": dt_util.now().isoformat(),
            "raw": raw,
        }

    async def _async_prefer_file_of_today(
        self, registered_url: str, json_url: str, raw: dict[str, Any]
    ) -> tuple[str, dict[str, Any]]:
        """The file that has tariffs for today, where the registered page
        links one per year and the first one holds another year's."""
        today = dt_util.now().date()

        def fits(file: dict[str, Any]) -> bool:
            return select_current_tariffs(file.get("tariffs", []), today)[1] in ("current", "undated")

        if self.config_entry.data.get(CONF_URL_IS_MANUAL):
            return json_url, raw
        try:
            if fits(raw):
                return json_url, raw
            for other in await async_other_tariff_urls(self.hass, registered_url, json_url):
                if (file := await self._async_try_file(other)) is not None and file.get("tariffs") and fits(file):
                    return other, file
        except Exception as err:  # noqa: BLE001 - the first file stays
            _LOGGER.debug("%s: no other file looked at: %s", self.config_entry.title, err)
        return json_url, raw

    async def _async_try_file(self, url: str) -> dict[str, Any] | None:
        """The file behind one of several links of a page, None when it cannot be read."""
        try:
            return await async_fetch_raw_tariffs(self.hass, url)
        except Exception as err:  # noqa: BLE001 - the next link may do
            _LOGGER.debug("%s: %s could not be read: %s", self.config_entry.title, url, err)
            return None

    async def _async_read_next_year(self, registered_url: str, json_url: str, today: date) -> list[dict[str, Any]]:
        """Next year's records from the file registered for next year; []
        when nothing else is registered or no file holds any."""
        registered = await async_fetch_operator_url(self.hass, self.config_entry.data[CONF_OPERATOR_ID], today.year + 1)
        if not registered or registered == registered_url:
            return []
        first = await async_resolve_tariff_url(self.hass, registered)
        if first != json_url and (file := await self._async_try_file(first)):
            if ahead := records_ahead(file.get("tariffs", []), today):
                return ahead
        for other in await async_other_tariff_urls(self.hass, registered, first):
            if other != json_url and (file := await self._async_try_file(other)):
                if ahead := records_ahead(file.get("tariffs", []), today):
                    return ahead
        return []

    async def _async_add_next_year(self, registered_url: str, json_url: str, raw: dict[str, Any]) -> dict[str, Any]:
        """Add next year's records where the operator publishes them in a
        file of its own, registered for next year, and leaves this year's
        file as it is. The preview and tomorrow's prices on 31 December
        need them, and with them the new year begins without a request.
        Looked up from August on (the deadline is 31 August) and only
        while this year's file ends with the year. Once read they are
        kept: a page that does not answer takes nothing away, and in
        January they fill in until this year's registration works."""
        now = dt_util.now()
        tariffs = raw.get("tariffs")
        if self.config_entry.data.get(CONF_URL_IS_MANUAL) or not isinstance(tariffs, list):
            return raw
        try:
            if now.month >= _NEXT_YEAR_FROM_MONTH and not records_ahead(tariffs, now.date()):
                self._ahead = await self._async_read_next_year(registered_url, json_url, now.date()) or self._ahead
        except Exception as err:  # noqa: BLE001 - a preview must never cost today's price
            _LOGGER.debug("%s: next year's file could not be read: %s", self.config_entry.title, err)
        try:
            return {**raw, "tariffs": with_records_ahead(tariffs, self._ahead)}
        except _MALFORMED:
            return raw

    def _build_data(self, file: dict[str, Any]) -> dict[str, Any]:
        """What the entities work with, out of a file: the records that
        apply today, and those that apply next."""
        raw = file["raw"]
        # The whole parse runs inside the try: an operator publishing a
        # slightly non-conformant tariff file (a record missing a price,
        # a window without from/to, "tariffs" not being a list) would
        # otherwise raise straight out of the update and show up as a
        # generic "Unexpected error fetching ..." traceback instead of the
        # clean unavailable state the README promises. UpdateFailed itself
        # is none of these types, so the deliberate "no energy tariffs"
        # raise below passes through unwrapped.
        try:
            # Only the records valid today. Files holding this year's and
            # next year's tariffs under the same product names would
            # otherwise be merged by name, with the year that happens to
            # come last in the file winning per product.
            today = dt_util.now().date()
            tariffs, selection = select_current_tariffs(raw.get("tariffs", []), today)
            if selection in ("upcoming", "expired") and selection != self._selection_logged:
                _LOGGER.warning(
                    "%s: no tariffs valid on %s in the operator's file, showing the %s ones instead",
                    self.config_entry.title,
                    today.isoformat(),
                    "next" if selection == "upcoming" else "most recent",
                )

            self._selection_logged = selection

            parsed = self._parse_for_entry(tariffs)
            energy_tariffs = parsed["energy"]
            grid_tariffs = parsed["grid"]
            metering_tariffs = parsed["metering"]
            municipalities = parsed["municipalities"]
            cantonal = parsed["cantonal"]

            unreadable = parsed["unreadable"]
            names = [name for name, _err in unreadable]
            if not energy_tariffs:
                if unreadable:
                    raise unreadable[0][1]
                raise UpdateFailed("No energy tariffs found in the operator's tariff data")

            if names != self._unreadable_logged:
                self._unreadable_logged = names
                if unreadable:
                    _LOGGER.warning(
                        "%s: left out of the operator's file, not in the expected format: %s",
                        self.config_entry.title,
                        ", ".join(f"{name} ({type(err).__name__}: {err})" for name, err in unreadable),
                    )

            # The nearest set beyond today's (next year's tariffs, published
            # months ahead): parsed the same way, for the next-period
            # preview sensor and the one-off notification. Only when
            # today's set is itself current — if the file holds nothing
            # valid today, "upcoming" IS what is being shown already.
            next_period = None
            if selection == "current":
                upcoming, upcoming_start = select_upcoming_tariffs(raw.get("tariffs", []), today)
                # a set that is not empty always comes with its start date
                if upcoming and upcoming_start is not None:
                    upcoming_parsed = self._parse_for_entry(upcoming)
                    if upcoming_parsed["energy"] or upcoming_parsed["grid"]:
                        next_period = {"valid_from": upcoming_start.isoformat(), **upcoming_parsed}

            changes = next_selection_change(raw.get("tariffs", []), today)
            following = self._attach_following(parsed, raw.get("tariffs", []), changes)

            # The tariff file's own validity period (startDate/endDate of its
            # electricity tariffs), NOT to be confused with any date embedded in
            # the file's name — operators commonly publish next year's tariffs
            # months in advance, so a file named e.g. "20250807_..." can (and
            # some do) contain tariffs valid from 2026-01-01, not 2025.
            first_electricity = next((t for t in tariffs if t.get("tariffType") == "electricity"), None)
            period_end = tariff_validity_end(tariffs)

            data = {
                "dso_name": raw.get("dsoName"),
                "registered_url": file["registered_url"],
                "tariff_url": file["tariff_url"],
                "last_checked": file["read_at"],
                "tariff_valid_from": first_electricity.get("startDate") if first_electricity else None,
                "tariff_valid_to": first_electricity.get("endDate") if first_electricity else None,
                "tariff_period_end": period_end.isoformat() if period_end else None,
                "tariff_selection": selection,
                "energy": energy_tariffs,
                "grid": grid_tariffs,
                "metering": metering_tariffs,
                "municipalities": municipalities,
                "product_levy": parsed["product_levy"],
                "cantonal": cantonal,
                "next_period": next_period,
                # The day another set of the file's records applies, and
                # the municipal levies of that set.
                "selection_changes": changes.isoformat() if changes else None,
                "following": following,
            }
            self._async_check_selection(data)
            self._async_check_municipal_levy(data)
            self._async_check_percent_levy(data)
            self._async_check_shared_address(data)
            self._async_check_plausible(data)
            self._async_notify_next_period(data)
        except _MALFORMED as err:
            raise UpdateFailed(
                f"Operator tariff data is malformed ({type(err).__name__}: {err})"
            ) from err
        return data

    def _attach_following(
        self, parsed: dict[str, Any], tariffs: list[dict[str, Any]], changes: date | None
    ) -> dict[str, Any] | None:
        """Give every product and cantonal levy of today's set the one of
        the same name that replaces it on the day `changes`, and return
        that set's municipal levies. A product the next set does not have
        goes on with today's rate in the price curve — what replaces it is
        not known. A dynamic product is left alone: its prices for the
        coming day are the ones the operator publishes."""
        if changes is None:
            return None
        records, selection = select_current_tariffs(tariffs, changes)
        if selection != "current":
            return None
        coming = self._parse_for_entry(records)
        begins = dt_util.start_of_local_day(changes)
        for group in ("energy", "grid", "cantonal"):
            for name, product in parsed[group].items():
                successor = coming[group].get(name)
                if successor and not successor.get("dynamic") and not product.get("dynamic"):
                    product["following"] = {"from": begins, "product": successor}
        # Without a levy section of its own: today's levies go on.
        if not coming["municipalities"] and not coming["product_levy"]:
            return None
        return {"from": begins, "municipalities": coming["municipalities"], "product_levy": coming["product_levy"]}

    @callback
    def _async_check_shared_address(self, data: dict[str, Any]) -> None:
        """Raise (or withdraw) the repair issue for a dynamic product the
        file gives the address of another product. Setup and Configure
        refuse such a product; an operator can also turn the entry's own
        product into one with a new file."""
        entry = self.config_entry
        shared = {CONF_ENERGY_PRODUCT: "energy", CONF_GRID_PRODUCT: "grid"}
        names = [
            entry.data[key]
            for key, group in shared.items()
            if data[group].get(entry.data.get(key) or "", {}).get("dynamic_shared")
        ]
        if not names:
            ir.async_delete_issue(self.hass, DOMAIN, shared_issue_id(entry))
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            shared_issue_id(entry),
            is_fixable=False,
            is_persistent=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="dynamic_address_shared",
            translation_placeholders={"operator": entry.data[CONF_OPERATOR_NAME], "product": ", ".join(names)},
        )

    @callback
    def _async_check_plausible(self, data: dict[str, Any]) -> None:
        """Raise (or withdraw) the notice that a rate of the entry's energy
        or grid product is implausibly high in the operator's file. The
        rate is shown as the file has it: which figure the operator meant
        is not for the integration to decide."""
        entry = self.config_entry
        found = [
            (entry.data[key], max(rates))
            for key, group in ((CONF_ENERGY_PRODUCT, "energy"), (CONF_GRID_PRODUCT, "grid"))
            if (product := data[group].get(entry.data.get(key) or ""))
            and not product.get("dynamic")
            and (rates := [window["rp_kwh"] for window in product.get("windows") or []])
            and max(rates) > IMPLAUSIBLE_RP_KWH
        ]
        if not found:
            ir.async_delete_issue(self.hass, DOMAIN, implausible_issue_id(entry))
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            implausible_issue_id(entry),
            is_fixable=False,
            is_persistent=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="price_implausible",
            translation_placeholders={
                "operator": entry.data[CONF_OPERATOR_NAME],
                "rates": ", ".join(f"{name}: {rate:.2f} Rp/kWh" for name, rate in found),
            },
        )

    @callback
    def _async_check_selection(self, data: dict[str, Any]) -> None:
        """Raise (or withdraw) the repair issue telling the user that the
        energy/grid product or municipality chosen at setup is no longer in
        the operator's file — operators rename products or drop the
        municipality section between years, and the combined-price
        sensors are unavailable until the current names are chosen in the
        Configure dialog."""
        entry = self.config_entry
        missing: list[str] = []
        energy = entry.data.get(CONF_ENERGY_PRODUCT)
        grid = entry.data.get(CONF_GRID_PRODUCT)
        municipality = entry.data.get(CONF_MUNICIPALITY)
        if energy and energy not in data["energy"]:
            missing.append(energy)
        if grid and grid not in data["grid"]:
            missing.append(grid)
        if municipality and data["municipalities"] and municipality not in data["municipalities"]:
            missing.append(municipality)
        # A chosen cantonal levy the file no longer carries: the price is
        # computed without it (too low, not unavailable), so it is named.
        for name in entry.data.get(CONF_CANTONAL_LEVIES) or []:
            if name not in data.get("cantonal", {}):
                missing.append(name)
        if not missing:
            ir.async_delete_issue(self.hass, DOMAIN, selection_issue_id(entry))
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            selection_issue_id(entry),
            is_fixable=False,
            is_persistent=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="selection_missing",
            translation_placeholders={"operator": entry.data[CONF_OPERATOR_NAME], "missing": ", ".join(missing)},
        )

    async def async_check_national_levies(self) -> None:
        """Once after the start: compare the file's grid prices with the
        ones the operator reported to ElCom (which never contain the
        national levies) and say so where the entry's setting contradicts
        the outcome. The box at setup was ticked for everybody up to
        1.23, whatever the operator's file contained. Nothing is changed:
        the amount is the customer's, who has the bill."""
        data = self.data
        operator_id = self.config_entry.data.get(CONF_OPERATOR_ID)
        if not data or not operator_id or data.get("tariff_selection") != "current":
            return
        from .levies import national_levies_of  # levies.py imports from this module

        try:
            reported = await async_fetch_grid_working_prices(self.hass, operator_id)
        except Exception as err:  # noqa: BLE001 - a hint only; the entry works without it
            _LOGGER.debug("No comparison with the prices reported to ElCom: %s", type(err).__name__)
            return
        products = {
            name: [window["rp_kwh"] for window in product.get("windows") or []]
            for name, product in data.get("grid", {}).items()
        }
        self._levies_in_grid = grid_contains_levies(
            reported, {name: rates for name, rates in products.items() if rates}, national_levies_of(dt_util.now().year)
        )
        self.async_note_national_levies()

    @callback
    def async_note_national_levies(self) -> None:
        """Raise or withdraw the notice on the national levies, from the
        comparison of the start and the entry's amount as it is now."""
        from .levies import national_levies_in, national_levies_of  # levies.py imports from this module

        entry = self.config_entry
        year = dt_util.now().year
        official = national_levies_of(year)
        amount = national_levies_in(entry, year)
        if self._levies_in_grid is False and amount == 0:
            key = "national_levies_missing"
        elif self._levies_in_grid is True and amount >= official - 0.5:
            key = "national_levies_twice"
        else:
            ir.async_delete_issue(self.hass, DOMAIN, national_levies_issue_id(entry))
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            national_levies_issue_id(entry),
            is_fixable=False,
            is_persistent=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=key,
            translation_placeholders={
                "operator": entry.data[CONF_OPERATOR_NAME],
                "levies": f"{official:.2f}",
                "amount": f"{amount:.2f}",
            },
        )

    @callback
    def _async_check_percent_levy(self, data: dict[str, Any]) -> None:
        """Raise (or withdraw) the notice that the municipal levy of the
        chosen municipality is a percentage in the file and therefore
        missing from the combined price."""
        entry = self.config_entry
        municipality = entry.data.get(CONF_MUNICIPALITY) or ""
        note = percent_levy_note(data["municipalities"].get(municipality))
        if note is None:
            ir.async_delete_issue(self.hass, DOMAIN, percent_issue_id(entry))
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            percent_issue_id(entry),
            is_fixable=False,
            is_persistent=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="municipal_levy_percent",
            translation_placeholders={
                "operator": entry.data[CONF_OPERATOR_NAME],
                "municipality": municipality,
                "comment": note,
            },
        )

    @callback
    def _async_check_municipal_levy(self, data: dict[str, Any]) -> None:
        """Raise (or withdraw) the repair issue asking which municipal levy
        is on the bill: the file lists several for the chosen municipality
        and neither the chosen grid product nor an earlier choice settles
        it. Until the customer chooses in the Configure dialog, the price
        uses the last of the records on offer."""
        entry = self.config_entry
        municipality = entry.data.get(CONF_MUNICIPALITY) or ""
        levy = data["municipalities"].get(municipality)
        if not needs_choice(levy):
            ir.async_delete_issue(self.hass, DOMAIN, levy_issue_id(entry))
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            levy_issue_id(entry),
            is_fixable=False,
            is_persistent=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="municipal_levy_ambiguous",
            translation_placeholders={
                "operator": entry.data[CONF_OPERATOR_NAME],
                "municipality": municipality,
                "records": "; ".join(record_labels(choice_records(levy)).values()),
                "applied": applied_text(levy),
            },
        )

    @callback
    def _async_notify_next_period(self, data: dict[str, Any]) -> None:
        """Once per upcoming tariff period: a persistent notification with
        the change of the configured energy + grid rates. Remembered in
        the entry data by the period's start date so it is not repeated at
        every 24 h refresh, and only when both configured products exist
        in both sets (nothing to compare otherwise)."""
        entry = self.config_entry
        upcoming = data.get("next_period")
        if not upcoming or entry.data.get(CONF_NEXT_PERIOD_NOTIFIED) == upcoming["valid_from"]:
            return
        energy_name = entry.data.get(CONF_ENERGY_PRODUCT)
        grid_name = entry.data.get(CONF_GRID_PRODUCT)
        old_e, old_g = data["energy"].get(energy_name), data["grid"].get(grid_name)
        new_e, new_g = upcoming["energy"].get(energy_name), upcoming["grid"].get(grid_name)
        if not (old_e and old_g and new_e and new_g):
            return
        if any(product.get("dynamic") for product in (old_e, old_g, new_e, new_g)):
            # A price by the quarter-hour has no high and low rate to compare.
            return

        starts = dt_util.start_of_local_day(date.fromisoformat(upcoming["valid_from"]))

        def level(product: dict[str, Any], key: str) -> float:
            # Both sets at the season the new one starts in.
            value = level_rate(product, key, starts)
            return value if value is not None else product["windows"][0]["rp_kwh"]

        old_high = level(old_e, "high_rp_kwh") + level(old_g, "high_rp_kwh")
        old_low = level(old_e, "low_rp_kwh") + level(old_g, "low_rp_kwh")
        new_high = level(new_e, "high_rp_kwh") + level(new_g, "high_rp_kwh")
        new_low = level(new_e, "low_rp_kwh") + level(new_g, "low_rp_kwh")
        valid_from = date.fromisoformat(upcoming["valid_from"])
        persistent_notification.async_create(
            self.hass,
            t(
                "next_period_notification",
                self.hass,
                operator=entry.data[CONF_OPERATOR_NAME],
                date=valid_from.strftime("%d.%m.%Y"),
                old_high=old_high,
                new_high=new_high,
                high_pct=(new_high - old_high) / old_high * 100 if old_high else 0.0,
                old_low=old_low,
                new_low=new_low,
                low_pct=(new_low - old_low) / old_low * 100 if old_low else 0.0,
                energy_product=energy_name,
                grid_product=grid_name,
            ),
            title=t("next_period_notification_title", self.hass, date=valid_from.strftime("%d.%m.%Y")),
            notification_id=f"{DOMAIN}_next_period_{entry.entry_id}",
        )
        self.hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_NEXT_PERIOD_NOTIFIED: upcoming["valid_from"]}
        )

    @staticmethod
    def _municipal_levy_rp(mname: str, value: float, own: bool = True) -> float:
        """A municipal levy in Rp/kWh from the figure in the operator's
        file. The format wants CHF/kWh, and no Swiss municipal levy
        reaches 10 Rp/kWh. Seven operators in the 11/2026 survey publish
        figures such as 70, 85 or 230 instead of 0.0070, 0.0085 or 0.023:
        the levy in hundredths of a Rappen. A figure between 0.1 and 10
        can only be the levy in Rp.

        The reading is a warning where it is the entry's `own` levy; an
        operator's file covers up to several hundred municipalities, and
        what it says about the others goes to the debug log."""
        level = logging.WARNING if own else logging.DEBUG
        if value > 10:
            _LOGGER.log(level, "%s: municipal levy %s is not a CHF/kWh figure, reading it as Rp/kWh divided by 100", mname, value)
            return round(value / 100, 3)
        if value > 0.1:
            _LOGGER.log(level, "%s: municipal levy %s is not a CHF/kWh figure, reading it as Rp/kWh", mname, value)
            return round(value, 3)
        return round(value * 100, 3)

    @staticmethod
    def cantonal_levy_name(record: dict[str, Any], canton: dict[str, Any]) -> str:
        """The name a `cantonalTaxes` entry is known by in the entry data
        and the entity ids: canton abbreviation plus the operator's own
        label — the entry's comment where there is one ("VD – Taxe
        cantonale"), else the record's product name ("GE – PCP - Profil
        Double"). Stable across years as long as the operator keeps its
        wording, which is what the product names rely on as well."""
        abbr = (canton.get("cantonName") or "").strip()
        label = (canton.get("cantonComment") or record.get("tariffName") or "").strip()
        return f"{abbr} – {label}" if abbr and label else abbr or label

    @classmethod
    def _parse_cantonal_levies(cls, record: dict[str, Any], cantonal: dict[str, dict[str, Any]]) -> None:
        """The `cantonalTaxes` entries of one regional-fee record, parsed
        like a product (they can carry time windows: Geneva's PCP has a
        high and a low rate). Operators fill this section very
        differently — the survey of 11/2026 found cantonal taxes (VD, NE,
        JU, GE, ZH), but also the federal levies (one operator in BE),
        municipal concession fees (ZG, SG, AG) and a lump sum per month
        with no per-kWh rate (SG) under this heading. The entries are
        therefore shown and offered, never added to the price unasked."""
        for canton in record.get("prices", {}).get("cantonalTaxes", []) or []:
            if not isinstance(canton, dict):
                continue
            name = cls.cantonal_levy_name(record, canton)
            raw_windows = [w for w in canton.get("cantonEnergy") or [] if isinstance(w, dict) and w.get("price") is not None]
            base = canton.get("cantonBase") or {}
            if not name or (not any(w.get("price") for w in raw_windows) and not base.get("price")):
                continue
            # The per-kWh figures take the municipal-levy reading (CHF/kWh
            # wanted, Rp or hundredths of a Rp tolerated).
            windows = [{**w, "price": cls._municipal_levy_rp(name, w["price"]) / 100} for w in raw_windows] or [
                {"from": "00:00", "to": "00:00", "price": 0.0, "priceUnit": "CHF/kWh"}
            ]
            parsed = cls._parse_time_tariff(
                {
                    "tariffName": name,
                    "customerType": record.get("customerType"),
                    "startDate": record.get("startDate"),
                    "endDate": record.get("endDate"),
                    "prices": {"energy": windows, "base": base},
                }
            )
            parsed["canton"] = canton.get("cantonName")
            parsed["comment"] = canton.get("cantonComment") or None
            parsed["tariff_name"] = record.get("tariffName")
            cantonal[name] = parsed

    def _parse_for_entry(self, tariffs: list[dict[str, Any]]) -> dict[str, Any]:
        """One set of records as this entry sees it: the municipal levies
        resolved with its grid product and its own choice of records. Its
        two products go by the names it was set up with, also in a set
        that has another year in their names."""
        data = self.config_entry.data

        def name_here(wanted: str | None, tariff_type: str) -> str | None:
            names = (t["tariffName"] for t in tariffs if t.get("tariffType") == tariff_type and t.get("tariffName"))
            return name_in_set(wanted, names) or wanted

        energy, grid = data.get(CONF_ENERGY_PRODUCT), data.get(CONF_GRID_PRODUCT)
        energy_here, grid_here = name_here(energy, "electricity"), name_here(grid, "grid")
        parsed = self._parse_tariff_records(
            tariffs,
            grid_product=grid_here,
            energy_product=energy_here,
            municipality=data.get(CONF_MUNICIPALITY),
            municipal_levies=data.get(CONF_MUNICIPAL_LEVIES),
        )
        renamed = [("energy", energy_here, energy), ("grid", grid_here, grid)]
        renamed += [("cantonal", name_in_set(n, parsed["cantonal"]) or n, n) for n in data.get(CONF_CANTONAL_LEVIES) or []]
        for group, here, own in renamed:
            if own and here != own:
                parsed[group] = {own if name == here else name: product for name, product in parsed[group].items()}
        return parsed

    @classmethod
    def _parse_tariff_records(
        cls,
        tariffs: list[dict[str, Any]],
        *,
        grid_product: str | None = None,
        energy_product: str | None = None,
        municipality: str | None = None,
        municipal_levies: list[str] | None = None,
    ) -> dict[str, Any]:
        """Energy/grid products, metering fees, municipality and cantonal
        levies of one set of records (today's set, or next year's for the
        preview).

        A municipality can have a levy in several records; which of them
        apply is resolved with the customer type and the network level of
        `grid_product` and, for `municipality` alone, with the customer's
        own choice `municipal_levies` (see municipal_levy.py).

        A set without any `regional_fees` record can still carry the levy,
        published as a product: `product_levy` holds it then (None
        otherwise). The record stays among the products, marked
        `municipal_levy`, so that its sensor stays; a product the entry
        itself is set to is never counted a second time as its levy."""
        energy_tariffs: dict[str, dict[str, Any]] = {}
        grid_tariffs: dict[str, dict[str, Any]] = {}
        metering_tariffs: dict[str, dict[str, Any]] = {}
        levy_records: dict[str, list[dict[str, Any]]] = {}
        cantonal: dict[str, dict[str, Any]] = {}
        secondary_meter_records: dict[str, list[dict[str, Any]]] = {}
        levy_products: list[tuple[str, dict[str, Any]]] = []
        unreadable: list[tuple[str, Exception]] = []
        has_regional_fees = False
        # Dynamic products the file gives the address of another product.
        shared = shared_address(tariffs)
        for t in tariffs:
            try:
                ttype = t.get("tariffType")
                name = t.get("tariffName", "")
                if ttype in ("electricity", "grid"):
                    raw_windows = t.get("prices", {}).get("energy") or []
                    if not raw_windows or not any(w.get("price") for w in raw_windows):
                        if is_priced(t):
                            # A dynamic product: no windows, its prices are
                            # published by the quarter-hour at the address the
                            # record names (see dynamic_prices.py). They are
                            # read only for the product an entry is set to.
                            parsed_dynamic = cls._parse_dynamic_tariff(t)
                            parsed_dynamic["dynamic_shared"] = (ttype, name) in shared
                            (energy_tariffs if ttype == "electricity" else grid_tariffs)[name] = parsed_dynamic
                            continue
                        # No time windows, or every window priced at zero, and
                        # no address to read prices from: an operator that
                        # left the prices out. Nothing here can price it, so
                        # it is not offered or shown.
                        _LOGGER.debug("Skipping %s product %r: no price windows", ttype, name)
                        continue
                    parsed_product = cls._parse_time_tariff(t)
                    (energy_tariffs if ttype == "electricity" else grid_tariffs)[name] = parsed_product
                    if is_levy_product(t):
                        # Last year's record without an endDate gives way to this year's.
                        start = str(t.get("startDate") or "")
                        levy_products = [p for p in levy_products if p[0] != name or str(p[1]["valid_from"] or "") >= start]
                        levy_products.append((name, parsed_product))
                elif ttype == "metering":
                    base = t.get("prices", {}).get("base", {})
                    metering_tariffs[name] = {
                        "price_chf": base.get("price"),
                        "unit": base.get("priceUnit"),
                        "customer_type": t.get("customerType"),
                        "valid_from": t.get("startDate"),
                        "valid_to": t.get("endDate"),
                    }
                elif ttype == "regional_fees":
                    has_regional_fees = True
                    for m in t.get("prices", {}).get("municipalityTaxes", []):
                        mname = m.get("municipalityName")
                        if not mname:
                            continue
                        energy = m.get("municipalityEnergy", [])
                        base = m.get("municipalityBase", {})
                        # A levy that applies to secondary meters only is
                        # kept apart so it cannot replace the regular one.
                        target = secondary_meter_records if is_secondary_meter_fee(t) else levy_records
                        levy = (energy[0].get("price") or 0.0) if energy else 0.0
                        # Every record is kept: a municipality can appear in
                        # several (per customer group, or levies that add up).
                        target.setdefault(mname, []).append({
                            "tariff_name": name or "",
                            "customer_type": t.get("customerType"),
                            "voltage_level": t.get("customerVoltageLevel"),
                            "rp_kwh": cls._municipal_levy_rp(mname, levy, own=mname == municipality),
                            "base_price_chf": base.get("price", 0),
                            "valid_from": t.get("startDate"),
                            "valid_to": t.get("endDate"),
                            # Operators put the fine print here — BKW notes a
                            # yearly cap ("Deckelung in CHF/a: 24") on levies
                            # it publishes as an implausible per-kWh figure.
                            "comment": m.get("municipalityComment") or None,
                        })
                    cls._parse_cantonal_levies(t, cantonal)
            except _MALFORMED as err:
                # One bad record must not take the others down with it.
                unreadable.append((str(t.get("tariffName") or ttype), err))
        # A municipality that has nothing but a secondary-meter levy
        # still gets that one rather than none.
        for mname, records in secondary_meter_records.items():
            levy_records.setdefault(mname, records)
        grid = grid_tariffs.get(grid_product or "") or {}
        municipalities: dict[str, dict[str, Any]] = {}
        for mname, records in levy_records.items():
            records = cls._without_superseded(records)
            assign_keys(records)
            municipalities[mname] = resolve_municipal_levy(
                records,
                grid.get("customer_type"),
                municipal_levies if mname == municipality else None,
                grid.get("voltage_level"),
            )
        product_levy = None
        if not has_regional_fees:
            for _name, parsed_product in levy_products:
                parsed_product["municipal_levy"] = True
            counted = [(n, p) for n, p in levy_products if n not in (energy_product, grid_product)]
            if counted:
                product_levy = {
                    "rp_kwh": round(sum(p["windows"][0]["rp_kwh"] for _n, p in counted), 3),
                    "product_name": " + ".join(n for n, _p in counted),
                    "valid_from": counted[0][1].get("valid_from"),
                    "valid_to": counted[0][1].get("valid_to"),
                }
        return {
            "energy": energy_tariffs,
            "grid": grid_tariffs,
            "metering": metering_tariffs,
            "municipalities": municipalities,
            "product_levy": product_levy,
            "cantonal": cantonal,
            # (name, error) of the records not in the expected format.
            "unreadable": unreadable,
        }

    @staticmethod
    def _without_superseded(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """A municipality's levy records without those a later one of the
        same kind has replaced: an operator that leaves the endDate out has
        last year's levy still valid next to this year's, and the two are
        neither added up nor offered as a choice."""

        def kind(record: dict[str, Any]) -> tuple[str, ...]:
            return tuple(str(record.get(key) or "") for key in ("tariff_name", "customer_type", "voltage_level", "comment"))

        latest: dict[tuple[str, ...], date] = {}
        for record in records:
            start = parse_iso_date(record.get("valid_from"))
            if start is not None:
                latest[kind(record)] = max(start, latest.get(kind(record), start))
        return [r for r in records if (parse_iso_date(r.get("valid_from")) or date.max) >= latest.get(kind(r), date.min)]

    @classmethod
    def _parse_dynamic_tariff(cls, t: dict[str, Any]) -> dict[str, Any]:
        """A dynamic product: everything a product has but the windows,
        plus where its prices are read and which component of the answer
        is its own. `slots` is filled by the coordinator of an entry that
        is set to the product."""
        return {
            **cls._parse_time_tariff({**t, "prices": {**(t.get("prices") or {}), "energy": []}}),
            "dynamic": True,
            "dynamic_url": dynamic_url(t),
            "dynamic_access": needs_access(dynamic_url(t)),
            "dynamic_component": COMPONENTS[t["tariffType"]],
            "slots": [],
        }

    @staticmethod
    def _parse_time_tariff(t: dict[str, Any]) -> dict[str, Any]:
        """Parse one energy/grid product. `windows` is the internal,
        pre-parsed list current_rate() evaluates at read time; `schedule`
        is the same information in the shape exposed as an attribute."""
        raw_windows = t.get("prices", {}).get("energy", [])
        prices = [w["price"] for w in raw_windows]
        language = weekday_language(raw_windows)
        # The format wants CHF/kWh; a few operators enter Rp/kWh (a
        # municipal utility publishing 15.9 "CHF/kWh" was found in the
        # 11/2026 survey). No Swiss tariff exceeds 3 CHF/kWh, so a value
        # above that is read as Rp; see _in_chf for the other values of
        # such a product.
        if prices and max(prices) > 3:
            _LOGGER.warning("%s: prices above 3 CHF/kWh in the operator's file, reading them as Rp/kWh", t.get("tariffName"))
            raw_windows = [{**w, "price": price} for w, price in zip(raw_windows, _in_chf(prices))]
        # Windows that never apply (an operator lists the national levies,
        # or the single rate it also offers, as further windows of the
        # whole day) are no high or low tariff.
        raw_windows = _windows_in_use(raw_windows, language)
        prices = [w["price"] for w in raw_windows]
        months = [normalize_months(w.get("months")) for w in raw_windows]

        def in_month(abbr: str) -> set[float]:
            return {w["price"] for w, own in zip(raw_windows, months) if own is None or abbr in own}

        # Rates that change with the season AND within the day of a season
        # (high and low tariff in winter, one rate in summer): the level
        # and the high and low rate are then those of the month (see
        # current_rate and level_rate). One rate all day that differs by
        # season stays measured against the year: winter is its high
        # tariff, summer its low tariff.
        seasonal = any(own is not None for own in months) and any(len(in_month(abbr)) > 1 for abbr in MONTH_ABBR)

        def same_season(own: list[str] | None) -> list[float]:
            """The prices a window's level is measured against: those of
            the windows that share a month with it (the level of a winter
            rate is not set by a summer rate)."""
            if not seasonal:
                return prices
            return [
                w["price"]
                for w, other in zip(raw_windows, months)
                if own is None or other is None or set(own) & set(other)
            ]

        windows = [
            {
                "from": w["from"],
                "to": w["to"],
                "from_min": _parse_hhmm(w["from"]),
                # Some operators (TBF, for one) close the last window of the
                # day with "23:59" instead of "24:00"/"00:00", which would
                # leave the minute 23:59–00:00 without any tariff: treated
                # as end of day.
                "to_min": _MINUTES_PER_DAY if _parse_hhmm(w["to"]) == _MINUTES_PER_DAY - 1 else _parse_hhmm(w["to"]),
                "weekdays": normalize_weekdays(w.get("weekdays"), language),
                "months": own,
                "rp_kwh": round(w["price"] * 100, 3),
                "level": _price_level(same_season(own), w["price"]),
            }
            for w, own in zip(raw_windows, months)
        ]
        schedule = [
            {
                "from": w["from"],
                "to": w["to"],
                "weekdays": w["weekdays"] or ["all"],
                "rp_kwh": w["rp_kwh"],
                "level": w["level"],
            }
            for w in windows
        ]
        base = t.get("prices", {}).get("base", {})
        power = _power_windows(t.get("prices", {}).get("power"), language)
        power_prices = sorted({w["chf_kw"] for w in power})
        distinct = sorted(set(prices))
        high_rp = round(max(prices) * 100, 3) if len(distinct) >= 2 else None
        low_rp = round(min(prices) * 100, 3) if len(distinct) >= 2 else None
        return {
            "windows": windows,
            "seasonal": seasonal,
            "high_rp_kwh": high_rp,
            "low_rp_kwh": low_rp,
            "base_price_chf_month": base.get("price", 0),
            "base_price_unit": base.get("priceUnit"),
            # Charged per kW of the highest power drawn, so not part of any
            # price per kWh: the highest rate, and the windows where the
            # operator has more than one.
            "power_price_chf_kw": power_prices[-1] if power_prices else 0,
            "power_price_unit": next((w["unit"] for w in power if w["unit"]), None),
            "power_schedule": [{k: v for k, v in w.items() if k != "unit"} for w in power] if len(power_prices) > 1 else [],
            # What the operator pays back of the grid price for energy a
            # storage returns to the grid (CHF/kWh); 0 where it names none.
            "storage_refund_chf_kwh": _storage_refund(t.get("prices", {}).get("refundStorage")),
            "customer_type": t.get("customerType"),
            "voltage_level": t.get("customerVoltageLevel"),
            "valid_from": t.get("startDate"),
            "valid_to": t.get("endDate"),
            "schedule": schedule,
        }


class ElcomManualTariffCoordinator(_ElcomBaseCoordinator):
    """Builds the time windows from manually entered high/low rates —
    pure local math, no network fetch for the data itself. Used when
    neither the operator's registered link nor a user-supplied URL could be
    resolved during setup. The current level is resolved by the entities
    at read time and pushed at every window boundary, exactly like the
    automatic path, so no polling is needed."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, entry, timedelta(hours=UPDATE_INTERVAL_HOURS))

    def _switch_products(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        return [data]

    async def _async_check_operator_link(self) -> None:
        """Once per refresh cycle (24 h), check whether the operator now has
        a working tariff file (its own link is still tried directly here — a
        manual entry has no stored URL of its own to refresh). If one is
        found, raise a repair issue suggesting the user switch to full
        automatic tariffs — not done silently, since municipality/customer
        tariff still need to be picked, which only the user can do. If the
        link stops working again, the issue is withdrawn."""
        entry = self.config_entry
        try:
            registered_url = await async_fetch_operator_url(self.hass, entry.data[CONF_OPERATOR_ID])
            usable = False
            if registered_url:
                resolved_url = await async_resolve_tariff_url(self.hass, registered_url)
                raw = await async_fetch_raw_tariffs(self.hass, resolved_url)
                tariffs, _selection = select_current_tariffs(raw.get("tariffs", []), dt_util.now().date())
                usable = any(t.get("tariffType") == "electricity" for t in tariffs)
        except Exception as err:  # noqa: BLE001 - "still no working link" is the expected outcome here
            _LOGGER.debug("Operator link still not usable for manual entry %s: %s", entry.title, err)
            usable = False

        if not usable:
            ir.async_delete_issue(self.hass, DOMAIN, manual_issue_id(entry))
            return

        ir.async_create_issue(
            self.hass,
            DOMAIN,
            manual_issue_id(entry),
            is_fixable=False,
            is_persistent=True,
            severity=ir.IssueSeverity.WARNING,
            translation_key="manual_link_available",
            translation_placeholders={"operator": entry.data[CONF_OPERATOR_NAME]},
        )

    async def _async_fetch_data(self) -> dict[str, Any]:
        if self.data is None:
            # First refresh (entry setup): run the link check in the
            # background so up to ~80 s of network timeouts never delay the
            # entities coming up — the data itself is local anyway.
            self.config_entry.async_create_background_task(
                self.hass, self._async_check_operator_link(), name=f"{DOMAIN} manual link check"
            )
        else:
            await self._async_check_operator_link()

        data = self.config_entry.data
        high_rp = data[CONF_MANUAL_HIGH_RP]
        low_rp = data.get(CONF_MANUAL_LOW_RP)
        grid_fee = data.get(CONF_MANUAL_GRID_FEE_CHF)

        if low_rp is None:
            return {
                "windows": [
                    {
                        "from": "00:00",
                        "to": "00:00",
                        "from_min": 0,
                        "to_min": 0,
                        "weekdays": None,
                        "months": None,
                        "rp_kwh": high_rp,
                        "level": "flat",
                    }
                ],
                "high_rp_kwh": high_rp,
                "low_rp_kwh": None,
                "grid_fee_chf_month": grid_fee,
                "schedule": [],
            }

        high_from = data.get(CONF_MANUAL_HIGH_FROM, DEFAULT_MANUAL_HIGH_FROM)
        high_to = data.get(CONF_MANUAL_HIGH_TO, DEFAULT_MANUAL_HIGH_TO)
        high_weekdays = data.get(CONF_MANUAL_HIGH_WEEKDAYS, DEFAULT_MANUAL_HIGH_WEEKDAYS)
        try:
            high_window = {
                "from": high_from,
                "to": high_to,
                "from_min": _parse_hhmm(high_from),
                "to_min": _parse_hhmm(high_to),
                "weekdays": list(high_weekdays) or None,
                "months": None,
                "rp_kwh": high_rp,
                "level": "high",
            }
        except (ValueError, AttributeError, TypeError) as err:
            raise UpdateFailed(f"Manual tariff times are malformed ({err})") from err
        # The high window is matched first; the catch-all low window covers
        # every other moment (all weekdays, whole day).
        low_window = {
            "from": "00:00",
            "to": "00:00",
            "from_min": 0,
            "to_min": 0,
            "weekdays": None,
            "months": None,
            "rp_kwh": low_rp,
            "level": "low",
        }
        return {
            "windows": [high_window, low_window],
            "high_rp_kwh": high_rp,
            "low_rp_kwh": low_rp,
            "grid_fee_chf_month": grid_fee,
            "schedule": [
                {"from": high_from, "to": high_to, "weekdays": high_weekdays, "rp_kwh": high_rp, "level": "high"}
            ],
        }
