"""Picks the tariff records that apply to a given day out of an operator's
tariff file.

Operators are required to re-report every year, and many simply append next
year's tariffs to the same file instead of replacing last year's: BKW's
file, for example, carries the complete 2026 and 2027 tariff sets side by
side (2027 first), under identical product names. Parsing such a file
without looking at the validity dates lets whichever year happens to come
last win for one product, and whichever comes first win for another — and
the validity-year diagnostic then reports a year nobody is being billed
for yet.

Pure functions, no Home Assistant imports, so the selection logic can be
exercised against real operator files outside of Home Assistant.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import date, timedelta
from typing import Any


def parse_iso_date(value: object) -> date | None:
    """`YYYY-MM-DD` (optionally followed by a time) -> date, None if the
    value is missing or not in that shape. Lenient on purpose: a record
    with an unparseable date is kept rather than dropped, see
    select_current_tariffs()."""
    if not isinstance(value, str) or len(value) < 10:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


# The records a price is made of; the others (metering, municipal levies)
# follow whichever set these come from.
_PRICED_TYPES = ("electricity", "grid")
# The record types the integration reads at all (see coordinator.py).
_READ_TYPES = (*_PRICED_TYPES, "metering", "regional_fees")

_Dated = list[tuple[date, date | None, dict[str, Any]]]


def _current(dated: _Dated, today: date) -> _Dated:
    return [entry for entry in dated if entry[0] <= today and (entry[1] is None or today <= entry[1])]


def _nearest(dated: _Dated, today: date) -> tuple[_Dated, str]:
    """The set to show when none is valid today: the records sharing the
    earliest future startDate, and failing that the most recent one."""
    future = [start for start, _end, _r in dated if start > today]
    chosen = min(future) if future else max(start for start, _end, _r in dated)
    return [entry for entry in dated if entry[0] == chosen], "upcoming" if future else "expired"


def select_current_tariffs(tariffs: list[dict[str, Any]], today: date) -> tuple[list[dict[str, Any]], str]:
    """The records of `tariffs` that apply on `today`, plus a short reason
    for the log: "current", "upcoming", "expired" or "undated".

    1. Records whose startDate..endDate covers today win (endDate missing
       means open-ended). Records without a parseable startDate are always
       kept — they cannot be told apart by year, and dropping them would
       lose data from operators that leave the dates out altogether.
    2. If no energy (or no grid) record is valid today (the file only holds
       next year's tariffs, published early, or only last year's, not yet
       replaced), the nearest upcoming set of that type is used — the
       records sharing the earliest future startDate — and failing that the
       most recent expired set. Showing the nearest tariffs beats showing
       nothing; the validity-year diagnostic reveals which year is being
       shown. Decided per type, so that a metering fee or a levy that is
       still valid does not hide that the prices have run out. Metering
       fees and levies fall back only together with the prices: an operator
       that stops publishing a levy while its prices go on has dropped it.

    Records valid at the same time come oldest first: a file whose older
    set has no endDate holds two valid records of one name, and the reader
    lets the later one win.
    """
    undated: list[dict[str, Any]] = []
    groups: dict[str, _Dated] = {}
    for record in tariffs:
        start = parse_iso_date(record.get("startDate"))
        if start is None:
            undated.append(record)
            continue
        groups.setdefault(str(record.get("tariffType")), []).append((start, parse_iso_date(record.get("endDate")), record))

    if not groups:
        return list(tariffs), "undated"

    chosen: _Dated = []
    reasons: set[str] = set()
    # The types that decide: the priced ones, or whatever there is in a file without any.
    deciding = [name for name in groups if name in _PRICED_TYPES] or list(groups)
    for name in deciding:
        selected, reason = _current(groups[name], today), "current"
        if not selected:
            selected, reason = _nearest(groups[name], today)
        chosen += selected
        reasons.add(reason)
    overall = next((reason for reason in ("expired", "upcoming", "current") if reason in reasons), "undated")
    for name, dated in groups.items():
        if name in deciding:
            continue
        selected = _current(dated, today)
        if not selected and overall in ("upcoming", "expired"):
            selected = _nearest(dated, today)[0]
        chosen += selected
    position = {id(record): index for index, record in enumerate(tariffs)}
    chosen.sort(key=lambda entry: (entry[0], position[id(entry[2])]))
    return [record for _start, _end, record in chosen] + undated, overall


def next_selection_change(tariffs: list[dict[str, Any]], today: date) -> date | None:
    """The first day after `today` on which select_current_tariffs() can
    give another result: a record begins, or one has ended the day before.
    None when nothing in the file lies ahead."""
    days: list[date] = []
    for record in tariffs:
        if record.get("tariffType") not in _READ_TYPES:
            continue
        start, end = parse_iso_date(record.get("startDate")), parse_iso_date(record.get("endDate"))
        if start is None:
            continue
        if start > today:
            days.append(start)
        if end is not None and today <= end < date.max:  # 9999-12-31: no end
            days.append(end + timedelta(days=1))
    return min(days) if days else None


def select_upcoming_tariffs(tariffs: list[dict[str, Any]], today: date) -> tuple[list[dict[str, Any]], date | None]:
    """The records of the nearest set that starts after `today` — those
    sharing the earliest future startDate — and that date. ([], None) when
    the file holds nothing beyond today's set. Operators publish next
    year's tariffs months ahead (the ElCom deadline is 31 August), so from
    late summer on most files carry both."""
    future: list[tuple[date, dict[str, Any]]] = []
    for record in tariffs:
        start = parse_iso_date(record.get("startDate"))
        if start is not None and start > today:
            future.append((start, record))
    if not future:
        return [], None
    chosen = min(start for start, _r in future)
    return [r for start, r in future if start == chosen], chosen


def records_ahead(tariffs: Iterable[dict[str, Any]], today: date) -> list[dict[str, Any]]:
    """The records that begin after `today`; [] unless there is a price
    among them. For next year's tariffs in a file of their own."""
    ahead = [r for r in tariffs if (start := parse_iso_date(r.get("startDate"))) is not None and start > today]
    return ahead if any(r.get("tariffType") in _PRICED_TYPES for r in ahead) else []


