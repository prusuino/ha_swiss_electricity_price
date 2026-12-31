"""Dynamic tariffs: products whose price changes every quarter of an hour.

Since 2026 operators may offer dynamic grid and energy tariffs. Such a
product has no price windows in the operator's tariff file; the file marks
it `"tariffForm": "dynamic"` and names the address its prices are published
at (`prices.dynamic.url`). All operators answer there in the same shape,
the one the VSE tariff format defines:

    {"publication_timestamp": "...",
     "prices": [{"start_timestamp": "2026-12-02T00:00:00+01:00",
                 "end_timestamp": "2026-12-02T00:15:00+01:00",
                 "grid": [{"unit": "CHF_kWh", "value": 0.0768}],
                 "electricity": [{"unit": "CHF_kWh", "value": 0.12}],
                 "integrated": [...]}, ...]}

From version 2.0.1 of the format (Groupe E, API v3, from 2027) a component
is an object instead of a list, with the price per kWh under `energy`:

    "grid": {"energy": {"unit": "CHF/kWh", "value": 0.0881},
             "tariff_name": "vario_grid"}

Both shapes are read. In that version `grid` is the grid price with the
system services only; the grid price with all national levies, which is
what `grid` was before, is called `dso`. Checked on Groupe E's own
example, 1 January 2026 23:45: `grid` 0.1157 in the old answer, `dso`
0.1157 and `grid` 0.0881 in the new one. A grid product therefore takes
`dso` where a period has it. For days from 2027 on the old answer's
`grid` leaves the levies out as well (see `_MOVED`).

The integration reads the component that belongs to the product's own type
(`grid` for a grid product, `electricity` for an energy product) and puts
it where a product with price windows has its rate, so the combined price,
the levies and VAT are worked out exactly as for every other product. The
operator's own `integrated` figure is the sum of energy and grid and
carries neither VAT nor the municipal and cantonal levies; it is used only
where nothing else holds the national levies (see `_GRID_FROM_SUM`).

Some operators do not publish the prices openly: AEW, EW Höfe and Energie
Thun (tariffs 2027) have them on the Innostrom platform, which answers only
with the customer's own key and metering point number. Their files name a
page about it instead of an address of prices; `needs_access` recognises
those, and `async_fetch_meter_slots` reads the platform's interface.

Pure functions, no Home Assistant imports, apart from the two fetches.
"""
from __future__ import annotations

import math
import re
from bisect import bisect_right
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import SplitResult, parse_qsl, urlencode, urlsplit, urlunsplit

from aiohttp import ClientError, ClientSession, ClientTimeout

# The answer's component for a product of a given type in the tariff file.
COMPONENTS = {"electricity": "electricity", "grid": "grid"}

# The names a component may have in the answer, the first one a period
# carries counts (see the module text for `dso`).
_ANSWER_KEYS = {"grid": ("dso", "grid")}

# The level key of a product priced by the quarter-hour (see localization.py).
LEVEL_DYNAMIC = "dynamic"

QUARTER = timedelta(minutes=15)

# One operator refuses a request whose end lies more than 36 hours ahead;
# an hour of margin keeps a slow clock out of trouble.
_MAX_AHEAD = timedelta(hours=35)

_KWH_UNITS = {"chf_kwh", "chf/kwh"}

# The name an operator's address knows a product by, for operators whose file
# gives several products one address and leaves the name out. CKW lists a
# household and a business grid tariff at the same address; asked without a
# name it returns the household prices, asked for a name it does not know it
# answers with an error. Checked on 31 December 2026: the two names below
# return different grid prices, the household ones equal to the answer
# without a name.
_TARIFF_NAMES = {
    "e-ckw-public-data.de-c1.eu1.cloudhub.io/api/v1/netzinformationen/energie/dynamische-preise": {
        "CKW Netz Home dynamic": "home_dynamic",
        "CKW Netz Business dynamic": "business_dynamic",
    },
}

# What an operator's tariff sheet says applies while its dynamic prices are
# missing, by the address the prices are read at: the standard product of
# the same type (the start of its name in the tariff file), and the hour of
# the day before by which the prices of a day have to be there. EKZ, tariff
# sheets 2027: "Sofern die API von EKZ bis 20.00 Uhr am Vortag nicht
# verfügbar ist, gilt der Standardtarif."; the standard tariffs are the ones
# the dynamic ones are balanced against (EKZ Netz 400ST, EKZ Energie
# Erneuerbar). An operator without an entry here has no such rule that I
# know of, and its price stays unknown while it is missing.
_STANDARD_RULES = {
    "api.tariffs.ekz.ch/v1/tariffs": {"hour": 20, "grid": "EKZ Netz 400ST", "electricity": "EKZ Energie Erneuerbar"},
}

