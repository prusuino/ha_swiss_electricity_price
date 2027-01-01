"""Price-over-time helpers: the hourly price curve for today and tomorrow,
today's minimum/maximum/average, and the next moment the price (or tariff
level) changes.

Swiss tariffs are time-of-use schedules, not market prices, so the whole
curve is known in advance from the parsed windows: it is simply the
combined price evaluated at future moments. The curve is exposed in the
shape many dashboard cards already understand from market-price
integrations (`raw_today` / `raw_tomorrow`, one entry per hour with
`start`, `end`, `value`), so existing chart examples work unchanged.

Everything here is evaluated when an entity writes its state — at every
window boundary and at midnight — never on a timer of its own, and the
functions take the price as a callable so the automatic and the manual
entry share them.

An entry on a dynamic product (see dynamic_prices.py) is the exception to
"known in advance": its prices are published a day ahead, by the quarter
of an hour. Its curve has one entry per quarter of an hour and ends where
the published prices end.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta, timezone
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .const import CONF_ENERGY_PRODUCT, CONF_GRID_PRODUCT, CONF_MANUAL_HIGH_RP, CONF_MUNICIPALITY
from .coordinator import current_rate, next_switch_time, standard_in_force
from .dynamic_prices import LEVEL_DYNAMIC, QUARTER
from .levies import Levies, entry_levies
from .localization import tariff_level_text
from .municipal_levy import levy_of_entry

# (combined price in CHF/kWh or None, canonical tariff-level key or None) at a moment
PriceAt = Callable[[datetime], tuple[float | None, str | None]]

# A time-of-use schedule repeats at least yearly (seasonal windows), so a
# change that has not come within this horizon never comes: flat tariff.
_CHANGE_HORIZON = timedelta(days=400)

# A dynamic price is known as far as it is published, a day ahead as a
# rule. Past the last published quarter-hour nothing more can change but
# the operator's standard tariff taking its place, which is decided the
# evening before: two days cover it.
_PAST_PUBLISHED = timedelta(days=2)


def municipal_rate(data: dict[str, Any], municipality: str) -> Callable[[datetime], float]:
    """The municipal levy (Rp/kWh) on the entry's price as a function of
    time: today's, and from the day the file's next set applies that one's
    (today's stays where the next set does not name the municipality)."""
    today_rp = (levy_of_entry(data, municipality) or {}).get("rp_kwh") or 0.0
    following = data.get("following")
    next_levy = levy_of_entry(following, municipality) if following else None
    if following is None or next_levy is None:
        return lambda _when: today_rp
    next_rp = next_levy.get("rp_kwh") or 0.0
    return lambda when: next_rp if when >= following["from"] else today_rp


def combined_price_at(
    energy: dict[str, Any], grid: dict[str, Any], municipality_rp: Callable[[datetime], float], levies: Levies
) -> PriceAt:
    """The automatic entry's combined price (energy + grid rate active at
    the moment, municipality levy, the levies and VAT) as a function of
    time — the same arithmetic as the combined-price sensor's state. The
    level is the one of the tariff-level sensor (see level_in_force)."""

    def price_at(when: datetime) -> tuple[float | None, str | None]:
        energy_rp = current_rate(energy, when)[0]
        level = level_in_force(energy, grid, when)
        grid_rp = current_rate(grid, when)[0]
        if energy_rp is None or grid_rp is None:
            # A dynamic product without a published price for that moment:
            # no price, rather than one that lacks a part.
            return None, level
        return levies.total_chf(energy_rp, grid_rp, municipality_rp(when), when=when), level

    return price_at


def is_dynamic_price(products: list[dict[str, Any]]) -> bool:
    """True when one of the products behind a price is a dynamic one."""
    return any(product.get("dynamic") for product in products)


def hour_mean(price_at: PriceAt) -> PriceAt:
    """The price of a clock hour as the mean of its four quarters, for the
    hourly curve of the actions; None when a quarter has no price yet."""

    def mean_at(when: datetime) -> tuple[float | None, str | None]:
        # Stepped in UTC, so that the hour that comes twice in autumn is
        # told apart from its repetition.
        start = when.replace(minute=0, second=0, microsecond=0).astimezone(timezone.utc)
        quarters = [price_at((start + QUARTER * index).astimezone(when.tzinfo)) for index in range(4)]
        values = [value for value, _level in quarters if value is not None]
        if len(values) < len(quarters):
            return None, quarters[0][1]
        return round(sum(values) / 4, 5), quarters[0][1]

    return mean_at


def manual_price_at(data: dict[str, Any], levies: Levies) -> PriceAt:
    """The manual entry's combined price (entered rate + levies, VAT) as a
    function of time."""

    def price_at(when: datetime) -> tuple[float | None, str | None]:
        rp, level = current_rate(data, when)
        if rp is None:
            return None, level
        return levies.total_chf(rp, 0.0, when=when), level

    return price_at


def level_in_force(energy: dict[str, Any], grid: dict[str, Any], when: datetime) -> str | None:
    """The tariff level of an entry: the energy product's, as high and low
    tariff are its rates. With one rate for energy and a dynamic grid
    product the price is a dynamic one, though, and not a flat rate. A
    grid product whose standard tariff applies in its place leaves the
    level to the energy product."""
    level = current_rate(energy, when)[1]
    if level != "flat":
        return level
    following = grid.get("following")
    if following and when >= following["from"]:
        grid = following["product"]
    if grid.get("dynamic") and standard_in_force(grid, when) is None:
        return LEVEL_DYNAMIC
    # One rate for energy (all year, or in this season) with a high and a
    # low rate for the grid: the price still changes, with the grid's.
    grid_level = current_rate(grid, when)[1]
    return grid_level if grid_level in ("high", "low", "medium") else level


def entry_level_at(
    coordinator: DataUpdateCoordinator[dict[str, Any]], entry: ConfigEntry
) -> tuple[Callable[[datetime], str | None], list[dict[str, Any]]] | None:
    """The entry's tariff level as a function of time, plus the products
    whose windows mark its changes: energy and grid product (see
    level_in_force), or the manual entry's own windows. None while the
    energy product is not in the fetched data."""
    data = coordinator.data or {}
    if CONF_MANUAL_HIGH_RP in entry.data:
        return (level_at(data), [data]) if data else None
    energy = data.get("energy", {}).get(entry.data.get(CONF_ENERGY_PRODUCT))
    if not energy:
        return None
    grid = data.get("grid", {}).get(entry.data.get(CONF_GRID_PRODUCT)) or {}
    return (lambda when: level_in_force(energy, grid, when)), ([energy, grid] if grid and not grid.get("dynamic") else [energy])


def entry_has_levels(coordinator: DataUpdateCoordinator[dict[str, Any]], entry: ConfigEntry) -> bool:
    """Whether the entry's tariff has a high and a low level at all: two
    rates for energy, or for the grid where its rates are fixed ones."""
    data = coordinator.data or {}
    if CONF_MANUAL_HIGH_RP in entry.data:
        return data.get("low_rp_kwh") is not None
    energy = data.get("energy", {}).get(entry.data.get(CONF_ENERGY_PRODUCT)) or {}
    grid = data.get("grid", {}).get(entry.data.get(CONF_GRID_PRODUCT)) or {}
    return energy.get("low_rp_kwh") is not None or (not grid.get("dynamic") and grid.get("low_rp_kwh") is not None)


def level_at(product: dict[str, Any]) -> Callable[[datetime], str | None]:
    """The product's canonical tariff-level key as a function of time."""

    def _level_at(when: datetime) -> str | None:
        return current_rate(product, when)[1]

    return _level_at


def localized(attributes: dict[str, Any], hass: HomeAssistant) -> dict[str, Any]:
    """Replace the canonical `next_level_key` by the translated `next_level`
    shown to the user, like the `tariff_level` attribute."""
    attributes = dict(attributes)
    attributes["next_level"] = tariff_level_text(attributes.pop("next_level_key", None), hass)
    return attributes


def entry_price_at(coordinator: DataUpdateCoordinator[dict[str, Any]], entry: ConfigEntry) -> tuple[PriceAt, list[dict[str, Any]]] | None:
    """The configured entry's combined price function plus the products
    whose windows mark its boundaries — automatic or manual entry alike.
    None while the configured products (or the chosen municipality, in a
    file that has a municipality section) are not in the fetched data."""
    data = coordinator.data or {}
    levies = entry_levies(entry, data)
    if CONF_MANUAL_HIGH_RP in entry.data:
        return (manual_price_at(data, levies), [data]) if data else None
    energy = data.get("energy", {}).get(entry.data.get(CONF_ENERGY_PRODUCT))
    grid = data.get("grid", {}).get(entry.data.get(CONF_GRID_PRODUCT))
    if not energy or not grid:
        return None
    municipality = entry.data.get(CONF_MUNICIPALITY, "")
    if levy_of_entry(data, municipality) is None:
        return None
    return combined_price_at(energy, grid, municipal_rate(data, municipality), levies), [energy, grid]


def entry_level_product(coordinator: DataUpdateCoordinator[dict[str, Any]], entry: ConfigEntry) -> dict[str, Any] | None:
    """The product whose windows define the tariff level: the configured
    energy product, or the manual entry's own windows."""
    data = coordinator.data or {}
    if CONF_MANUAL_HIGH_RP in entry.data:
        return data or None
    return data.get("energy", {}).get(entry.data.get(CONF_ENERGY_PRODUCT)) or None


def level_segments(level_at: Callable[[datetime], str | None], products: list[dict[str, Any]], start: datetime, end: datetime) -> Iterator[tuple[datetime, datetime, str | None]]:
    """Yields (start, end, level key) stretches of constant tariff level,
    beginning with the stretch in force at `start` (with its true start,
    found by walking forward from a week earlier — time-of-use schedules
    repeat weekly at most, apart from seasons) and ending with the one in
    force at `end` (with its true end). A flat tariff yields nothing."""
    t = start - timedelta(days=7)
    level = level_at(t)
    while t < end:
        change = next_change(level_at, products, t)
        if change is None:
            return
        if change > start:
            yield t, change, level
        t = change
        level = level_at(t)


def segment_containing(level_at: Callable[[datetime], str | None], products: list[dict[str, Any]], moment: datetime) -> tuple[datetime, datetime, str | None] | None:
    """The stretch of constant tariff level around `moment`, or None for a
    flat tariff."""
    for seg_start, seg_end, level in level_segments(level_at, products, moment, moment):
        if seg_start <= moment < seg_end:
            return seg_start, seg_end, level
    return None


def hourly_slots(
    price_at: PriceAt, start: datetime, end: datetime, step: timedelta = timedelta(hours=1), known_only: bool = False
) -> list[dict[str, Any]]:
    """One entry per clock hour (or per `step`) from `start` (inclusive)
    to `end` (exclusive), each holding the price in force at the start of
    that stretch. Stepping in UTC keeps the slots right across a DST
    change (23 or 25 entries on those days) while the printed times stay
    local. With `known_only`, stretches without a price are left out — a
    dynamic price is not known beyond what the operator has published."""
    tz = start.tzinfo
    slots: list[dict[str, Any]] = []
    t = start.astimezone(timezone.utc)
    end_utc = end.astimezone(timezone.utc)
    while t < end_utc:
        nxt = min(t + step, end_utc)
        value, _level = price_at(t.astimezone(tz))
        if value is not None or not known_only:
            slots.append({"start": t.astimezone(tz).isoformat(), "end": nxt.astimezone(tz).isoformat(), "value": value})
        t = nxt
    return slots


def cheapest_window(price_at: PriceAt, start: datetime, end: datetime, duration: timedelta) -> dict[str, Any] | None:
    """The unbroken stretch of length `duration` between `start` and `end`
    with the lowest mean price: `start`, `end` (aware datetimes) and
    `value`. The earliest of several equally cheap ones. None when no
    stretch of that length has a price throughout.

    The price holds for a quarter of an hour at least, so the mean over a
    moving stretch is lowest where the stretch begins or ends on a change
    of price: only those positions are looked at. Counted in UTC, so that a
    stretch across a clock change has its true length."""
    tz = start.tzinfo
    first, last = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
    # The moments the price may change at, with the price from each on.
    edges = [first]
    t = first.replace(minute=first.minute - first.minute % 15, second=0, microsecond=0) + QUARTER
    while t < last:
        edges.append(t)
        t += QUARTER
    prices = [price_at(edge.astimezone(tz))[0] for edge in edges]
    edges.append(last)
    # Price times seconds, and the number of stretches without a price, up to each edge.
    paid, gaps = [0.0], [0]
    for index, price in enumerate(prices):
        seconds = (edges[index + 1] - edges[index]).total_seconds()
        paid.append(paid[-1] + (price or 0.0) * seconds)
        gaps.append(gaps[-1] + (price is None))

    def mean_from(begin: datetime) -> float | None:
        finish = begin + duration
        a, b = bisect_right(edges, begin) - 1, bisect_left(edges, finish)
        if gaps[b] > gaps[a]:
            return None
        cost = paid[b] - paid[a]
        cost -= (prices[a] or 0.0) * (begin - edges[a]).total_seconds()
        cost -= (prices[b - 1] or 0.0) * (edges[b] - finish).total_seconds()
        return round(cost / duration.total_seconds(), 5)

    best: tuple[float, datetime] | None = None
    for begin in sorted({*edges, *(edge - duration for edge in edges)}):
        if begin < first or begin + duration > last:
            continue
        mean = mean_from(begin)
        if mean is not None and (best is None or mean < best[0]):
            best = (mean, begin)
    if best is None:
        return None
    return {"start": best[1].astimezone(tz), "end": (best[1] + duration).astimezone(tz), "value": best[0]}


def extreme_of_day(price_at: PriceAt, now: datetime, lowest: bool) -> dict[str, Any] | None:
    """The stretch of today with the lowest (or highest) price by the
    quarter-hour: `start`, `end` (aware datetimes) and `value`. The first
    one where the price is reached more than once; it lasts as long as
    the price stays the same without a gap. None while no price of today
    is known."""
    today = dt_util.start_of_local_day(now)
    slots = hourly_slots(price_at, today, dt_util.start_of_local_day(now + timedelta(days=1)), QUARTER, known_only=True)
    if not slots:
        return None
    value = (min if lowest else max)(slot["value"] for slot in slots)
    first = next(index for index, slot in enumerate(slots) if slot["value"] == value)
    last = first
    while last + 1 < len(slots) and slots[last + 1]["value"] == value and slots[last + 1]["start"] == slots[last]["end"]:
        last += 1
    return {
        "start": datetime.fromisoformat(slots[first]["start"]),
        "end": datetime.fromisoformat(slots[last]["end"]),
        "value": value,
    }


def next_change(value_at: Callable[[datetime], object], products: list[dict[str, Any]], now: datetime) -> datetime | None:
    """The first window boundary after `now` at which `value_at` returns
    something other than it does now, or None when it never does within
    the horizon (flat tariff). Boundaries come from the products' windows
    (plus midnight), so weekday- and month-restricted windows are covered
    without stepping through every minute."""
    current = value_at(now)
    t = now
    limit = _search_limit(products, now)
    while t < limit:
        t = next_switch_time(products, t)
        if value_at(t) != current:
            return t
    return None


def _search_limit(products: list[dict[str, Any]], now: datetime) -> datetime:
    """How far next_change looks ahead. With a dynamic product the moments
    to look at are the quarters of an hour, 38 400 of them in 400 days:
    without a price from now on (the operator does not answer) none of
    them is a change, and going through them all held Home Assistant up
    for many seconds at every update. The search ends two days after the
    last published price instead."""
    published: list[datetime] = []
    dynamic = False
    for product in products:
        for candidate in (product, (product.get("following") or {}).get("product") or {}):
            if candidate.get("dynamic_active"):
                dynamic = True
                slots = candidate.get("slots") or []
                if slots:
                    published.append(slots[-1]["end"])
    if not dynamic:
        return now + _CHANGE_HORIZON
    return max([now, *published]) + _PAST_PUBLISHED


def schedule_attributes(price_at: PriceAt, products: list[dict[str, Any]], now: datetime) -> dict[str, Any]:
    """The attributes shared by the combined-price sensors: today's and
    tomorrow's hourly curve, today's extremes and average, the price one
    hour from now, and the next price change (moment, price, level key —
    the caller translates the level)."""
    today = dt_util.start_of_local_day(now)
    tomorrow = dt_util.start_of_local_day(now + timedelta(days=1))
    day_after = dt_util.start_of_local_day(now + timedelta(days=2))
    # A dynamic price: by the quarter-hour, and only as far as published.
    dynamic = is_dynamic_price(products)
    step = QUARTER if dynamic else timedelta(hours=1)
    raw_today = hourly_slots(price_at, today, tomorrow, step, known_only=dynamic)
    raw_tomorrow = hourly_slots(price_at, tomorrow, day_after, step, known_only=dynamic)
    values = [s["value"] for s in raw_today if s["value"] is not None]
    change = next_change(price_at, products, now)
    next_value, next_level = price_at(change) if change else (None, None)
    return {
        "raw_today": raw_today,
        "raw_tomorrow": raw_tomorrow,
        "min_today": min(values) if values else None,
        "max_today": max(values) if values else None,
        "avg_today": round(sum(values) / len(values), 5) if values else None,
        "price_next_hour": price_at((now.astimezone(timezone.utc) + timedelta(hours=1)).astimezone(now.tzinfo))[0],
        "next_change": change.isoformat() if change else None,
        "next_price": next_value,
        "next_level_key": next_level,
    }


def level_change_attributes(level_at: Callable[[datetime], str | None], products: list[dict[str, Any]], now: datetime) -> dict[str, Any]:
    """`next_change` / `next_level_key` for the tariff-level entities: the
    next moment the level itself changes (the caller translates the key).
    A dynamic product has one level only; the end of its published prices
    is not a change of level."""
    if is_dynamic_price(products):
        return {"next_change": None, "next_level_key": None}
    change = next_change(level_at, products, now)
    return {
        "next_change": change.isoformat() if change else None,
        "next_level_key": level_at(change) if change else None,
    }