def with_records_ahead(tariffs: list[dict[str, Any]], ahead: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """`tariffs` with the records of next year's file added, unless the
    file itself reaches as far: then it is the one to go by."""
    begins = [start for r in ahead if (start := parse_iso_date(r.get("startDate"))) is not None]
    if not begins:
        return tariffs
    own = [start for r in tariffs if r.get("tariffType") in _PRICED_TYPES and (start := parse_iso_date(r.get("startDate")))]
    if any(start >= min(begins) for start in own):
        return tariffs
    # Levies of the coming year without prices give way to the file that has both.
    kept = [r for r in tariffs if (start := parse_iso_date(r.get("startDate"))) is None or start < min(begins)]
    return [*kept, *ahead]


_YEAR = re.compile(r"[\s(\[,;/_-]*(?<!\d)20\d\d(?!\d)[)\]]*")


def _without_year(name: str) -> str:
    return " ".join(_YEAR.sub(" ", name).split()).casefold()


def name_in_set(wanted: str | None, names: Iterable[str]) -> str | None:
    """The name the product `wanted` has in a set of records: its own, or
    the one name that differs from it in the year only. Some operators
    write the year into the name ("Basis Netz" becomes "Basis Netz
    2027"), which makes the same product a new one every January. None
    when there is no such name or more than one."""
    known = list(dict.fromkeys(names))
    if not wanted or wanted in known:
        return wanted or None
    plain = _without_year(wanted)
    same = [name for name in known if plain and _without_year(name) == plain]
    return same[0] if len(same) == 1 else None


_SECONDARY_METER_MARKERS = (
    "zweitzähler",
    "zweitzaehler",
    "compteurs secondaires",
    "compteur secondaire",
    "contatori secondari",
    "contatore secondario",
    "secondary meter",
)


def is_secondary_meter_fee(record: dict[str, Any]) -> bool:
    """True for a regional-fee record that applies to secondary meters
    only. BKW lists a reduced "Konzessionsabgabe für Zweitzähler" next to
    the regular concession fee of the same municipality; both carry the
    same municipality name, and the secondary-meter one comes later in the
    file, so it would silently replace the regular levy. The marker is
    looked for in the record's name and comment, in the four national
    languages and English."""
    text = f"{record.get('tariffName', '')} {record.get('comment', '')}".lower()
    return any(marker in text for marker in _SECONDARY_METER_MARKERS)


def tariff_validity_end(tariffs: list[dict[str, Any]]) -> date | None:
    """The latest endDate among the given (already selected) records, or
    None when none carries one — shown in the diagnostics. When the
    selection has to be redone is told by next_selection_change()."""
    ends = [e for e in (parse_iso_date(r.get("endDate")) for r in tariffs) if e is not None]
    return max(ends) if ends else None