# What has to be added to a request so that the answer holds the price of
# the product. BKW answers with the feed-in tariff unless asked for `grid`.
# Its grid tariff "Sonne scheint" (from 2027) has its discount in five
# regions, and at the time of writing the answer is empty, so it is not
# known how the regions are told apart there. Until it is, different prices
# for one quarter-hour count as no price from these addresses.
_REQUEST_QUERY = {
    "api.bkw.ch/api/dyntariffs/v1/tariffs": {"tariff_type": "grid"},
}

# Addresses replaced by a new one, with the day from which on only the new
# one gives the price an entry is set up for. Groupe E's tariff file 2027
# still names version 2 of its interface, which runs until 1 April 2027, but
# for days from 2027 on that version's `grid` no longer holds the national
# levies: for all 96 quarter-hours of 1 January 2027 it is 2.66 Rp/kWh below
# `dso` of version 3 and equal to `grid` there. Until 2026 it held them
# (`integrated` less `grid` was the energy price of the tariff sheet).
_MOVED = {
    "api.tariffs.groupe-e.ch/v2/tariffs": (
        "https://api.tariffs.groupe-e.ch/v3/tariffs",
        datetime(2027, 1, 1, tzinfo=timezone(timedelta(hours=1))),
    ),
}

# Addresses whose `grid` leaves the national levies out although the answer
# has no `dso`: the grid price with the levies is `integrated` less
# `electricity` there. Primeo, checked on 31 December 2026: `integrated` is
# 2.66 Rp/kWh above the sum of the two in all 96 quarter-hours, the levies of
# 2027 without the system services, which `grid` holds (0.19 above
# `grid_usage`). At CKW, the other operator giving all three, the sum is even.
_GRID_FROM_SUM = {"tarife.primeo-energie.ch/api/v1/tariffs"}

# The Innostrom platform (https://portal.dynamische-stromtarife.ch/docs/apiv2):
# prices per metering point, with the customer's key. The operators name
# different pages of it in their files, AEW one of its own website.
_ACCESS_HOST = "portal.dynamische-stromtarife.ch"
_ACCESS_PAGES = {"aew.ch/dynamic", "www.aew.ch/dynamic"}
_ACCESS_URL = f"https://{_ACCESS_HOST}/api/v2/metering_code"
# `dso` is the grid price with the national levies, as for the other
# operators; `grid` there is the grid price alone.
_ACCESS_TARIFF_TYPES = {"electricity": "electricity", "grid": "dso"}

_METERING_CODE = re.compile(r"CH[0-9A-Z]{31}")


class AccessDenied(Exception):
    """The key was refused, or does not belong to the metering point."""


class PricesUnreadable(Exception):
    """The platform answered, but not with prices."""


# How long to wait for the next read: an hour as a rule (the next day's
# prices appear some time in the afternoon or evening, at an hour that
# differs per operator), sooner while the present moment has no price, and
# seldom once tomorrow is complete.
_RETRY = timedelta(minutes=10)
_REGULAR = timedelta(hours=1)
_COMPLETE = timedelta(hours=6)


def _bare_address(parts: SplitResult) -> str:
    """An address without its scheme, query and trailing slash: the form
    the tables above are keyed by."""
    return parts.netloc.lower() + parts.path.rstrip("/")


def is_dynamic(record: dict[str, Any]) -> bool:
    """True for a record of the tariff file that is priced dynamically."""
    return str(record.get("tariffForm") or "").strip().lower() == "dynamic"


def dynamic_url(record: dict[str, Any]) -> str | None:
    """The address a dynamic product's prices are published at, or None
    when the record names none that can be used. One operator leaves the
    scheme out; an address that is not http(s) is not followed. Where the
    address needs the product's name and the file leaves it out, it is
    added (see `_TARIFF_NAMES`)."""
    prices = record.get("prices")
    dynamic = prices.get("dynamic") if isinstance(prices, dict) else None
    url = dynamic.get("url") if isinstance(dynamic, dict) else None
    url = url or record.get("url")
    if not isinstance(url, str) or not url.strip():
        return None
    url = url.strip()
    if "://" not in url:
        url = "https://" + url
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    tariff_name = _TARIFF_NAMES.get(_bare_address(parts), {}).get(str(record.get("tariffName") or ""))
    query = parse_qsl(parts.query, keep_blank_values=True)
    if tariff_name and "tariff_name" not in dict(query):
        return urlunsplit(parts._replace(query=urlencode([*query, ("tariff_name", tariff_name)])))
    return url


