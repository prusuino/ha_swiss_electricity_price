"""Fetches the official ElCom directory of Swiss grid operators and their
registered machine-readable tariff file link, via the LINDAS (Linked Data
Service) SPARQL endpoint.

Every Swiss distribution grid operator is legally required (Art. 7b para. 1
StromVV) to publish its tariffs as a machine-readable JSON file and report
the download link to ElCom annually. ElCom publishes this as open government
data on LINDAS. Data quality varies a lot in practice: some operators report
a working direct link to the JSON file, others only their general company
website, and — importantly — some report a URL ending in .json that is
simply dead (moved, removed, or never valid) since ElCom does not itself
verify what operators report. Every request to an operator's host carries
the integration's own User-Agent (OPERATOR_REQUEST_HEADERS): some hosts
reject the default one, see const.py. A URL merely *looking* like a direct JSON
link is therefore not a reliable signal on its own, so direct links are
live-verified (a GET that sniffs the start of the body) before being
labeled — see async_verify_direct_links() and resolve_tariff_url() below.
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any
from urllib.parse import urlsplit

from aiohttp import ClientSession, ClientTimeout

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

from .const import LINDAS_SPARQL_URL, OPERATOR_REQUEST_HEADERS

_LOGGER = logging.getLogger(__name__)

_VERIFY_CONCURRENCY = 40
_VERIFY_TIMEOUT_SECONDS = 4

_DIRECTORY_QUERY = """
PREFIX schema: <http://schema.org/>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
PREFIX cube: <https://cube.link/>
PREFIX : <https://energy.ld.admin.ch/elcom/electricityprice/dimension/>

SELECT DISTINCT ?operator ?identifier ?name ?url
WHERE {{
 <https://energy.ld.admin.ch/elcom/electricityprice> cube:observationSet/cube:observation ?obs .
  ?obs
    :period "{year}"^^xsd:gYear;
    :operator ?operator;
    :urltr ?url .
  ?operator schema:name ?name ;
            schema:identifier ?identifier .
  FILTER(isLiteral(?identifier))
}}
ORDER BY ?name
"""


def _is_direct_json_url(url: str) -> bool:
    return url.strip().lower().rstrip("/").endswith(".json")


def _with_scheme(url: str) -> str:
    url = url.strip()
    return url if url.startswith("http") else "https://" + url


def _looks_like_json(body: bytes) -> bool:
    """Sniff the start of a response body (UTF-8 BOM and whitespace
    tolerated) for a JSON object or array."""
    return body.lstrip(b"\xef\xbb\xbf \t\r\n")[:1] in (b"{", b"[")


async def _verify_reachable(session: ClientSession, url: str) -> bool:
    """Live-check whether a URL that looks like a direct JSON link actually
    serves JSON. A URL merely ending in .json is not enough — ElCom's
    registry is self-reported and often stale (moved or removed files) —
    and an HTTP status check alone is not enough either: many Swiss
    municipal/CMS-hosted sites answer a missing path with a "soft 404"
    (HTTP 200 with an HTML error or SPA shell page) instead of a real 404,
    which a status-only check would wrongly accept. So this does a real GET
    and sniffs the start of the body for JSON rather than trusting the
    status code alone."""
    try:
        async with session.get(
            url, headers=OPERATOR_REQUEST_HEADERS, timeout=ClientTimeout(total=_VERIFY_TIMEOUT_SECONDS), allow_redirects=True
        ) as resp:
            if resp.status >= 400:
                _LOGGER.debug("Registered link %s answered HTTP %s", url, resp.status)
                return False
            chunk = await resp.content.read(200)
    except Exception as err:  # noqa: BLE001 - any failure simply means "not a usable direct link"
        _LOGGER.debug("Registered link %s not reachable: %s", url, err)
        return False
    return _looks_like_json(chunk)


async def async_verify_direct_links(hass: HomeAssistant, operators: list[dict[str, Any]]) -> None:
    """Live-check the given operators' registered links (only those that
    look like direct JSON links) and clear likely_direct where the check
    fails. Mutates the dicts in place. Meant to be called for the handful
    of operators about to be shown, not for the whole directory — every
    check is one GET against that operator's own host."""
    session = async_get_clientsession(hass)
    semaphore = asyncio.Semaphore(_VERIFY_CONCURRENCY)
    candidates = [o for o in operators if o["likely_direct"]]

    async def _check(op: dict[str, Any]) -> None:
        async with semaphore:
            op["likely_direct"] = await _verify_reachable(session, _with_scheme(op["url"]))

    await asyncio.gather(*(_check(op) for op in candidates))


