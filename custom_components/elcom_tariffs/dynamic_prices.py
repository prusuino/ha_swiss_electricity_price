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
`dso` where a period has it, so its price is the same in both versions.

The integration reads the component that belongs to the product's own type
(`grid` for a grid product, `electricity` for an energy product) and puts
it where a product with price windows has its rate, so the combined price,
the levies and VAT are worked out exactly as for every other product. The
operator's own `integrated` figure is not used: it is the sum of energy
and grid and carries neither VAT nor the municipal and cantonal levies.

Pure functions, no Home Assistant imports, apart from the one fetch.
"""
from __future__ import annotations

import math
from bisect import bisect_right
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from aiohttp import ClientSession, ClientTimeout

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

# An address several products of a file share, and the one product it has
# been checked to answer for (see shared_address). CKW lists a household
# and a business grid tariff at one address; asked without a tariff name
# it returns the household prices, and the business prices differ.
_ANSWERS_FOR = {
    "e-ckw-public-data.de-c1.eu1.cloudhub.io/api/v1/netzinformationen/energie/dynamische-preise": "CKW Netz Home dynamic",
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

# How long to wait for the next read: an hour as a rule (the next day's
# prices appear some time in the afternoon or evening, at an hour that
# differs per operator), sooner while the present moment has no price, and
# seldom once tomorrow is complete.
_RETRY = timedelta(minutes=10)
_REGULAR = timedelta(hours=1)
_COMPLETE = timedelta(hours=6)


def is_dynamic(record: dict[str, Any]) -> bool:
    """True for a record of the tariff file that is priced dynamically."""
    return str(record.get("tariffForm") or "").strip().lower() == "dynamic"


def dynamic_url(record: dict[str, Any]) -> str | None:
    """The address a dynamic product's prices are published at, or None
    when the record names none that can be used. One operator leaves the
    scheme out; an address that is not http(s) is not followed."""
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
    return url


def _address_key(url: str) -> str:
    """An address without its scheme and a trailing slash, for comparing."""
    parts = urlsplit(url)
    key = parts.netloc.lower() + parts.path.rstrip("/")
    return key + ("?" + parts.query if parts.query else "")


def shared_address(records: list[dict[str, Any]]) -> set[tuple[str, str]]:
    """The dynamic products of one set of records that cannot be priced
    because the file gives them the address of another product of the same
    type: `(tariffType, tariffName)` each. The address answers for one
    product only, and nothing in the file says for which. Where that has
    been checked (`_ANSWERS_FOR`), the product it answers for stays
    usable; otherwise all that share the address are named."""
    groups: dict[tuple[str, str], list[str]] = {}
    for record in records:
        url = dynamic_url(record) if is_dynamic(record) else None
        name = record.get("tariffName") or ""
        if url is None or not name:
            continue
        names = groups.setdefault((str(record.get("tariffType")), _address_key(url)), [])
        if name not in names:
            names.append(name)
    shared: set[tuple[str, str]] = set()
    for (tariff_type, address), names in groups.items():
        if len(names) > 1:
            shared.update((tariff_type, name) for name in names if name != _ANSWERS_FOR.get(address))
    return shared


def standard_rule(url: str | None) -> dict[str, Any] | None:
    """The rule for the address a dynamic product is read at, or None."""
    if not url:
        return None
    parts = urlsplit(url)
    return _STANDARD_RULES.get(parts.netloc.lower() + parts.path.rstrip("/"))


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
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k not in ("start_timestamp", "end_timestamp")]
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


def _kwh_price(component: object) -> float | None:
    """The CHF/kWh figure of one component; its other figures (a base
    price per month, `CHF_m`) are not a price per kWh. Version 2.0.1 of the
    format gives a component as an object whose `energy` holds the figure
    (see the module text); a list as before is read as before."""
    if isinstance(component, dict):
        component = component.get("energy") if "unit" not in component else [component]
        if isinstance(component, dict):
            component = [component]
    if not isinstance(component, list):
        return None
    for item in component:
        if not isinstance(item, dict) or str(item.get("unit") or "").strip().lower() not in _KWH_UNITS:
            continue
        try:
            value = float(item["value"])
        except (KeyError, TypeError, ValueError):
            return None
        return value if math.isfinite(value) else None
    return None


def parse_slots(payload: object, component: str) -> list[dict[str, Any]]:
    """The answer's periods that carry a price for `component`, in order:
    `start`, `end` (aware datetimes) and `rp_kwh`. A period that cannot be
    read is left out rather than failing the whole answer. A price may be
    negative (one operator's dynamic grid price is, in hours of surplus)."""
    prices = payload.get("prices") if isinstance(payload, dict) else None
    if not isinstance(prices, list):
        return []
    slots: dict[datetime, dict[str, Any]] = {}
    for item in prices:
        if not isinstance(item, dict):
            continue
        start, end = _timestamp(item.get("start_timestamp")), _timestamp(item.get("end_timestamp"))
        value = next((_kwh_price(item[key]) for key in _ANSWER_KEYS.get(component, (component,)) if key in item), None)
        if start is None or end is None or end <= start or value is None:
            continue
        slots[start] = {"start": start, "end": end, "rp_kwh": round(value * 100, 4)}
    return [slots[start] for start in sorted(slots)]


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


async def async_fetch_slots(session: ClientSession, url: str, component: str, now: datetime, headers: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """Read a dynamic product's prices for today and tomorrow."""
    async with session.get(request_url(url, now), headers=headers, timeout=ClientTimeout(total=25)) as response:
        response.raise_for_status()
        payload = await response.json(content_type=None)
    return parse_slots(payload, component)