def needs_access(url: str | None) -> bool:
    """True for an address behind which the prices are handed out per
    metering point, with the customer's own key."""
    if not url:
        return False
    parts = urlsplit(url)
    host = parts.netloc.lower()
    return host == _ACCESS_HOST or host + parts.path.rstrip("/").lower() in _ACCESS_PAGES


def clean_metering_code(value: str) -> str | None:
    """A metering point number as typed off a bill, without the spaces and
    dots it is printed with, or None when it cannot be one (33 characters,
    "CH" first)."""
    code = re.sub(r"[\s.\-]", "", value).upper()
    return code if _METERING_CODE.fullmatch(code) else None


def clean_access_key(value: str) -> str:
    """A key as pasted: without the word "Bearer" and without white space,
    which it cannot contain."""
    return re.sub(r"\s", "", re.sub(r"^\s*bearer\s+", "", value, flags=re.IGNORECASE))


def correct_tariff_types(records: object) -> None:
    """Energie Thun lists its dynamic grid tariff "Netznutzung Haushalt
    dynamisch" as an energy product (file 2027). Such a record is put
    among the grid products, in place, before anything reads the file."""
    if not isinstance(records, list):
        return
    for record in records:
        if (
            isinstance(record, dict)
            and record.get("tariffType") == "electricity"
            and is_dynamic(record)
            and str(record.get("tariffName") or "").strip().lower().startswith("netznutzung")
        ):
            record["tariffType"] = "grid"


def _address_key(url: str) -> str:
    """An address without its scheme and a trailing slash, for comparing."""
    parts = urlsplit(url)
    return _bare_address(parts) + ("?" + parts.query if parts.query else "")


def shared_address(records: list[dict[str, Any]]) -> set[tuple[str, str]]:
    """The dynamic products of one set of records that cannot be priced
    because the file gives them the address of another product of the same
    type: `(tariffType, tariffName)` each. The address answers for one
    product only, and nothing in the file says for which. Products whose
    names the address is known to understand are told apart by them (see
    `_TARIFF_NAMES`); another product there is named even when it is alone,
    since the answer would hold somebody else's prices. Products read
    per metering point are never among them: the metering point tells
    which prices are meant."""
    groups: dict[tuple[str, str], list[str]] = {}
    shared: set[tuple[str, str]] = set()
    for record in records:
        url = dynamic_url(record) if is_dynamic(record) else None
        name = record.get("tariffName") or ""
        if url is None or not name or needs_access(url):
            continue
        if _address_key(url) in _TARIFF_NAMES:
            shared.add((str(record.get("tariffType")), name))
        names = groups.setdefault((str(record.get("tariffType")), _address_key(url)), [])
        if name not in names:
            names.append(name)
    for (tariff_type, _address), names in groups.items():
        if len(names) > 1:
            shared.update((tariff_type, name) for name in names)
    return shared


def standard_rule(url: str | None) -> dict[str, Any] | None:
    """The rule for the address a dynamic product is read at, or None."""
    if not url:
        return None
    return _STANDARD_RULES.get(_bare_address(urlsplit(url)))


def _after_code(name: str) -> str:
    """What follows the product's own name: EKZ appends the parts a grid
    price includes ("... + SDL, Stromreserve, ..."), and lists a product
    once per such combination."""
    return name.partition(" + ")[2].strip()


def standard_product_name(rule: dict[str, Any], component: str, name: str, candidates: list[str]) -> str | None:
    """Among the operator's products with fixed rates (`candidates`, the
    same type as the dynamic product `name`), the standard product the
    rule names — the one that includes the same parts as the dynamic one
    when there are several. None when it cannot be told."""
    start = rule.get(component)
    if not start:
        return None
    matching = [c for c in candidates if c == start or c.startswith(start + " ")]
    same_parts = [c for c in matching if _after_code(c) == _after_code(name)]
    if len(same_parts) == 1:
        return same_parts[0]
    return matching[0] if len(matching) == 1 else None


def standard_applies(when: datetime, read_at: datetime | None, hour: int) -> bool:
    """True when a moment without a published price falls under the
    standard tariff: the operator has been asked at or after `hour` of the
    day before (`read_at`, the last time it was asked) and the price is
    still missing. Before that hour the day's prices may simply not be
    out yet."""
    if read_at is None:
        return False
    deadline = when.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1) + timedelta(hours=hour)
    return read_at >= deadline