async def async_fetch_operator_directory(
    hass: HomeAssistant, year: int | None = None, verify: bool = True
) -> list[dict[str, Any]]:
    """Fetch all Swiss grid operators and their registered tariff file link
    for the given year (defaults to the current year).

    Returns a list of dicts: id (ElCom operator IRI), uid (Swiss company UID),
    name, url (as registered — may or may not be a direct JSON link), and
    likely_direct (bool). When verify=True, any URL that looks like a direct
    JSON link is live-checked with a GET request and likely_direct only
    stays True if that check actually succeeds — a URL shape alone is not a
    reliable signal, see module docstring. The config flow passes
    verify=False and verifies only the operators it shows, via
    async_verify_direct_links(). Operators without a direct link may still
    work via resolve_tariff_url()'s scrape fallback, or may not work at all;
    for those, likely_direct is always False without a live check (would
    require fetching and scanning every operator's page, which is far more
    expensive).
    """
    year = year or dt_util.now().year
    session = async_get_clientsession(hass)
    query = _DIRECTORY_QUERY.format(year=year)
    headers = {
        "Content-Type": "application/sparql-query",
        "Accept": "application/sparql-results+json",
    }
    async with session.post(LINDAS_SPARQL_URL, data=query, headers=headers, timeout=ClientTimeout(total=30)) as resp:
        resp.raise_for_status()
        data = await resp.json(content_type=None)

    operators: dict[str, dict[str, Any]] = {}
    for row in data.get("results", {}).get("bindings", []):
        op_id = row["operator"]["value"]
        name = row["name"]["value"]
        url = row["url"]["value"]
        operators[op_id] = {
            "id": op_id,
            "uid": row["identifier"]["value"],
            "name": name,
            "url": url,
            "likely_direct": _is_direct_json_url(url),
        }

    if verify:
        await async_verify_direct_links(hass, list(operators.values()))

    return sorted(operators.values(), key=lambda o: o["name"].lower())


_OPERATOR_URL_QUERY = """
PREFIX schema: <http://schema.org/>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
PREFIX cube: <https://cube.link/>
PREFIX : <https://energy.ld.admin.ch/elcom/electricityprice/dimension/>

SELECT ?url
WHERE {{
 <https://energy.ld.admin.ch/elcom/electricityprice> cube:observationSet/cube:observation ?obs .
  ?obs
    :period "{year}"^^xsd:gYear;
    :operator <{operator_id}>;
    :urltr ?url .
}}
LIMIT 1
"""


async def async_fetch_operator_url(
    hass: HomeAssistant, operator_id: str, year: int | None = None
) -> str | None:
    """Look up a single operator's currently registered tariff file URL for
    the given year (defaults to the current year) — a light, targeted query
    used to periodically re-check for a newer/changed registration without
    re-fetching the entire ~600-operator directory. Returns None if the
    operator has no entry for that year (e.g. not yet reported)."""
    year = year or dt_util.now().year
    session = async_get_clientsession(hass)
    query = _OPERATOR_URL_QUERY.format(year=year, operator_id=operator_id)
    headers = {
        "Content-Type": "application/sparql-query",
        "Accept": "application/sparql-results+json",
    }
    async with session.post(LINDAS_SPARQL_URL, data=query, headers=headers, timeout=ClientTimeout(total=30)) as resp:
        resp.raise_for_status()
        data = await resp.json(content_type=None)
    bindings = data.get("results", {}).get("bindings", [])
    return bindings[0]["url"]["value"] if bindings else None


_GRID_PRICES_QUERY = """
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
PREFIX cube: <https://cube.link/>
PREFIX : <https://energy.ld.admin.ch/elcom/electricityprice/dimension/>

SELECT DISTINCT ?name ?price
WHERE {{
 <https://energy.ld.admin.ch/elcom/electricityprice> cube:observationSet/cube:observation ?obs .
  ?obs
    :period "{year}"^^xsd:gYear;
    :operator <{operator_id}>;
    :gridusagename ?name;
    :gridworkingprice ?price .
}}
LIMIT 400
"""


async def async_fetch_grid_working_prices(
    hass: HomeAssistant, operator_id: str, year: int | None = None
) -> list[tuple[str, float]]:
    """What an operator reported to ElCom for the year (the current one by
    default): the grid products it named for the consumption profiles and
    their price per kWh, in Rp/kWh and without the national levies. Used
    to tell whether the grid price of its tariff file contains those
    levies (see grid_contains_levies). [] when it reported none."""
    year = year or dt_util.now().year
    session = async_get_clientsession(hass)
    query = _GRID_PRICES_QUERY.format(year=year, operator_id=operator_id)
    headers = {
        "Content-Type": "application/sparql-query",
        "Accept": "application/sparql-results+json",
    }
    async with session.post(LINDAS_SPARQL_URL, data=query, headers=headers, timeout=ClientTimeout(total=15)) as resp:
        resp.raise_for_status()
        data = await resp.json(content_type=None)
    prices: list[tuple[str, float]] = []
    for row in data.get("results", {}).get("bindings", []):
        try:
            prices.append((row["name"]["value"].strip(), float(row["price"]["value"])))
        except (KeyError, TypeError, ValueError):
            continue
    return prices


