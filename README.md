# Swiss Electricity Price (ElCom)

![Swiss Electricity Price](https://raw.githubusercontent.com/prusuino/ha_swiss_electricity_price/main/docs/readme-header.png)

[![marketplace_badge](https://img.shields.io/badge/Marketplace-Default-41BDF5.svg)](https://hacs.xyz/docs/marketplace/)
[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](https://github.com/prusuino/ha_swiss_electricity_price/blob/main/LICENSE)
[![Release](https://img.shields.io/github/v/release/prusuino/ha_swiss_electricity_price)](https://github.com/prusuino/ha_swiss_electricity_price/releases)
[![Validate](https://github.com/prusuino/ha_swiss_electricity_price/actions/workflows/validate.yml/badge.svg)](https://github.com/prusuino/ha_swiss_electricity_price/actions/workflows/validate.yml)
[![Tests](https://github.com/prusuino/ha_swiss_electricity_price/actions/workflows/tests.yml/badge.svg)](https://github.com/prusuino/ha_swiss_electricity_price/actions/workflows/tests.yml)
[![Home Assistant](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2Fprusuino%2Fha_swiss_electricity_price%2Fmain%2Fhacs.json&query=%24.homeassistant&label=Home%20Assistant&suffix=%2B&color=41BDF5)](https://www.home-assistant.io/)
[![Quality scale](https://img.shields.io/badge/Quality%20Scale-Platinum-e5e4e2.svg)](https://developers.home-assistant.io/docs/core/integration-quality-scale/)
[![Downloads](https://img.shields.io/github/downloads/prusuino/ha_swiss_electricity_price/total?label=Downloads&color=brightgreen)](https://github.com/prusuino/ha_swiss_electricity_price/releases)
<a href="https://www.buymeacoffee.com/prusuino"><img src="https://cdn.buymeacoffee.com/buttons/v2/default-yellow.png" alt="Buy Me a Coffee" height="20"></a>

A Home Assistant custom integration that works with **any Swiss electricity grid operator**, based on the legally mandated "machine-readable tariffs" data file (ElCom/StromVV requirement).

## Highlights

- **Any Swiss grid operator**: the tariff file every operator has to publish is found through ElCom's official registry
- **Dynamic tariffs**: prices by the quarter of an hour, a day ahead, where your operator offers them
- **High and low tariff by the clock**: the rate in force, the next change, a binary sensor and a tariff calendar
- **One price to automate on**: energy, grid, levies and VAT in one sensor, with the curve for today and tomorrow
- **Your bill, not an average**: municipal and cantonal levies, with and without VAT, as your operator publishes them
- **Next year's tariffs ahead of time**: the price of the coming period and the change in percent
- **A price card of its own**: the curve of today and tomorrow and the cheapest stretch for a run, without another card
- **For automations and other tools**: three actions (price at a moment, price schedule, cheapest window for a load), the price curve as attributes, and the moments of the lowest and highest price

![Example dashboard with the current price, high and low tariff, the next price change, the price curve of the last 48 hours and the price components](docs/dashboard.png)

[![Open in Marketplace](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=prusuino&repository=ha_swiss_electricity_price&category=integration)

The integration creates nothing from a built-in list: every product, municipality and levy comes from your operator's own file. Where no file can be read, the address of the file or the rates themselves can be entered by hand. Setup is guided, and names are in German, English, French and Italian.

## Background

Every Swiss electricity distribution grid operator (Verteilnetzbetreiber) is legally required (Art. 7b para. 1 StromVV) to publish a machine-readable JSON file listing all their current tariffs each year, and to report the download link to the Swiss Federal Electricity Commission (ElCom) annually. ElCom publishes this registry as open government data.

This integration queries ElCom's official registry directly to find each operator's reported tariff file link. In practice, not every one of the ~600 registered operators reports a link that resolves cleanly: some report a stable direct link to the JSON file, others only a general company web page (from which the actual file, if published there at all, has to be auto-discovered). This is a data-quality gap in ElCom's own registry, not a limitation of this integration — so during setup, every operator in the picker is labeled with a **direct link** or **auto-detect** hint, so you know what to expect before choosing.

## What it provides

All entities are created dynamically from the selected operator's own live JSON — no product, municipality, or operator names are hardcoded. Product names (e.g. "Basis Energie") and municipality names are the operator's own official names and are never translated.

| Entity | Description |
|---|---|
| `sensor.elcom_<operator>_<id>_energy_<product>` / `..._grid_<product>` | All energy and grid tariff products the operator publishes. State = the Rp/kWh rate active right now, with automatic high/low tariff switching by weekday + time where applicable — the state changes at the minute a tariff window starts or ends (e.g. 22:00 and 06:00). Attribute `schedule` lists all time windows. |
| `..._energy_<product>_high` / `_low` (likewise for `grid`) | High-tariff / low-tariff reference price for each product, independent of the time of day. Where a product has a high and a low tariff in one season and other rates in another, they are the highest and the lowest rate of the current month (the one rate of a season with a single rate stands in both). Only created for products with more than one price level. |
| `..._energy_<product>_base_fee` / `..._grid_<product>_base_fee` | Monthly base fee of the product (CHF/month, or the unit the operator's file names). Only created for products with a base price above 0. Only the energy and grid product chosen at setup are enabled; the others are created disabled and can be enabled in their entity settings. |
| `..._grid_<product>_power_price` | Power price of the product: what the operator charges per kW of the highest power drawn in the month (CHF/kW/month, or the unit the operator's file names). Only created for products with a power price above 0, and enabled like the base fee. Not part of the price per kWh. Where the operator has several rates, the state is the highest and the attribute `schedule` lists them. |
| `..._grid_<product>_storage_refund` | Storage refund of the product: what the operator pays back of the grid price for each kWh a storage (a battery) returns to the grid, in CHF/kWh as the operator's file gives it (attribute `rp_kwh` has it in Rp/kWh). Only created for products with a refund above 0, and enabled like the base fee. Not part of the price sensors. |
| `sensor.elcom_<operator>_<id>_metering_<type>` | Metering fees (CHF/month, flat rate), if published. |
| `sensor.elcom_<operator>_<id>_municipality_levy_<municipality>` | Municipal surcharge (Rp/kWh) for each municipality the operator serves. Only the municipality chosen at setup is enabled; the others are created disabled and can be enabled in their entity settings (all are enabled for an entry without a municipality). Attributes `tariff_record`, `customer_type` and `resolved_by` name the record of the file the figure comes from and how it was picked; where the file has several records for the municipality, `records` lists them all — see [Several municipal levies](https://github.com/prusuino/ha_swiss_electricity_price#several-municipal-levies-for-one-municipality). |
| `sensor.elcom_<operator>_<id>_cantonal_levy_<entry>` | Each entry of the file's cantonal-levies section (Rp/kWh in force; Geneva's has a high and a low rate), named by canton and the operator's own label — "VD – Taxe cantonale", for instance. Attributes tell whether this entry adds it to the combined price and with or without VAT. Only the entries chosen at setup are enabled, or all of them when the file has four or fewer — see [Cantonal levies](https://github.com/prusuino/ha_swiss_electricity_price#cantonal-levies-and-amounts-exempt-from-vat). |
| `sensor.elcom_<operator>_<id>_tariff_level` | Whether **your configured tariff** is currently on high or low tariff. It is the level of the energy product; where that has one rate (all year, or in the current season), the grid product sets it: its high or low rate, or "Dynamic tariff" for a dynamic one. "Dynamic tariff" as well when the energy price is dynamic, "Flat tariff" when neither has a second rate. Where a product has a high and a low tariff in one season and other rates in another, high and low are measured against the rates of the current month. Attributes `next_change` and `next_level` tell when the level changes next and to what. |
| `binary_sensor.elcom_<operator>_<id>_high_tariff` | On while your configured tariff is on its high rate, as the tariff-level sensor says it — the handier form for automation conditions and conditional cards. Only created for tariffs with more than one level; without a state in a season with one rate for energy and for the grid. Same `next_change` / `next_level` attributes. |
| `calendar.elcom_<operator>_<id>_tariff` | Every stretch of high or low tariff of your configured tariff (the level of the tariff-level sensor) as a calendar event (summary = level, description = combined price). Known for any date, since Swiss tariffs are time-of-use schedules; works with calendar triggers and the calendar card. Only created for tariffs with more than one level. |
| `sensor.elcom_<operator>_<id>_price_next_period` | Combined price under the operator's **next tariff period** (next year's tariffs, published months ahead), evaluated at this very moment so it compares directly with `price_current`. Attributes: `valid_from`, `price_high` / `price_low` of the next period, `current_price_high` / `current_price_low`, `change_high_percent` / `change_low_percent`. Without a value (`unknown`) while the operator has not published an upcoming set, which is the case for most of the year. A notification is sent once when an upcoming period first appears. |
| `sensor.elcom_<operator>_<id>_price_current` | Combined current price for your configured municipality + energy/grid tariff products, including the chosen cantonal levies, national levies and VAT, at the rates active right now. Attribute `calculation` spells out the full calculation in plain text. Attributes `raw_today` and `raw_tomorrow` hold the price for every hour of today and tomorrow (`start`, `end`, `value` in CHF/kWh), with `min_today`, `max_today`, `avg_today`, `price_next_hour`, and `next_change` / `next_price` / `next_level` for the next tariff switch — see [Dashboard examples](https://github.com/prusuino/ha_swiss_electricity_price#dashboard-examples). |
| `sensor.elcom_<operator>_<id>_price_lowest_start`, `..._price_highest_start` | Only for an entry on a [dynamic tariff](https://github.com/prusuino/ha_swiss_electricity_price#dynamic-tariffs): the moment today's combined price is lowest or highest, as a point in time (usable as the `at:` of a time trigger). Attributes `end` and `price`. |
| `sensor.elcom_<operator>_<id>_price_high` / `_low` | Fixed combined high-tariff / low-tariff price (same formula, at the fixed rate instead of the currently active one). Where only the energy or only the grid tariff has two rates, the one rate of the other counts at both levels; without a value when neither has two. |
| `sensor.elcom_<operator>_<id>_diagnostics_host` / `_path` / `_filename` | Where the operator's tariff file is currently being fetched from — split into host, directory, and file name so each fits the diagnostics card. The full URL and the ElCom-registered URL are available as attributes on the host sensor. `_path` and `_filename` are created disabled on a new installation and can be enabled in their entity settings; an installation that already has them keeps them enabled. |
| `sensor.elcom_<operator>_<id>_diagnostics_year` | The validity year of the tariffs currently in use, read from their `startDate`. Only if the data carries no `startDate` does it fall back to a year found in the file name — operators often publish next year's tariffs months in advance, so the two can disagree. |
| `sensor.elcom_<operator>_<id>_diagnostics_last_checked` | When the tariff file was last successfully fetched and parsed. |
| `number.elcom_<operator>_<id>_national_levies` | National electricity levies (Rp/kWh) added on top of the operator's prices, directly adjustable. Starts at 0 when setup was told the grid tariff already includes them (the default), otherwise at the official amount of the year (3.03 in 2026, 2.85 in 2027), which it then follows — see [National levies](https://github.com/prusuino/ha_swiss_electricity_price#national-levies-included-in-the-grid-tariff-or-not). |
| `number.elcom_<operator>_<id>_vat_percent` | VAT rate (%), directly adjustable. Default 8.1. |
| `number.elcom_<operator>_<id>_vat_exempt_levies` | Levies exempt from VAT (Rp/kWh), added to the combined price *after* VAT, directly adjustable. Default 0 — for a cantonal tax the operator's file does not carry; see [Cantonal levies](https://github.com/prusuino/ha_swiss_electricity_price#cantonal-levies-and-amounts-exempt-from-vat). |
| `number.elcom_<operator>_<id>_municipal_levy_vat_exempt` | The part of the municipal levy that is billed without VAT (Rp/kWh), directly adjustable. Default 0. It is taken out of the sum VAT is charged on and added back after it; the levy itself stays the operator's figure. Not for manually entered tariffs. |

A manual-rate entry (see [If no link works at all](https://github.com/prusuino/ha_swiss_electricity_price#if-no-link-works-at-all)) has no tariff file to break down and gets this smaller set instead:

| Entity | Description |
|---|---|
| `sensor.elcom_<operator>_<id>_price_current` | Combined current price from the entered rates, including national levies and VAT — the high or low rate depending on the entered time window and weekdays, switching at the minute. Same price-curve and next-change attributes as the automatic entry (`raw_today`, `raw_tomorrow`, `min_today`, `max_today`, `avg_today`, `price_next_hour`, `next_change`, `next_price`, `next_level`). |
| `sensor.elcom_<operator>_<id>_tariff_level` | Whether the entered tariff is currently on high or low tariff. Only created when a low-tariff rate was entered. Attributes `next_change` / `next_level`. |
| `binary_sensor.elcom_<operator>_<id>_high_tariff` | On while the entered tariff is on its high rate. Only created when a low-tariff rate was entered. |
| `sensor.elcom_<operator>_<id>_price_high` / `_low` | Fixed combined high-tariff / low-tariff price. Only created when a low-tariff rate was entered. |
| `sensor.elcom_<operator>_<id>_base_fee` | The entered monthly base/grid fee (CHF/month). Only created when a fee was entered. |
| `number.elcom_<operator>_<id>_national_levies` / `_vat_percent` | As above. |

`<operator>` is the operator's name as listed in ElCom's registry, slugified; `<id>` is a short per-entry code (the last four characters of the entry's internal id) that keeps several entries for the same operator — another municipality, another tariff product, or a manual entry next to an automatic one — apart; `<product>`, `<type>` and `<municipality>` are the operator's own product, metering-fee and municipality names from its tariff file, slugified the same way. These ids are set by the integration and do not depend on your Home Assistant language — only the displayed names are translated ("Current Electricity Price" on an English instance, "Strompreis aktuell" on a German one), the object id is `..._price_current` on both. They are the ids suggested when an entity is first created; any entity can be renamed in its settings at any time. Entities created by a version before 1.4.0 keep the ids they already have (`sensor.elcom_<operator>_price_current`, without the per-entry code and product category), so nothing changes for existing automations and dashboards.

Many operators keep more than one year's tariffs in one file — next year's set appended to this year's, under the same product names. Only the records valid today are used, both in the setup lists and for the sensors; when another set applies (at New Year, typically) the sensors switch to it at midnight, from the file as last read, and the file is read again later that day. The price curve and the actions look past that midnight with the tariffs that apply then. Should a file contain no prices valid today, the nearest upcoming set is used, or failing that the most recent one; a warning is logged and the file is looked at every six hours until it is replaced. A record that does not follow the format is left out and named in the log.

Other operators publish next year's tariffs in a file of its own and register its address for next year. From August on that file is read as well, as long as this year's holds nothing beyond the year. Where a page links one file per year, the one with tariffs for today is used. A product whose name differs from last year's only in the year ("Basis Netz" and "Basis Netz 2027") is the same product; one that is replaced by others has to be chosen anew, and a repair notice says so.

Data updates every 24 hours (tariffs only change once a year); should a read fail, the sensors stay on the file as last read and it is asked for again after 15 minutes, then at growing intervals up to four hours; the high/low switch itself does not wait for that — the active window is resolved against the clock whenever a sensor is read, and the sensors are refreshed at each window boundary. Products, metering fees and municipalities that appear in the operator's file later on are added automatically at the next update; an entity whose product has disappeared from the file reports `unavailable` while Home Assistant runs. At the next start the entities of energy and grid products that are gone are removed, provided the file has this year's tariffs and both products of your entry; metering-fee and levy entities are kept, so they come back on their own. Multiple instances are supported — add one per operator, municipality and tariff-product combination you want to track.

Operators re-report to ElCom annually, and some leave an old file in place rather than replacing it in place for the new year — so on every update, the operator's current ElCom registration is re-checked (and the stored link corrected automatically if it changed), and the actual tariff-file link is freshly re-discovered rather than reused from a cached value, so a changed filename behind an unchanged page is picked up too. Should the link registered for the current year be unusable, the one the operator registered for next year is tried before giving up — from autumn on it is often the newer of the two. A registered address that redirects straight to the tariff file (rather than to a web page linking it) is recognised as such. A user-supplied manual URL override is never touched by any of this, since it was chosen specifically to bypass a broken registration.

## Dynamic tariffs

Since 2026 operators may offer grid and energy tariffs whose price changes every quarter of an hour, published a day ahead. In the operator's tariff file such a product has no rates; the file names the address its prices are published at, and the integration reads them from there. Nothing about it is tied to particular operators: a dynamic product is offered at setup wherever the file of your operator lists one for the current year.

![The combined price of a dynamic tariff by the quarter of an hour for today and tomorrow, with the moments of the lowest and highest price](docs/dynamic-tariff.png)

- **Choose it like any other product.** Energy and grid are still picked separately. Often only the grid tariff is dynamic and comes with one of the operator's ordinary energy products; choose the energy product your contract names.
- **The price.** The product's rate of the quarter-hour takes the place of a high or low rate, and everything else is added as usual: the municipal levy, the cantonal levies you chose, the national levies (unless the grid price contains them) and VAT. The operator's own "integrated" price is not used — it is energy plus grid, without VAT and without the municipal and cantonal levies.
- **The curve.** `raw_today` and `raw_tomorrow` of the current-price sensor have one entry per quarter of an hour and reach as far as the operator has published. Tomorrow's prices appear some time in the afternoon or evening; until then `raw_tomorrow` is empty. `get_price_schedule` stays hourly: each hour is the mean of its four quarters, and an hour not published yet has no value.
- **What is missing.** A price by the quarter-hour has no high and no low rate, so the `price_high` / `price_low` sensors stay without a value, and an entry whose energy product is dynamic has no high-tariff binary sensor and no tariff calendar. The preview of next year's price is not available for a dynamic product.
- **When the operator does not answer.** The prices already read keep applying. Where the present quarter-hour has no price, the combined price shows no value rather than one that lacks a part, and the integration asks again after ten minutes.
- **Where the operator says what applies instead.** EKZ states in its tariff sheets that its standard tariff applies when the prices of a day are not available by 20:00 the day before. The integration follows that: a quarter-hour without a published price is then priced with EKZ's standard product of the same kind (*EKZ Netz 400ST*, *EKZ Energie Erneuerbar*), in the curve as well, and the attribute `standard_tariff_in_force` of the current-price sensor names the products used (an empty list while the published prices apply). The integration cannot tell whether the prices are missing at EKZ or only did not reach your Home Assistant; in the second case EKZ bills the dynamic price, so take a day with this attribute set as an estimate. For every other operator the price stays without a value, because I know of no such rule there.
- **When the price is lowest and highest.** An entry on a dynamic product has two more sensors, `price_lowest_start` and `price_highest_start`: the moment today's combined price is lowest or highest, with `end` and `price` as attributes. Their state is a point in time, so it can be the `at:` of a time trigger. Where the price is reached more than once, the first stretch counts.
- **Two products at one address.** Where a file gives two dynamic products of the same kind one and the same address, the prices read there cannot be told apart, and such a product is refused at setup with a message. CKW does this with its household and its business grid tariff (from 2027), but its address accepts the name of the tariff, so the integration adds the name and both can be chosen.
- **BKW "Sonne scheint" (from 2027).** The integration asks for the grid price of this tariff, but at the time of writing BKW's address does not hold any yet, and until it does the product is refused at setup. The discount differs between five regions; should the answer hold different prices for one quarter-hour, none is shown rather than another region's.
- **Compare with a bill.** Whether an operator's dynamic rates are published with or without VAT and the federal levies follows the same convention as the rest of its file, but check the result against one bill, as for every other product. Refunds for stored energy (`refundStorage`) and per-month prices in the answer are not part of the per-kWh price.

### Prices for customers only (AEW, EW Höfe, Energie Thun)

Some operators do not publish the prices of their dynamic tariff openly. AEW (*Classic Dynamic*, *Power Dynamic*), EW Höfe (*Stromnetz 400B Vario*) and Energie Thun (*Netznutzung Haushalt dynamisch*) have them, from 2027, on the platform portal.dynamische-stromtarife.ch, which answers only with a customer's own key.

- **What you need.** The key (API token) from your operator, and the number of your metering point: 33 characters starting with CH, printed on the bill. When you choose such a product, setup asks for both and tries them.
- **Where they go.** They are stored in your Home Assistant and sent to that platform only. The diagnostics download leaves them out.
- **When the key is refused.** Home Assistant asks for a new one. The prices already read stay in use.
- **When prices appear.** Those of the next day from 17:00.
- **Not yet tried by a customer.** This part follows the platform's public description and has not been checked with a real key. Compare the price with a bill. The grid price is read with the levies on it; should your municipal levy turn out to be among them, choose *My municipality is not listed* so that it does not count twice. If you use one of these tariffs, please [tell me how it went](https://github.com/prusuino/ha_swiss_electricity_price/issues), good or bad.

## Levies and VAT

The combined price is only as good as the levies in it, and the tariff files leave a few things open that only a bill can answer. This chapter covers these cases: the federal levies, a municipal levy published as a product, several municipal levies for one municipality, a municipality that is not in the file or whose levy is a percentage, and cantonal levies with the amounts billed without VAT. The `calculation` attribute of the combined price sensor always spells out what was added.

### National levies: included in the grid tariff or not?

The federal levies — grid surcharge (Art. 35 EnG, 2.30 Rp/kWh), Swissgrid system services (0.27 in 2026, 0.19 in 2027), electricity reserve (0.41, 0.17) and the solidarity surcharge (0.05, 0.19), together 3.03 Rp/kWh in 2026 and 2.85 in 2027 — are not an operator's own tariff, but they do end up on every bill. The official machine-readable tariff format (VSE) defines the `grid` price as *including* them, and operators such as BKW publish it that way: a grid price of 11.42 Rp/kWh that already contains the 3.03. Other operators publish the grid price net of the levies and list them as separate lines on the bill — for them, the levies have to be added to reach the billed price. The two kinds of file look identical. Setup therefore compares the file with the grid prices the operator reported to ElCom, which never contain the levies, and ticks the option or leaves it empty accordingly, saying so in the form. Where that comparison tells nothing (ElCom has the product under another name, or its rates are further apart than the levies), the option is ticked and it is up to you. For an entry that already exists, the same comparison is made once after each start: where it contradicts the entry's amount (no levies in the file and none added, or levies in the file and added once more), a notice under Settings → Repairs says so and names the amount to set. Nothing is changed by itself, and the notice can be ignored if your price matches the bill.

A rate above 60 Rp/kWh in the energy or grid product of an entry is most likely a slipped decimal point in the operator's file. The integration shows the figure as the file has it and raises a notice under Settings → Repairs that names the product and the rate; it goes away once the operator has corrected the file.

How to tell: take one bill and look at the energy-dependent grid line. If the bill lists the grid surcharge, system services and electricity reserve as separate lines next to it, the grid price in the file is most likely net of them — untick the option (or set the national-levies number to the official amount). An amount that is exactly the official one of the year changes to the new official one at New Year; any other amount stays as you set it. If no such lines exist and the grid price on the bill matches the file, keep the option ticked (levies 0). Either way, the `calculation` attribute of the combined price sensor spells out every component, and the amount can be changed at any time in the Configure dialog. Entries created before 1.5.0 have the levies added; set the number to 0 if your bill says the price is too high by that amount.

### A municipal levy published as a product

A few operators have no municipality section at all and list the levy as a product of its own ("Abgabe an die Gemeinde", one rate around the clock, for every customer). Where the file has no municipality section and a record's name says so outright, the integration adds its rate to every combined price as the municipal levy and does not offer it as an energy or grid product; the `calculation` attribute names the record.

### A municipality that is not listed, and levies in percent

An operator's file names the municipalities that have an entry under municipal levies, and that is often not every municipality it supplies: WWZ, for instance, lists the four municipalities that charge a concession fee and mentions the seven without one only in a comment. The list of municipalities therefore ends with **My municipality is not listed (no municipal levy)**. Choose it when yours is missing; the entry is then set up like one of an operator without a municipality section, and no municipal levy is added.

Some municipalities charge their levy as a **percentage of the grid charges** ("Konzessionsgebühren auf Netznutzung: 8,5%"). The file then carries a price of zero and the percentage only as text. A percentage cannot be turned into a fixed price per kWh from the file, so the integration does not guess: the municipal levy sensor reads 0, its `comment` attribute shows the operator's wording, and a notice under **Settings → System → Repairs** says that the combined price is lower than the bill by this levy. The notice can be ignored.

### Several municipal levies for one municipality

Most operators publish one municipal levy per municipality. Some publish several (25 of the 203 machine-readable files checked in 11/2026), and they do not all mean the same by it:

- **One levy per grid product** — for example 1.75 Rp/kWh for low-voltage customers up to 100 000 kWh a year, 1.25 above that and 0.8 at medium voltage. Where the levy record carries the same customer type as a grid tariff product, the integration picks the record of your grid product by itself.
- **One levy per network level** — for example 1.4 Rp/kWh on network level 7 (low voltage, where households are) and 0.5 on level 5 (medium voltage). The file states the level for every levy record and for every grid tariff product, so only the records of your grid product's level count. Where that leaves one rate, it is the levy.
- **One levy per consumption band, named only in the record's title** ("< 50 MWh"). Nothing in the file links such a record to a grid product.
- **Several levies charged side by side** — a concession fee, a levy for public lighting, one for energy efficiency. They add up.

In the last two cases only your bill tells, so the setup asks: the records of your network level are listed with their rates, and you tick the one on your bill — several if the bill shows them side by side; they are added up. The same list is in the **Configure** dialog, where the choice can be changed at any time and also overrides the automatic pick. With nothing ticked, the integration decides by itself as described above.

The municipal levy sensor says where its figure comes from: `tariff_record` and `customer_type` name the applied record, `resolved_by` is `single_record` (the file has one, or all of them have the same rate), `customer_type` (the record of your grid product), `voltage_level` (the one rate on your grid product's network level), `selection` (your choice) or `unresolved`, and `records` lists everything the file has for the municipality with its rate and network level.

Entries created before 1.12.0: until then the integration used whichever record came last in the file — for a household often the medium-voltage one, which is the lowest. Where the grid product names the record — by its customer type or, from 1.12.1, its network level — the levy is corrected by itself after the update, so the municipal levy and the combined price may **change, typically upwards**, to what the bill shows. Where nothing tells the records apart, the value stays as it was and a **repair issue** (Settings → System → Repairs) lists the records and asks you to choose in the Configure dialog. The same issue appears when a record you chose is later dropped from the file or renamed by the operator.

### Cantonal levies and amounts exempt from VAT

Some cantons levy their own charge per kWh, and a few operators publish it in the `cantonalTaxes` section of their file (19 of the 183 machine-readable files in the 11/2026 survey). Vaud is the clearest case: a cantonal tax for renewable energy and energy efficiency of 0.6 Rp/kWh, which is a tax and therefore billed **without VAT**, next to a cantonal fee for the supervision of the sector of 0.024 Rp/kWh, billed **with VAT**. Neuchâtel (0.3 Rp/kWh low voltage, 0.15 medium voltage), Jura (0.2) and Geneva (the "PCP" per grid profile, with a high and a low rate) publish theirs as well; Zurich's EKZ lists a cantonal charge of 0.16 Rp/kWh up to 500 MWh a year.

The section is not used consistently, though. The survey also found the **federal levies** under this heading (one operator in Bern lists grid surcharge, system services, reserve and solidarity surcharge there, 3.03 Rp/kWh together), **municipal concession fees** filed as cantonal (Zug, St. Gallen, Aargau), a monthly lump sum without any per-kWh rate, and an entry of 0. Adding whatever the section contains would therefore be wrong for a good share of users — the federal levies most of all, which the previous setup step already covers. So nothing is added unasked: at setup (and in the Configure dialog) the file's entries are listed with their rates, and you tick the ones your bill shows and, among those, the ones billed without VAT. Every entry also gets its own sensor, enabled by default when it is chosen or when the file has no more than four, so the figures can be compared with a bill.

The price is then

    (energy + grid + municipal levy with VAT + national levies + cantonal levies with VAT) × (1 + VAT) + municipal levy without VAT + cantonal levies without VAT + amount exempt from VAT

A municipality can put a tax and a fee into the one municipal levy the operator publishes — Val-de-Ruz, for instance, has 1.30 Rp/kWh of which 0.50 are billed without VAT. The tariff files do not tell the two apart, so the part without VAT is yours to enter, from your bill: the `municipal_levy_vat_exempt` number, or the Configure dialog. It is 0 by default and never counts for more than the levy itself.

The last term is the `vat_exempt_levies` number: an amount in Rp/kWh added after VAT, for a cantonal tax your operator's file does not carry (Vaud customers of an operator without the section enter 0.6 there). It is 0 by default. The `calculation` attribute shows the cantonal and the VAT-exempt parts only when they are not 0, so the text of an entry without them reads as before.

Entries created before 1.9.0 are unchanged: no cantonal levy is added until you choose one in the Configure dialog, and the new number starts at 0. If you had been adding a cantonal tax through the national-levies number, move it to the new fields so that VAT is applied correctly.

## Actions (for scripts, automations and Assist)

Three actions put the tariff schedule at the disposal of scripts, automations and Assist LLMs. All take the tariff entry as a field and return response data; use `response_variable` to read it.

| Action | Fields | Returns |
|---|---|---|
| `elcom_tariffs.get_price` | `config_entry` (the tariff entry), `datetime` (optional, default now) | `price_chf_kwh`, `tariff_level` / `tariff_level_key`, `at`, `valid_until` (the next price change), `next_price_chf_kwh`, `next_tariff_level` |
| `elcom_tariffs.get_price_schedule` | `config_entry`, `start` and `end` (optional, default from the current hour to the end of tomorrow, at most 14 days), `cheapest_hours` (optional) | `slots` (one per clock hour: `start`, `end`, `value`, `tariff_level_key`), `min_chf_kwh`, `max_chf_kwh`, `avg_chf_kwh`, and `cheapest` (the N cheapest hours, cheapest first) when asked for |
| `elcom_tariffs.get_cheapest_window` | `config_entry`, `duration` (one minute to two days), `start` (optional, earliest start, default now) and `end` (optional, finished by then, default the end of tomorrow) | `start` and `end` of the unbroken stretch with the lowest average price, `avg_chf_kwh`, and `avg_at_once_chf_kwh` (the average if the load started right away) |

Swiss tariffs are time-of-use schedules, so the price at any future moment is known from the tariff file — the actions evaluate the same arithmetic as the combined-price sensors (energy and grid rate in force, municipal levy, national levies, VAT) at the moment you ask for. The shifted load example:

```yaml
script:
  start_dishwasher_in_cheapest_hour:
    sequence:
      - action: elcom_tariffs.get_price_schedule
        data:
          config_entry: 01JXXXXXXXXXXXXXXXXXXXXXXX   # pick the entry in the UI editor
          start: "{{ now().isoformat() }}"
          end: "{{ (now() + timedelta(hours=12)).isoformat() }}"
          cheapest_hours: 1
        response_variable: schedule
      - delay: "{{ (schedule.cheapest[0].start | as_datetime - now()).total_seconds() | int }}"
      - action: switch.turn_on
        target:
          entity_id: switch.dishwasher
```

**A load that runs without a break** – a dishwasher, a washing machine, a car on the charger – needs the cheapest stretch in one piece, not the cheapest single hours. `get_cheapest_window` finds it, by the quarter of an hour on a dynamic tariff:

```yaml
script:
  start_dishwasher_in_cheapest_window:
    sequence:
      - action: elcom_tariffs.get_cheapest_window
        data:
          config_entry: 01JXXXXXXXXXXXXXXXXXXXXXXX   # pick the entry in the UI editor
          duration: "01:30:00"
          end: "{{ (now() + timedelta(hours=12)).isoformat() }}"
        response_variable: plan
      - condition: template
        value_template: "{{ plan.start is not none }}"
      - delay: "{{ [(plan.start | as_datetime - now()).total_seconds() | int, 0] | max }}"
      - action: switch.turn_on
        target:
          entity_id: switch.dishwasher
```

`start`, `end` and `avg_chf_kwh` are empty (`null`) when there is no such stretch: the run is longer than the period, or the dynamic prices reach less far. Of several equally cheap stretches the earliest is returned. The action only calculates; it does not switch anything.

The `config_entry` field is picked from a list in the UI editor; in YAML it is the entry id shown in the entry's URL under **Settings → Devices & services**.

## Automations

The entities are made to be used without templates: a binary sensor for the tariff level, a calendar for every stretch of high and low tariff, and, on a dynamic tariff, two sensors whose state is a point in time. Replace `<operator>_<id>` with your entry's prefix (see [What it provides](https://github.com/prusuino/ha_swiss_electricity_price#what-it-provides)).

**Run something only on low tariff** (automation condition):

```yaml
condition:
  - condition: state
    entity_id: binary_sensor.elcom_<operator>_<id>_high_tariff
    state: "off"
```

**Start the dishwasher 30 minutes before the low tariff begins** (calendar trigger):

```yaml
trigger:
  - trigger: calendar
    entity_id: calendar.elcom_<operator>_<id>_tariff
    event: start
    offset: "-00:30:00"
condition:
  - condition: template
    value_template: "{{ trigger.calendar_event.summary == 'Low tariff' }}"
```

The event summary is the tariff level in your Home Assistant language ("Niedertarif" on a German instance).

**Start at the lowest price of the day** (dynamic tariff, time trigger):

```yaml
trigger:
  - trigger: time
    at: sensor.elcom_<operator>_<id>_price_lowest_start
```

The sensor holds the moment today's combined price is lowest, so the trigger fires once a day at that moment. `price_highest_start` works the same way, for example to switch a load off. For a run that takes longer, ask the action `elcom_tariffs.get_cheapest_window` for the best start instead (see [Actions](https://github.com/prusuino/ha_swiss_electricity_price#actions-for-scripts-automations-and-assist)).

**Only below a price you set** (numeric state condition):

```yaml
condition:
  - condition: numeric_state
    entity_id: sensor.elcom_<operator>_<id>_price_current
    below: 0.20
```

## Using the price curve in other tools

Energy optimisers and charts read the price ahead of time. The combined price sensor (`sensor.elcom_<operator>_<id>_price_current`) carries it in two attributes:

| Attribute | Content |
|---|---|
| `raw_today` | One entry per step for today: `start`, `end` (ISO 8601 with the time zone) and `value` in CHF/kWh |
| `raw_tomorrow` | The same for tomorrow |

- **Step.** One hour for a tariff with high and low rates, a quarter of an hour for a [dynamic tariff](https://github.com/prusuino/ha_swiss_electricity_price#dynamic-tariffs).
- **How far it reaches.** A tariff with high and low rates is known for any date, so both lists are always complete. A dynamic tariff reaches as far as the operator has published: `raw_tomorrow` is empty until tomorrow's prices appear in the afternoon or evening.
- **What the value is.** The combined price as on the sensor itself: energy, grid, the levies you chose and VAT.
- **Not recorded.** The two attributes are kept out of the recorder, so the database does not grow with them; read them from the current state.
- **Stable.** I treat the two attribute names and the three fields as an interface for other tools and keep them as they are.

The list has the shape many tools expect for a price forecast, so it can usually be passed on with a short template:

```yaml
{{ (state_attr('sensor.elcom_<operator>_<id>_price_current', 'raw_today')
    + state_attr('sensor.elcom_<operator>_<id>_price_current', 'raw_tomorrow'))
   | map(attribute='value') | list }}
```

Where a tool wants hours on a dynamic tariff, the action `elcom_tariffs.get_price_schedule` returns one slot per clock hour, each the mean of its four quarters.

## The price card

The integration brings its own card. It shows the price of the moment and the next change, the price curve of today and tomorrow, the lowest, average and highest price of today, and the **cheapest stretch in one piece** for a dishwasher, a washing machine or a car: set how long the run takes with − and +, and the card names the best start and what the run would cost if it started right away. It works for tariffs with high and low rates and for dynamic ones, on a phone as well as on a desktop, in light and dark design.

![The price card for two dynamic tariffs and one with high and low rates: price of the moment, price curve, lowest, average and highest price of today, and the cheapest stretch in green](docs/price-card.png)

- Hover or tap the curve to read a single price; with the keyboard, use the arrow keys.
- The button at the top right shows the prices as a table.
- The card only shows. It switches nothing; for that, use the [action](https://github.com/prusuino/ha_swiss_electricity_price#actions-for-scripts-automations-and-assist) `elcom_tariffs.get_cheapest_window`.

![The price card in light design, with a single price read from the curve, the prices as a table, and a run of six hours](docs/price-card-details.png)

**Add the card once as a resource** under **Settings → Dashboards → ⋮ (top right) → Resources → + Add resource** (the menu entry appears when *Advanced mode* is on in your user profile):

| Field | Value |
|---|---|
| URL | `/elcom_tariffs_files/swiss-electricity-price-card.js` |
| Resource type | JavaScript module |

Reload the page, then pick **Swiss Electricity Price Card** in the card picker, or enter it in YAML:

```yaml
type: custom:swiss-electricity-price-card
entity: sensor.elcom_<operator>_<id>_price_current
```

| Option | Default | Meaning |
|---|---|---|
| `entity` | required | The sensor for the current electricity price |
| `name` | name of the entry | Title of the card |
| `show_price` | `true` | `false` hides the price of the moment and the next change |
| `show_tomorrow` | `true` | `false` shows today only; the cheapest stretch is then looked for in today's prices only |
| `show_stats` | `true` | `false` hides the lowest, average and highest price |
| `show_window` | `true` | `false` hides the cheapest stretch |
| `run_hours` | `2` | Length of the run to start with, from 0.25 to 24 hours |
| `height` | `170` | Height of the curve in pixels, from 100 to 600 |
| `curve_color` | blue | Color of the curve: a color name of Home Assistant such as `teal`, or a CSS color such as `"#8a4fff"` |
| `window_color` | green | Color of the cheapest stretch, given the same way |

All of them can be set in the visual editor.

Updates of the integration bring the new card along; the resource stays as it is. On a tariff with high and low rates the curve is by the hour: where a rate changes in the middle of an hour, the card shows the mean of that hour, while the action counts to the minute.

## Dashboard examples

Swiss tariffs are time-of-use schedules, so the price for every hour of today and tomorrow is known in advance and published by the combined price sensor as `raw_today` / `raw_tomorrow`. Replace `<operator>_<id>` with your entry's prefix (see above).

The screenshot at the top of this page is built from built-in cards only (tile, markdown, history graph); the examples below add the curve and a countdown. For the curve there is also [the price card](https://github.com/prusuino/ha_swiss_electricity_price#the-price-card) of this integration.

**Price curve, today and tomorrow** ([ApexCharts card](https://github.com/RomRider/apexcharts-card) from the Marketplace):

```yaml
type: custom:apexcharts-card
header:
  show: true
  title: Electricity price
  show_states: true
  colorize_states: true
graph_span: 48h
span:
  start: day
now:
  show: true
  label: Now
yaxis:
  - min: 0
    decimals: 2
series:
  - entity: sensor.elcom_<operator>_<id>_price_current
    name: CHF/kWh
    type: column
    float_precision: 4
    data_generator: |
      return [...entity.attributes.raw_today, ...entity.attributes.raw_tomorrow]
        .map(s => [new Date(s.start).getTime(), s.value]);
```

**Countdown to the next tariff switch** (built-in Markdown card):

```yaml
type: markdown
content: >-
  {% set s = 'sensor.elcom_<operator>_<id>_price_current' %}
  **{{ states(s) }} CHF/kWh** ({{ state_attr(s, 'tariff_level') }})
  {% if state_attr(s, 'next_change') %}
  — {{ state_attr(s, 'next_level') }} in {{ time_until(as_datetime(state_attr(s, 'next_change'))) }}
  (from {{ as_datetime(state_attr(s, 'next_change')).strftime('%H:%M') }}): {{ state_attr(s, 'next_price') }} CHF/kWh
  {% endif %}
```

## Language

Entity names, device info, tariff-level labels, and the calculation text adapt automatically to your Home Assistant language setting — German, English, French, and Italian are supported, with English as the fallback for any other language.

## Installation

Requires Home Assistant **2024.12.0** or newer.

### Home Assistant Marketplace (recommended)

1. Open **Settings → Marketplace** (Home Assistant 2026.11 or newer; on older versions open **HACS**), search for **"Swiss Electricity Price"** and download it — or use the button, which opens the integration directly in your Marketplace:

   [![Open in Marketplace](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=prusuino&repository=ha_swiss_electricity_price&category=integration)

2. Restart Home Assistant.

The integration is listed in the Marketplace default catalog (formerly the HACS default store), so no custom repository is needed.

### Manual

1. Copy the `custom_components/elcom_tariffs` folder into your Home Assistant `config/custom_components/` directory.
2. Restart Home Assistant.

## Setup

1. Go to **Settings → Devices & Services → Add Integration**.
2. Search for **"Swiss Electricity Price (ElCom)"**.
3. Search for and choose your **grid operator**. Operators marked "direct link" are far more likely to work; operators marked "auto-detect" may fail. To refine the search, just change the search text and submit again.
4. If your operator's link still doesn't work, select it anyway and paste the actual tariff file URL into **Manual tariff file URL** — find it on the operator's own website (it's a JSON file, usually linked from a "tariffs" or "Strompreise" page). This is the recommended fix when ElCom's own registry entry for your operator is stale or broken, which happens for a meaningful share of Swiss operators.
5. Choose your **municipality**, then your **energy tariff product** and **grid tariff product**, populated live from the selected operator's own tariff file — picked separately since operators don't always name or categorize their energy and grid products the same way, so pairing them automatically isn't reliable. If your municipality is not in the list, choose the last entry, **My municipality is not listed** (see [A municipality that is not listed](https://github.com/prusuino/ha_swiss_electricity_price#a-municipality-that-is-not-listed-and-levies-in-percent)). If the operator's file has no municipality section, the municipality step is skipped and no municipal levy is added.
6. Say whether the operator's **grid tariff already includes the federal levies** (ticked by default) — see the next section for how to tell.
7. If the operator's file lists **several municipal levies** for your municipality and your grid tariff product does not tell which one applies, tick the one(s) on your bill — see [Several municipal levies](https://github.com/prusuino/ha_swiss_electricity_price#several-municipal-levies-for-one-municipality). This step is skipped for nearly every operator.
8. If the operator's file lists **cantonal levies**, tick the ones that appear on your bill and, among those, the ones billed without VAT — see [Cantonal levies](https://github.com/prusuino/ha_swiss_electricity_price#cantonal-levies-and-amounts-exempt-from-vat). This step is skipped for a file without them.
9. Done — all tariff, base-fee, municipality, cantonal-levy, diagnostic, and metering-fee sensors appear immediately. National levies, VAT, the choice of municipal and cantonal levies and the amount exempt from VAT can be adjusted afterwards via the integration's **Configure** dialog.

### Operator renamed its products? Re-select them in Configure

Operators rename their tariff products or restructure their file from one year to the next (one prefixed every product name with its own abbreviation and dropped the municipality section in November 2026). The sensors of the renamed products appear automatically under their new names, but the combined price sensors, the tariff level and the high-tariff binary sensor are tied to the names chosen at setup and report `unavailable` until the current names are chosen. Open the entry's **Configure** dialog: the municipality and the energy and grid tariff product are listed from the operator's file as it is today. Changing them reloads the entry; entity ids, renames and history are kept. The base fee sensor of a newly chosen product may have been created disabled earlier — enable it in its entity settings if you need it. You do not have to notice this yourself: when a chosen product or municipality is no longer in the file, a **repair issue** (Settings → System → Repairs) names what is missing and points to the Configure dialog.

### If no link works at all

If neither the registered link nor a manual URL can be resolved, you're automatically offered a fallback screen instead of a dead end: enter your high-tariff and (optional) low-tariff rate by hand, the daily time window the high tariff applies in, which weekdays it applies on, and an optional monthly base/grid fee — found on your electricity bill or the operator's rate sheet. You still get a current-price sensor, a tariff-level sensor, high/low reference sensors, an optional base-fee sensor and adjustable national levies/VAT, just without the municipality- and product-level breakdown that only the operator's own file provides.

A manual entry is also re-checked once a day in the background: if the operator's own tariff file starts working, a repair notification (Settings → System → Repairs) tells you so, and it is withdrawn again should the link stop working or the entry be removed. Municipality and tariff products still need to be picked by hand, so switching over means removing and re-adding the integration entry rather than an automatic in-place upgrade — but the operator's link should then resolve on the first try.

**Changing an entry later.** Open the entry's menu (⋮) under **Settings → Devices & Services** and choose **Reconfigure**: it runs the operator search, municipality and tariff selection again, for example after a move or a change of tariff product. The entry keeps its id and your levy and VAT options and is reloaded at the end; the price entities are recreated for the new selection.

## Removal

1. **Settings → Devices & services → Swiss Electricity Price (ElCom)**, open the entry's menu (⋮) and choose **Delete**; repeat for every operator or tariff you added. The entities, their history and the device go with the entry, as do the national-levy and VAT numbers stored in its options and any repair notice it raised.
2. If you added the price card, delete its resource under **Settings → Dashboards → ⋮ → Resources** and its cards on your dashboards.
3. Remove the integration itself in the **Marketplace** (or HACS), then restart Home Assistant. With a manual installation, delete `custom_components/elcom_tariffs` instead.

## Troubleshooting

- **The combined price is "unavailable", the single product sensors are not.** The operator has renamed its products or municipality, usually with the new year's file. A repair notice names what is missing; choose the current names in the entry's **Configure** dialog (see [Operator renamed its products?](https://github.com/prusuino/ha_swiss_electricity_price#operator-renamed-its-products-re-select-them-in-configure)).
- **The price is about 3 Rp/kWh off my bill.** The federal levies are counted twice or not at all. See [National levies](https://github.com/prusuino/ha_swiss_electricity_price#national-levies-included-in-the-grid-tariff-or-not) and set the national-levies number to 0 or to the official amount (3.03 in 2026, 2.85 in 2027).
- **The municipal levy is not the one on my bill.** The file has several records for your municipality; tick the right one in the Configure dialog (see [Several municipal levies](https://github.com/prusuino/ha_swiss_electricity_price#several-municipal-levies-for-one-municipality)).
- **The price is a little off and my bill shows a levy without VAT.** See [Cantonal levies and amounts exempt from VAT](https://github.com/prusuino/ha_swiss_electricity_price#cantonal-levies-and-amounts-exempt-from-vat).
- **The setup cannot read my operator's file.** The link the operator registered with ElCom is missing or broken. Paste the address of the JSON file from the operator's website into **Manual tariff file URL**, or enter the rates by hand (see [If no link works at all](https://github.com/prusuino/ha_swiss_electricity_price#if-no-link-works-at-all)).
- **No high or low price, no calendar, no high-tariff sensor.** Your energy product and your grid product both have one rate around the clock, or the energy product is a dynamic one; these have no high and low tariff.
- **The price card is "not found".** The resource is missing, see [The price card](https://github.com/prusuino/ha_swiss_electricity_price#the-price-card). Reload the page after adding it.
- **`raw_tomorrow` is empty.** On a dynamic tariff tomorrow's prices are published in the afternoon or evening; until then there is nothing to show.
- **The price of the next tariff period is "unavailable".** The operator's file holds no tariffs for the coming period yet (they have to be published by 31 August), or the product is a dynamic one.
- **A sensor I expect is missing.** The sensors of the products, municipalities and levies you did not choose are created disabled. Open the device under **Settings → Devices & services** and enable them in their entity settings.
- **Everything is "unavailable".** The tariff file could not be read, or no longer has the expected format, since Home Assistant was started. `sensor.elcom_<operator>_<id>_diagnostics_last_checked` shows the last successful read, and the host sensor shows where the file is fetched from.
- **Something else.** Switch on debug logging on the integration's page (**Enable debug logging**), reproduce the problem, switch it off again and attach the log and the entry's **Download diagnostics** file to an [issue](https://github.com/prusuino/ha_swiss_electricity_price/issues). The diagnostics name your operator and municipality.

## Quality scale

The integration declares **Platinum** on the [Home Assistant integration quality scale](https://developers.home-assistant.io/docs/core/integration-quality-scale/). Bronze: a config flow with tests, unique ids for every entity, brand images, installation and removal instructions, a connection check before an entry is created, no duplicate entries, runtime data on the config entry. Silver on top of it: the entities are unavailable while there is no tariff file to go by, and a read that fails is logged once, entries unload cleanly, the actions raise an error when they cannot do what was asked, every setup and Configure parameter is documented, parallel updates are declared, and the tests cover more than 95 % of the code (the test workflow fails below that). Gold on top of that: a device per entry, a diagnostics download, repair notices, a Reconfigure flow, entity names, icons and the actions' error messages from the translation files in German, English, French and Italian, rarely needed entities disabled by default, and documentation of the data updates, use cases, examples, known limitations and troubleshooting. Platinum on top of that: no Python dependencies and Home Assistant's own web session for every request, and the whole code is typed and checked by mypy in strict mode on every push. The tier is self-assessed, as it is for every custom integration; the per-rule status is in `custom_components/elcom_tariffs/quality_scale.yaml`.

## Notes

- Can be added multiple times, once per operator/municipality/energy-product/grid-product combination; setting one up a second time is rejected instead of silently creating a duplicate. Every entry's entity ids carry their own per-entry code (see [What it provides](https://github.com/prusuino/ha_swiss_electricity_price#what-it-provides)), so several entries for the same operator do not collide.
- If an operator's tariff file is unreachable, or can no longer be read, the prices stay as last read: they are published for a whole period, a year as a rule. After a restart of Home Assistant there is nothing to go on with, and the entities are `unavailable` until the file can be read. A single product's sensor becomes `unavailable` once that product is no longer in the file.
- When next year's tariffs first appear (operators have to publish them by 31 August), a **notification** lists the energy and grid rates, high and low, old → new with the change in percent — once per period. The `price_next_period` sensor carries the figures from then on.
- **Download diagnostics** (entry menu) gives the entry's configuration and everything parsed from the operator's file, with the entry's title and unique id redacted, and a key and metering point number as well. It still names your municipality and operator, which a tariff problem cannot be checked without, so keep that in mind before attaching it to a public issue.
- The parser tolerates what a survey of the files of all operators in ElCom's directory turned up: German, French and Italian weekday and month abbreviations (`So` instead of `Su`), prices and municipal levies entered in Rp instead of CHF, a last window closing at `23:59`, moments no window covers (the product's lowest rate applies), files not encoded in UTF-8, and operator pages whose first `.json` link is the web-app manifest rather than the tariff file. Products without usable prices (rates left out of the file, and no address of dynamic prices either) are not offered.
- This integration is unofficial and not affiliated with ElCom or any Swiss grid operator. It reads what the operators publish, and for a [tariff with prices for customers only](https://github.com/prusuino/ha_swiss_electricity_price#prices-for-customers-only-aew-ew-höfe-energie-thun) those of your own metering point.
- Coverage depends entirely on the quality of each operator's own registration with ElCom — this integration cannot fix a broken or missing link reported by the operator itself. Of the 553 operators in the directory, roughly 200 publish a usable machine-readable file (11/2026); about a third registered only their home page, a fifth no link at all, and the rest a dead link or an invalid file. For those, the manual-rates fallback remains.

## Disclaimer

This integration is provided **as-is, without any warranty**. Prices are computed from third-party published data and may be inaccurate, delayed, or unavailable. Do not rely on it as your sole source for financial or contractual decisions — always verify against your actual electricity bill. The author(s) accept **no responsibility or liability** for any damage, financial loss, incorrect readings, or other issues arising from using this integration, whether it stops working, behaves unexpectedly, or never worked correctly for your setup in the first place.

## License

Copyright (C) 2026 prusuino

Source code: GNU General Public License v3.0 (GPL-3.0) — see [LICENSE](https://github.com/prusuino/ha_swiss_electricity_price/blob/main/LICENSE). You may use, change and share it; if you pass it on, changed or built into something else, that has to be under the same licence and with its source code. It comes without any warranty.

## Related integrations

More Home Assistant integrations from the same author:

- [Swiss Waters](https://github.com/prusuino/ha_swiss_waters) — live water temperature, water level, discharge and flood danger levels of Swiss rivers and lakes
- [Swiss Charging Stations](https://github.com/prusuino/ha_swiss_charging_stations) — real-time availability and prices of public EV charging stations in Switzerland
- [Austrian Charging Stations](https://github.com/prusuino/ha_austrian_charging_stations) — real-time availability of public EV charging stations in Austria
- [Swiss Transport](https://github.com/prusuino/ha_swiss_transport) — live public-transport departure boards and saved connections
- [Swiss Parking](https://github.com/prusuino/ha_swiss_parking) — live free parking spaces in Swiss cities
- [Swiss Solar Reference Price](https://github.com/prusuino/ha_swiss_solar_reference_price) — the Swiss solar reference market price (SFOE)
- [Swiss Earthquakes](https://github.com/prusuino/ha_swiss_earthquakes) — recent Swiss earthquakes on the built-in map
- [Swiss Public Alerts](https://github.com/prusuino/ha_swiss_public_alerts) — official Swiss public alerts (Alertswiss) with home-location matching
- [Swiss Avalanche Bulletin](https://github.com/prusuino/ha_swiss_avalanche_bulletin) — the official SLF avalanche bulletin for your location
- [Innoxel Master 3](https://github.com/prusuino/ha_innoxel_master3) — local control of the Innoxel Master 3 home-automation system
- [Swiss Hail Protection](https://github.com/prusuino/ha_swiss_hail_protection) — Swiss hail warnings for your blinds: the official VKF hail-protection signal or the MeteoSwiss hail radar around your location
- [Swiss Lottery](https://github.com/prusuino/ha_swiss_lottery) — the latest Swiss Lotto, EuroMillions and EuroDreams draws from Swisslos, your tickets checked against every draw, with a dashboard card
- [Swiss Meteo](https://github.com/prusuino/ha_swiss_meteo) — MeteoSwiss open data: local forecast, live station values, official warnings, pollen, station history and dashboard cards
- [Swiss Solar Forecast](https://github.com/prusuino/ha_swiss_solar_forecast) — PV production forecast from the MeteoSwiss local forecast and the Sonnendach solar cadastre
- [Marstek Venus Surplus Control](https://github.com/prusuino/ha_venus_surplus_control) — runs a Marstek Venus battery from PV surplus, also next to an inverter battery
- [Swiss Shared Mobility](https://github.com/prusuino/ha_swiss_shared_mobility) — shared bikes, e-scooters and cars available near you in Switzerland
- [RD30 Digital Interface](https://github.com/prusuino/ha_rd30) — 30 contact inputs of an AK MODUL-BUS RD30 over a serial device server
- [Swiss Webcams](https://github.com/prusuino/ha_swiss_webcams) — the weather cameras of MeteoSwiss and any webcam of your own, with a card for panoramas

## Support

If this integration is useful to you, you can support its development:

<a href="https://www.buymeacoffee.com/prusuino"><img src="https://cdn.buymeacoffee.com/buttons/v2/default-yellow.png" alt="Buy Me A Coffee" height="41"></a>