def request_window(now: datetime) -> tuple[datetime, datetime]:
    """The period to ask for: from the start of today to the end of
    tomorrow, but never further ahead than the operators accept."""
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=2)
    limit = (now + _MAX_AHEAD).replace(minute=0, second=0, microsecond=0)
    return start, min(end, limit)


def request_url(url: str, now: datetime) -> str:
    """The product's address with the period added. A query the operator
    put into the address (EKZ names the tariff there) is kept."""
    start, end = request_window(now)
    parts = urlsplit(url)
    extra = _REQUEST_QUERY.get(_bare_address(parts), {})
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k not in ("start_timestamp", "end_timestamp")]
    query += [(k, v) for k, v in extra.items() if k not in dict(query)]
    query += [("start_timestamp", start.isoformat(timespec="seconds")), ("end_timestamp", end.isoformat(timespec="seconds"))]
    return urlunsplit(parts._replace(query=urlencode(query)))


def _timestamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else None


def _kwh_price(component: object, unambiguous: bool = False) -> float | None:
    """The CHF/kWh figure of one component; its other figures (a base
    price per month, `CHF_m`) are not a price per kWh. Version 2.0.1 of the
    format gives a component as an object whose `energy` holds the figure
    (see the module text); a list as before is read as before. The first
    figure counts, or none where different ones are not acceptable."""
    if isinstance(component, dict):
        component = component.get("energy") if "unit" not in component else [component]
        if isinstance(component, dict):
            component = [component]
    if not isinstance(component, list):
        return None
    found: set[float] = set()
    for item in component:
        if not isinstance(item, dict) or str(item.get("unit") or "").strip().lower() not in _KWH_UNITS:
            continue
        try:
            value = float(item["value"])
        except (KeyError, TypeError, ValueError):
            return None
        if not math.isfinite(value):
            return None
        if not unambiguous:
            return value
        found.add(value)
    return found.pop() if len(found) == 1 else None


def _grid_from_sum(item: dict[str, Any]) -> float | None:
    """The grid price with the levies where only the sum has them (see
    `_GRID_FROM_SUM`); none if one of the two figures is missing."""
    total, energy = _kwh_price(item.get("integrated")), _kwh_price(item.get("electricity"))
    return None if total is None or energy is None else total - energy


def parse_slots(payload: object, component: str, unambiguous: bool = False, from_sum: bool = False) -> list[dict[str, Any]]:
    """The answer's periods that carry a price for `component`, in order:
    `start`, `end` (aware datetimes) and `rp_kwh`. A period that cannot be
    read is left out rather than failing the whole answer. A price may be
    negative (one operator's dynamic grid price is, in hours of surplus).
    Of a period given twice the later one counts; with `unambiguous` it is
    left out if the prices differ. With `from_sum` a grid price without a
    `dso` beside it is worked out from the operator's sum."""
    prices = payload.get("prices") if isinstance(payload, dict) else None
    if not isinstance(prices, list):
        return []
    slots: dict[datetime, dict[str, Any]] = {}
    ambiguous: set[datetime] = set()
    for item in prices:
        if not isinstance(item, dict):
            continue
        start, end = _timestamp(item.get("start_timestamp")), _timestamp(item.get("end_timestamp"))
        if from_sum and component == "grid" and "dso" not in item:
            value = _grid_from_sum(item)
        else:
            value = next((_kwh_price(item[key], unambiguous) for key in _ANSWER_KEYS.get(component, (component,)) if key in item), None)
        if start is None or end is None or end <= start or value is None:
            continue
        slot = {"start": start, "end": end, "rp_kwh": round(value * 100, 4)}
        if unambiguous and slots.get(start, slot)["rp_kwh"] != slot["rp_kwh"]:
            ambiguous.add(start)
        slots[start] = slot
    return [slots[start] for start in sorted(slots) if start not in ambiguous]