def grid_contains_levies(
    reported: list[tuple[str, float]], products: dict[str, list[float]], levies: float
) -> bool | None:
    """Whether the grid prices of an operator's tariff file contain the
    national levies, from what it reported to ElCom.

    `reported` are the (product name, Rp/kWh) pairs of
    async_fetch_grid_working_prices, which never contain the levies;
    `products` the rates in Rp/kWh of the file's grid products by name.
    ElCom's figure is an average over a consumption profile, so it lies
    between a product's lowest and highest rate: as they stand when the
    file leaves the levies out, moved down by the levies when it contains
    them. True or False when every product that can be told says the
    same; None when none can be told (other names, rates further apart
    than the levies) or they disagree."""
    by_name = {name.strip().lower(): rates for name, rates in products.items() if rates}
    with_levies = without = 0
    tolerance = 0.06
    for name, price in reported:
        rates = by_name.get(name.lower())
        if not rates:
            continue
        low, high = min(rates) - tolerance, max(rates) + tolerance
        fits_without = low <= price <= high
        fits_with = low - levies <= price <= high - levies
        if fits_with and not fits_without:
            with_levies += 1
        elif fits_without and not fits_with:
            without += 1
    if with_levies and not without:
        return True
    if without and not with_levies:
        return False
    return None


_LINK_RE = re.compile(r"""href=["']([^"']+\.json(?:\?[^"']*)?)["']""", re.IGNORECASE)
# Links every modern site carries that are JSON but not tariffs: a web-app
# manifest next to the favicons was picked up for five operators in the
# 11/2026 survey.
_NOT_A_TARIFF = ("manifest", "webmanifest", "favicon", "/wp-json", "schema", "sitemap")
_TARIFF_HINTS = ("tarif", "tariff", "strom", "preis", "price", "prix", "prezz", "energ", "elcom", "maschin", "machine")


def _tariff_links(html: str) -> list[str]:
    """The .json links on an operator's page that are not site furniture,
    the most plausible first: those whose address mentions tariffs or
    prices, each group in the order of the page."""
    candidates: list[str] = []
    for found in _LINK_RE.findall(html):
        low = found.lower()
        if any(marker in low for marker in _NOT_A_TARIFF):
            continue
        if found not in candidates:
            candidates.append(found)
    return sorted(candidates, key=lambda found: not any(hint in found.lower() for hint in _TARIFF_HINTS))


def _pick_tariff_link(html: str) -> str | None:
    """The most plausible tariff-file link on an operator's page."""
    return next(iter(_tariff_links(html)), None)


def _absolute(url: str, found: str) -> str:
    """A link found on the page `url` as a full address."""
    if found.startswith("/"):
        parts = urlsplit(url)
        return f"{parts.scheme}://{parts.netloc}{found}"
    if not found.startswith("http"):
        return url.rsplit("/", 1)[0] + "/" + found
    return found


async def async_other_tariff_urls(hass: HomeAssistant, registered_url: str, known: str) -> list[str]:
    """The other tariff files an operator's page links besides `known`, at
    most three: some operators list one file per year on one page. []
    for a registration that leads to a file directly."""
    url = _with_scheme(registered_url)
    if _is_direct_json_url(url):
        return []
    session = async_get_clientsession(hass)
    async with session.get(url, headers=OPERATOR_REQUEST_HEADERS, timeout=ClientTimeout(total=25)) as resp:
        resp.raise_for_status()
        body = await resp.read()
    if _looks_like_json(body):
        return []
    links = [_absolute(url, found) for found in _tariff_links(body.decode("utf-8", errors="replace"))]
    return [link for link in links if link != known][:3]


async def async_resolve_tariff_url(hass: HomeAssistant, registered_url: str) -> str:
    """Resolve an operator's registered URL to an actual machine-readable
    tariff JSON URL.

    If the registered URL already points directly at a .json file, it is
    used as-is. Otherwise the URL is fetched: if what comes back is itself
    the JSON file — some operators register a short address that redirects
    to the file, e.g. BKW's "/de/tarife-json" — the final URL of that
    response is used. Otherwise the page is scanned for a link to a .json
    file (the auto-discovery approach for operators that publish a
    "tariffs" page rather than a stable direct link). Raises ValueError if
    no JSON file can be found either way.
    """
    url = _with_scheme(registered_url)

    if _is_direct_json_url(url):
        return url

    session = async_get_clientsession(hass)
    async with session.get(url, headers=OPERATOR_REQUEST_HEADERS, timeout=ClientTimeout(total=25)) as resp:
        resp.raise_for_status()
        body = await resp.read()
        final_url = str(resp.url)

    if _looks_like_json(body):
        return final_url

    html = body.decode("utf-8", errors="replace")
    found = _pick_tariff_link(html)
    if not found:
        raise ValueError(
            f"No machine-readable tariff file could be found at the registered URL ({registered_url})"
        )
    return _absolute(url, found)