def merge_slots(old: list[dict[str, Any]], new: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    """The new periods, plus those of the earlier read from today on that
    are no longer in the answer — one operator switches its answer to the
    next day as soon as that is published. The hours of today that are over
    stay as well: they belong to today's curve, minimum and maximum."""
    start_of_today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    merged = {slot["start"]: slot for slot in old if slot["end"] > start_of_today}
    merged.update({slot["start"]: slot for slot in new})
    return [merged[start] for start in sorted(merged)]


def slot_at(slots: list[dict[str, Any]], when: datetime) -> dict[str, Any] | None:
    """The period in force at `when`, or None when no price is known for it."""
    if not slots:
        return None
    index = bisect_right([slot["start"] for slot in slots], when) - 1
    if index < 0:
        return None
    slot = slots[index]
    return slot if slot["start"] <= when < slot["end"] else None


def covered_until(slots: list[dict[str, Any]], now: datetime) -> datetime | None:
    """The end of the unbroken run of periods that starts at `now`."""
    slot = slot_at(slots, now)
    if slot is None:
        return None
    end: datetime = slot["end"]
    while (following := slot_at(slots, end)) is not None:
        end = following["end"]
    return end


def next_read_delay(slots: list[dict[str, Any]], now: datetime) -> timedelta:
    """How long to wait before asking the operator again."""
    until = covered_until(slots, now)
    if until is None:
        return _RETRY
    end_of_tomorrow = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=2)
    # Compared as moments in time; a little slack for the hour a clock change takes away.
    if until >= end_of_tomorrow - timedelta(hours=1):
        return _COMPLETE
    return _REGULAR


async def _async_fetch_address(session: ClientSession, url: str, component: str, now: datetime, headers: dict[str, str] | None) -> list[dict[str, Any]]:
    async with session.get(request_url(url, now), headers=headers, timeout=ClientTimeout(total=25)) as response:
        response.raise_for_status()
        payload = await response.json(content_type=None)
    address = _bare_address(urlsplit(url))
    return parse_slots(payload, component, unambiguous=address in _REQUEST_QUERY, from_sum=address in _GRID_FROM_SUM)


async def async_fetch_slots(session: ClientSession, url: str, component: str, now: datetime, headers: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """Read a dynamic product's prices for today and tomorrow, from the
    address that replaces the product's own where there is one (`_MOVED`).
    On the day before the change today comes from the old address and
    tomorrow from the new one; without an answer from the new one tomorrow
    stays open, and the old one's figures are not taken in its place."""
    moved = _MOVED.get(_bare_address(urlsplit(url)))
    if moved is None:
        return await _async_fetch_address(session, url, component, now, headers)
    new_url, since = moved
    if now >= since:
        return await _async_fetch_address(session, new_url, component, now, headers)
    slots = [slot for slot in await _async_fetch_address(session, url, component, now, headers) if slot["start"] < since]
    if request_window(now)[1] > since:
        try:
            following = await _async_fetch_address(session, new_url, component, now, headers)
        except (ClientError, TimeoutError, ValueError):
            following = []
        slots += [slot for slot in following if slot["start"] >= since]
    return slots


async def async_fetch_meter_slots(
    session: ClientSession, component: str, now: datetime, access_key: str, metering_code: str, headers: dict[str, str] | None = None
) -> list[dict[str, Any]]:
    """Read the prices of a metering point for today and tomorrow. The key
    goes to the platform's own address and nowhere else: the address in
    the operator's file is not used, and a redirect is not followed. No
    error raised here carries the metering point number, which is part of
    the request's address."""
    start, end = request_window(now)
    params = {
        "tariff_type": _ACCESS_TARIFF_TYPES[component],
        "start_timestamp": start.isoformat(timespec="seconds"),
        "end_timestamp": end.isoformat(timespec="seconds"),
        "metering_code": metering_code,
    }
    try:
        async with session.get(
            _ACCESS_URL,
            params=params,
            headers={**(headers or {}), "Authorization": f"Bearer {access_key}"},
            timeout=ClientTimeout(total=25),
            allow_redirects=False,
        ) as response:
            if response.status in (401, 403):
                raise AccessDenied(f"{_ACCESS_HOST} refused the key (HTTP {response.status})")
            if response.status != 200:
                raise PricesUnreadable(f"{_ACCESS_HOST} answered HTTP {response.status}")
            payload = await response.json(content_type=None)
    except ValueError:
        raise PricesUnreadable(f"{_ACCESS_HOST} did not answer with JSON") from None
    except (ClientError, TimeoutError) as err:
        # aiohttp puts the whole address into some of its messages.
        raise PricesUnreadable(f"{_ACCESS_HOST} could not be reached ({type(err).__name__})") from None
    if component == "grid" and isinstance(payload, dict) and isinstance(payload.get("prices"), list):
        # Only the price that was asked for: `grid`, should it be there
        # alone, lacks the national levies.
        payload = {"prices": [{k: v for k, v in p.items() if k != "grid"} for p in payload["prices"] if isinstance(p, dict)]}
    return parse_slots(payload, component)
