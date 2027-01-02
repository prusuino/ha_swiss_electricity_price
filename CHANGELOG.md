# Changelog

## 1.25.0 — 2027-01-02

- **New: a notice where the national levies of an existing entry contradict what the operator reported to ElCom.** 1.24.0 proposes at setup whether the grid price contains the national levies; entries made before that had the box ticked whatever the operator's file contained. Once after each start the integration now makes the same comparison for existing entries and raises a notice under Settings → Repairs in two cases: the file's grid prices are the ones reported to ElCom (no levies in them) and the entry adds none, so the price is probably about 3 Rp/kWh too low; or the file already contains the levies and the entry adds them once more. **Nothing is changed by itself** — the notice asks you to compare with a bill and says which amount to set in the Configure dialog. It goes away as soon as the amount fits, and it can be ignored if your price matches the bill. Where the comparison tells nothing, nothing is said.
- **New: a notice where a rate in the operator's file is implausibly high.** A few operators' 2027 files have one rate ten times its neighbours — 97 Rp/kWh between rates of 9.7 — most likely a slipped decimal point. The integration keeps showing the figure as the file has it, but where the energy or grid product of your entry has a rate above 60 Rp/kWh, a notice under Settings → Repairs now names the product and the rate and says that the error is in the operator's file. It goes away by itself once the file is corrected.

## 1.24.0 — 2027-01-02

- **New: setup proposes whether the grid price contains the national levies.** The tariff format prescribes a grid price with the levies in it, and the box "Grid tariff already includes the federal levies" was ticked for everybody. A comparison of the 2027 files with what the operators reported to ElCom shows that about one operator in five publishes the grid price without them; whoever left the box ticked there has a price about 3 Rp/kWh too low. Setup now compares the chosen operator's file with the grid prices it reported to ElCom and ticks the box or leaves it empty accordingly, with a sentence that says so. Where the two cannot be compared (other product names, rates further apart than the levies, no answer from ElCom) the box is ticked as before. It is a proposal: the box can be changed in setup, and the amount afterwards, as before. **Existing entries are not changed** — if your price is about 3 Rp/kWh off your bill, see [National levies](https://github.com/prusuino/ha_swiss_electricity_price#national-levies-included-in-the-grid-tariff-or-not).
- **New: storage refund sensor.** Many grid tariffs name what the operator pays back of the grid price for each kWh a storage (a battery) returns to the grid. `..._grid_<product>_storage_refund` shows it in CHF/kWh, as the operator's file gives it. It is created only for products with a refund above 0 and enabled like the base fee: for the grid product chosen at setup, disabled for the others. It is not part of the price sensors.
- **Changed: the entities of energy and grid products that are gone from the operator's file are removed at the next start.** Operators replace products from one year to the next, and the sensors of the old ones (price, high and low rate, base fee) stayed "unavailable" for good. They are now removed when Home Assistant starts, provided the file has this year's tariffs and both products of your entry, so that a wrong or broken file at the operator's address cannot cost any entity. A product that is in next year's set is kept, and so is one that only has another year in its name. Long-term statistics already recorded stay in Home Assistant's database. Metering-fee and levy entities are not touched.

## 1.23.1 — 2027-01-02

After the reports of the first days of the year, the 2027 file of every operator that publishes one (381 files) was read with the integration and checked for prices and levels that cannot be right.

- **Fixed: a product entered in Rp with rates on both sides of 3 was read wrong since 1.23.0.** With each window read on its own, 2.85 next to 3.15 became 285 Rp/kWh (one operator's medium-voltage tariff). A value of 3 or less in a product that has values above 3 is now read the way that brings it closer to those: 0.1644 next to 10.62 is CHF, 2.85 next to 3.15 is Rp.
- **Fixed: windows that never apply counted as high or low tariff.** Some operators list further windows of the whole day after the ones that cover it: the national levies (0.19, 0.17 Rp/kWh), or the single rate they also offer. The price was right, as the first window that covers a moment applies, but the low-tariff reference price showed 0.17 Rp/kWh, the level was measured against it, and the schedule listed them. Such windows are now left out. This concerns products of about a dozen operators.

## 1.23.0 — 2027-01-02

- **Fixed: a product with one price entered in Rp and the others in CHF was read 100 times too low** (#16, reported by @dobunzli). The format wants CHF/kWh; where a file has prices above 3, they are read as Rp/kWh. That was decided for the product as a whole, so one such window made the others a hundredth of their price: in one operator's 2027 file the grid tariff was 11 to 18 Rp/kWh too low in the evening, at night and at weekends, and the tariff level was wrong. Each window is now read on its own.
- **New: power price sensor** (#17, reported by @kunoGit). Some grid tariffs charge per kW of the highest power drawn in the month, next to the price per kWh. `..._grid_<product>_power_price` shows that rate in CHF/kW/month (or the unit the operator's file names). It is created only for products with a power price above 0 and enabled like the base fee: for the product chosen at setup, disabled for the others. It is not part of the price per kWh, as it depends on the peak and not on the energy. Where an operator has several rates, the state is the highest and the attribute `schedule` lists them.
- **Changed: the price of the next tariff period is "unknown" instead of "unavailable" while there is nothing to preview.** Operators publish next year's tariffs by the end of August, so the sensor has no value for most of the year; "unavailable" looked like a fault. It is still unavailable when the current price is (a chosen product or the municipality is gone from the file). An automation that waits for the sensor to leave `unavailable` has to wait for it to leave `unknown` now.

## 1.22.0 — 2027-01-01

- **Fixed: tariffs whose rates change with the season had the wrong level and the wrong high and low reference prices** (#15, reported by @jaboulet). High and low were measured against every rate of the year. With a high and a low tariff in winter and one cheaper rate in summer, the winter low tariff was therefore called "Medium tariff", the summer rate "Low tariff", and the low-tariff reference price showed the summer rate all year. The level is now measured against the rates of the current month, and the high and low reference prices (of each product and the combined ones) are those of the current month; they change with the season at midnight. A tariff with one rate all day that differs by season is not affected: winter stays its high tariff and summer its low tariff. The price itself was right before and is unchanged.
- **Changed: with one rate for energy, the tariff level follows the grid tariff where that has a high and a low rate.** The combined price changes with the grid's rate, but the level said "Flat tariff" and there was no high-tariff binary sensor and no tariff calendar. The level sensor, the `tariff_level` and `next_level` attributes, the binary sensor and the calendar now show the grid tariff's high and low in that case; binary sensor and calendar are added by themselves. This also applies in a season in which an energy product with a high and a low tariff in the other season has one rate. Nothing changes where the energy product has a high and a low rate, and a tariff with one rate for both stays a "Flat tariff".
- Fixed: the integration named itself with an old version number when it read an operator's file.

## 1.21.3 — 2027-01-01

- **Fixed: Home Assistant was held up while an operator's dynamic prices were missing.** Past the last published price, the search for the next price change went through 400 days by the quarter-hour, at every update of the price sensor: many seconds each time, in which nothing else ran. It now ends two days after the last published price. This affected entries on a dynamic tariff whose operator did not answer for longer than its prices reached; the action `get_price` asked for a moment past the published prices did the same.
- **Fixed: the high-tariff and low-tariff reference prices were unknown when only the energy tariff or only the grid tariff has two rates.** High and low tariff for energy with one grid price is a common pair; the one rate now counts at both levels. They stay without a value when neither has two rates, and on a dynamic tariff.
- **Fixed: a tariff that gets or loses its second rate with the new year.** The high-tariff binary sensor and the tariff calendar were only set up at the start. A tariff that became a flat one left them at "off" and without events until the next restart, and unavailable for good after it; one that got a second rate had neither until a restart. They are now added when the second rate appears, unavailable while there is one rate, and removed at the next start, with the high and low rate sensors of the product.
- **Fixed: a new entity every January for products with the year in their name.** The two products of your entry were followed already; every other product, base fee and metering fee of the file became a new entity ("Profil Energie 2027") and left the old one behind unavailable. At the start, a product whose name differs from last year's in the year only now goes on in last year's entity, with its entity id and history. Where the new entity has been made already (at midnight, or by an earlier version), the older one goes on and the newer one is removed.
- **Fixed: an address that returns JSON which is no tariff file** (an empty list, a text) made every entity unavailable until the next day. The prices now stay as last read and the file is asked for again soon, as with any other unreadable answer.
- **Fixed: no number entities for the levies and the VAT rate on an entry without a municipality** (a file without a municipality section, or "my municipality is not listed").
- **Changed: a product or municipality that is gone from the operator's file is no longer replaced by the first one of the list.** When the stored name is missing, the field in the **Configure** dialog is now empty and has to be filled in. Before, the first name stood there and could be saved unnoticed, with the price of another tariff. A name that is the only one on offer is still filled in.
- **Fixed: the tariff level said "Flat tariff" with one rate for energy and a dynamic grid tariff.** It now says "Dynamic tariff", in the tariff level sensor, in the attributes of the price and in the answers of the actions. With high and low tariff for energy the level stays the energy tariff's, as before. Prices are not affected.

## 1.21.2 — 2026-12-31

- **Fixed: the price of Groupe E's Vario grid tariff would have been 2.66 Rp/kWh too low from 1 January 2027 on**, 2.88 with VAT. For days from 2027 on, version 2 of Groupe E's interface, which its tariff file still names, leaves the national levies out of the grid price. The integration now reads version 3 for these days, where the figure with the levies is given ([#13](https://github.com/prusuino/ha_swiss_electricity_price/issues/13)). Nothing has to be set.
- **Fixed: the same for the dynamic grid tariff of Primeo**, which starts on 1 January 2027. Its interface gives the national levies only in the sum of energy and grid; the grid price is now taken from there, with the levies in it.
- Checked for the other operators that publish dynamic prices openly: at EKZ (the addresses named in its file) and CKW the grid price contains the levies, for 2027 as well at CKW. BKW has not published prices for its dynamic grid tariff yet.
- **Licence.** The source code is now under the GNU General Public License v3.0 (GPL-3.0). Versions up to and including 1.21.1 stay under the MIT License they were published with.

## 1.21.1 — 2026-12-31

- **Fixed: next year's prices were missing where the operator publishes them in a file of its own.** Most operators register a new address with ElCom for every year; the integration looked at next year's only when this year's no longer worked. From August on it now reads both, so the preview of next year's price, its notification and, on 31 December, tomorrow's prices are there, and the change at midnight needs no request.
- **Fixed: a product with the year in its name was lost at New Year.** "Basis Netz" that becomes "Basis Netz 2027" is recognised as the same product; the price goes on and nothing has to be chosen again. A product that is really replaced by others still has to be chosen anew, and a repair notice says so.
- **Fixed: on a page that links one tariff file per year, the first one was used even if it was for another year.** The file with tariffs for today is now looked for among them.

## 1.21.0 — 2026-12-31

- **New: a price card of its own.** It draws the price curve of today and tomorrow, with the price of the moment, the next change, the lowest, average and highest price of today, and the cheapest stretch in one piece for a run whose length you set on the card. For every tariff, without another card from the Marketplace, in English, German, French and Italian. Its parts, the days shown, the height and the colors can be set in the visual editor. How to add it: [The price card](https://github.com/prusuino/ha_swiss_electricity_price#the-price-card).
- Nothing changes for existing entries.

## 1.20.0 — 2026-12-31

- **New action `elcom_tariffs.get_cheapest_window`: the best start for a load that runs without a break.** Give it how long the load runs and, if you like, when it may start at the earliest and has to be finished at the latest. It returns the unbroken stretch with the lowest average price, by the quarter of an hour on a dynamic tariff, together with what the run would cost per kWh if it started right away. `get_price_schedule` with `cheapest_hours` is unchanged; it returns single hours that need not lie next to each other.
- **CKW Netz Business dynamic (from 2027) can be chosen.** CKW's tariff file gives its household and its business grid tariff the same address, and the business tariff was refused at setup because the address answered with the household prices. The address accepts the name of the tariff, which the integration now adds for both.
- The logo has the size Home Assistant asks for.
- Nothing changes for existing entries.

## 1.19.1 — 2026-12-27

- **Fixed: the search for the grid operator could not be emptied to see the whole list again.** Home Assistant leaves an emptied field out of the answer, and the dialog put the old text back.

## 1.19.0 — 2026-12-23

More dynamic tariffs for 2027.

- **New: dynamic tariffs whose prices the operator hands out to its customers only** – AEW (*Classic Dynamic*, *Power Dynamic*), EW Höfe (*Stromnetz 400B Vario*) and Energie Thun (*Netznutzung Haushalt dynamisch*). When you choose such a product, setup asks for the key (API token) your operator gave you and for the number of your metering point. Until now these products were refused because their prices "could not be read". If the key is refused later, Home Assistant asks for a new one. Key and number go to the operators' common platform only and are left out of the diagnostics.
  **Not yet tried by a customer:** this follows the platform's public description and has not been checked with a real key. If you have one of these tariffs, please report in the issues how it went.
- **BKW "Sonne scheint":** the integration now asks BKW for the grid price; without that, the answer holds the feed-in tariff only. BKW does not publish these prices yet, so the product is still refused at setup until it does. As the discount differs between five regions, no price is shown rather than another region's.
- **Energie Thun:** its dynamic grid tariff, filed among the energy products by mistake, is offered as the grid product it is.
- Nothing changes for existing entries.

## 1.18.0 — 2026-12-22

Made ready for the change of the year, when most operators' tariffs change at the same midnight.

- **The price no longer disappears because the operator's server does not answer.** One failed read of the tariff file made every entity unavailable until the next read a day later. The prices now stay as last read – they are published for the whole year – and the file is asked for again after a quarter of an hour, then at growing intervals. At New Year the new tariffs are taken from the file already read, without a request at midnight.
- **On 31 December the price curve knows next year's prices.** `raw_tomorrow`, `price_next_hour`, `next_change`, the actions and the calendar went on with the old tariffs past midnight. They now use the tariffs, municipal levy and national levies that apply at each hour. The shape of the attributes is unchanged.
- **One bad record no longer takes a whole file down.** A mistake in one of next year's tariffs made this year's prices unavailable as well. Such a record is left out and named in the log.
- **The right year is picked in more files:** where last year's tariffs carry no end date, where a single fee is valid longer than the prices, and where the operator has not replaced its file yet. In the last case the most recent prices stay, and the file is looked at every six hours instead of at every tariff switch.
- **National levies 2027.** Swissgrid's tariffs change on 1 January: system services 0.19, electricity reserve 0.17 and solidarity surcharge 0.19 Rp/kWh, together with the grid surcharge of 2.30 that is **2.85 instead of 3.03 Rp/kWh**. If your *National electricity levies* are set to exactly 3.03, they change to 2.85 at New Year by themselves. Any other amount, 0 included, stays as it is, and you can set the number to what you like at any time.
- **Dynamic prices: today's curve stays whole when a read fails.** The hours already past were dropped, so the lowest price of the day could jump to another time and start an automation twice.
- **Dynamic prices: a notice when a product shares its price address with another one.** Setup has refused such a product since it is not known whose prices the address gives. An existing entry whose product becomes one with a new file now gets a repair notice and no price, instead of possibly the other product's.
- **Dynamic prices: the hour that comes twice at the end of October** is now followed quarter by quarter, and its two hours have their own mean in the action.

## 1.17.5 — 2026-12-21

- **Dynamic prices: the new answer format is read as well.** From 2027 Groupe E publishes its Vario prices at a new address (API v3) in version 2.0.1 of the common tariff format. There a price component is an object with the price per kWh under `energy` instead of a list, and the grid price with the national levies, until now `grid`, is called `dso`. Both shapes are read, and a grid product takes `dso` where the answer has it, so the price is the same before and after an operator's tariff file switches to the new address. Nothing changes for the present address, which Groupe E keeps running until 1 April 2027; the attributes `raw_today` and `raw_tomorrow` are as before. Thanks to @roberto-bonuccelli for the notice ([#13](https://github.com/prusuino/ha_swiss_electricity_price/issues/13)).

## 1.17.4 — 2026-12-21

- **Fixed: IWB (Industrielle Werke Basel) could not be set up.** The file IWB publishes holds two complete JSON documents one after the other, next year's tariffs and this year's, and reading it stopped at the second. Such a file is now read as a whole and the records valid today are used, as for any file holding two years. Thanks to showup in the Home Assistant community forum for asking about IWB.

## 1.17.3 — 2026-12-19

- **Fixed: a municipality without a levy could not be chosen.** An operator's file names only the municipalities that have an entry under municipal levies. WWZ lists four of its eleven; a customer in Zug, Baar or Cham had to pick one of the four and got its levy. The list of municipalities now ends with *My municipality is not listed (no municipal levy)*, at setup and under **Configure**. Thanks to @rolandsteinmeyer for the report ([#12](https://github.com/prusuino/ha_swiss_electricity_price/issues/12)).
- **New: a notice when a municipal levy is a percentage.** Where the file gives a levy as a percentage of the grid charges, with a price of zero and the percentage only as text, the combined price cannot contain it. A notice under Repairs now says so and quotes the operator's wording, instead of the price being silently too low.
- If you chose a wrong municipality because yours was missing: open **Configure** and pick the new last entry. Entities and history stay.

## 1.17.2 — 2026-12-15

- **README rewritten.** Short highlights at the top, the features as chapters of their own before the installation, then automations and troubleshooting. All links are full links, so they also work where the README is shown outside GitHub.
- New screenshots.
- Nothing changes in how the integration works.

## 1.17.1 — 2026-12-14

- **Quality scale: Platinum.** The whole code is typed and checked by mypy in strict mode on every push (the last open rule, `strict-typing`). Nothing changes in what the integration does: entities, ids, attributes and settings are as before.
- **Setup: a dynamic product without an address is refused on purpose.** A product the tariff file marks as dynamic and gives rates of its own, but for which it names no usable address for the prices, was turned down only because the attempt to read from nowhere failed. The dialog now says so directly, with the same message as before (*dynamic prices unavailable*), and no request is made.

## 1.17.0 — 2026-12-14

- **New: the part of the municipal levy that is billed without VAT** (#11). Some municipalities put a tax and a fee into the one levy the operator publishes; the tax is billed without VAT, and the tariff file does not tell the two apart. `number.elcom_<operator>_<id>_municipal_levy_vat_exempt` (Rp/kWh, default 0, also in the Configure dialog) takes that part out of the sum VAT is charged on and adds it back after it. The levy itself stays the operator's figure, and an entry that leaves the number at 0 is calculated exactly as before. The `calculation` attribute shows the split, and the combined price sensors gain the attribute `municipal_levy_vat_exempt_rp_kwh`.

## 1.16.0 — 2026-12-14

- **EKZ: the standard tariff while the dynamic prices are missing.** EKZ's tariff sheets say that its standard tariff applies when the prices of a day are not available by 20:00 the day before. An entry on a dynamic EKZ product now shows that price instead of no value: the missing quarter-hours are priced with *EKZ Netz 400ST* or *EKZ Energie Erneuerbar*, also in `raw_today` / `raw_tomorrow`, and the new attribute `standard_tariff_in_force` names the products used. Whether the prices are missing at EKZ or only did not reach your Home Assistant cannot be told from here, so read such a day as an estimate. Other operators are unchanged: without a rule of this kind the price stays without a value.
- **New for entries on a dynamic product: when the price is lowest and highest.** Two sensors, `price_lowest_start` and `price_highest_start`, hold the moment today's combined price is lowest or highest (attributes `end` and `price`). The state is a point in time and can be used as the `at:` of a time trigger.
- **EKZ 2027.** From 2027 EKZ's dynamic grid tariff differs by tariff cluster, and the operator's file lists one product per cluster (*EKZ Netz 400D Cluster 1* to *4*). Nothing changes in the integration for that; an entry on the 2026 product *EKZ Netz 400D* will ask for the new choice in January through the usual repair, and your cluster is shown in myEKZ.

## 1.15.0 — 2026-12-02

- **Dynamic tariffs.** Since 2026 operators may offer grid and energy tariffs whose price changes every quarter of an hour. Such a product has no rates in the operator's tariff file; the file names the address its prices are published at. The integration now reads them: a dynamic product can be chosen at setup and in the Configure dialog like any other, and its rate of the quarter-hour takes the place of the high or low rate in the combined price — with the municipal and cantonal levies and VAT added as for every other product. Which operators offer one is not listed anywhere in the integration; it follows from their files (at the time of writing EKZ and Groupe E for 2026, CKW from 2027).
- **What a dynamic entry shows**: the combined price and the product's own rate change at every quarter of an hour. `raw_today` and `raw_tomorrow` have one entry per quarter-hour and reach as far as the operator has published (tomorrow's prices appear some time in the afternoon or evening). The tariff level of a dynamic energy product reads "Dynamic tariff"; it has no high-tariff binary sensor and no tariff calendar. The action `get_price_schedule` stays hourly, each hour being the mean of its four quarters. The diagnostics download says where the prices are read and how far they reach.
- **How often the operator is asked**: only for the product an entry is set to, once an hour while tomorrow's prices are missing, every six hours once they are there, and after ten minutes while there is no price for the present moment. A read that fails keeps the prices already known and is logged once.
- **Setup checks the prices.** A dynamic product whose prices cannot be read when you choose it is refused with a message instead of ending in an entry without a price.
- **Two dynamic products at one address are not mixed up.** Where an operator's file gives two dynamic products of the same kind the same address, the prices read there may be the other product's. Such a product is refused at setup and in the Configure dialog with a message (at the time of writing the business grid tariff of CKW, from 2027; the household tariff, whose prices the address returns, stays usable).
- **Products nothing can price are no longer offered at setup** (no rates in the file and no address of dynamic prices). The coordinator has left them out since 1.7.0, so choosing one ended in a repair issue.
- **Existing entries are unchanged**: no new entities, no additional requests, the same values. One thing changes for everybody: the price curve (`raw_today`, `raw_tomorrow`) of the current-price sensor is no longer written to the database with every state. It stays on the entity for charts and automations.

## 1.14.0 — 2026-12-01

- **Quality scale: Gold.** Entity names and icons now come from Home Assistant's translation files (German, English, French, Italian) instead of the integration's own lookup and the code, and the integration meets the Gold rules of the Home Assistant integration quality scale (before: Silver). The texts shown as a state or in an attribute — the tariff level, the calculation — stay where they were.
- **What you notice: nothing on an existing installation.** Names read as before, with the device name in front and the same wording in each language; entity ids, values, units, attributes and history are unchanged, and a name you set yourself is kept. The high-tariff binary sensor still shows the rising or falling arrow, now chosen by Home Assistant from its state (the `icon` attribute is gone). On a new installation the two diagnostic sensors `..._diagnostics_path` and `..._diagnostics_filename` start disabled — the host sensor carries the full address of the tariff file as an attribute; they can be enabled in their entity settings. As before, only the base fees, municipal levies and cantonal levies that belong to your choice start enabled.

## 1.13.0 — 2026-11-20

- **Entity names follow the Home Assistant convention** (`has_entity_name`): an entity carries its own short name and Home Assistant puts the device name in front. Current Home Assistant versions already showed the names that way, so nothing changes there; the entity ids stay as they are. On an older Home Assistant the device name now appears in front of the entity name, and a name you gave an entity yourself is kept.
- **Tests.** The tests now cover more than 95 % of the code, and the test workflow fails below that. Every platform declares its parallel updates. Nothing changes in how the integration works.
- **Quality scale: Silver.** With the two points above the integration meets the Silver rules.

## 1.12.3 — 2026-11-20

- **A municipal levy published as a product is added to the price.** A few operators have no municipality section in their file and list the levy for their municipality as a product of its own instead ("Abgabe an die Gemeinde", one rate around the clock). It showed as a sensor but was missing in the combined price. The integration now takes such a record for what it is: its rate is in every combined price (`municipality_rp_kwh`, and named in `calculation`), and it is no longer offered as an energy or grid product at setup. Only where the file has no municipality section and the record's name says so outright; files with a municipality section are read exactly as before. The record's own sensor stays. Reported by @kunoGit (#10).

## 1.12.2 — 2026-11-19

- The Home Assistant Marketplace lists the integration under *Energy → Energy prices*. The repository is marked as made for Switzerland. Nothing changes in how the integration works.

## 1.12.1 — 2026-11-09

- **Municipal levy: the network level of the grid tariff product settles the record.** Operators that publish one levy record per network level state the level in the record (`customerVoltageLevel`), and every grid tariff product states it as well. 1.12.0 did not read it, so these municipalities ended in the question which record applies, with the price calculated from the last record in the file — for a household often the one for medium voltage. Now only the records of the grid product's network level count (and those that state none). Where that leaves one rate, it is taken without a question (`resolved_by: voltage_level`). Where several levies remain on the level because they are charged side by side, the setup step, the Configure dialog and the repair issue list those alone instead of the records of every level.
- **Checked against more files.** The check for 1.12.0 missed the files of 20 operators. Of 203 operators with a machine-readable file, 25 list several different levy records for a municipality (1.12.0 said 20 of 183). 14 of them are now settled without a question for every grid product (1.12.0: 6), 3 for part of their municipalities or grid products, and 8 need the choice.
- **New**: `voltage_level` for every record in the `records` attribute of the municipal levy sensor, and for the products in the diagnostics download.
- **Log**: the warning about a municipal levy that the file does not give in CHF/kWh is written for your own municipality only. Until now it came for every municipality in the operator's file, with each fetch; for the others it now goes to the debug log.
- **Existing entries**: an entry that 1.12.0 flagged with the repair issue and whose network level names the record is corrected by itself, and the issue is withdrawn; the municipal levy and the combined price can change with it. What 1.12.0 already settled stays as it is (compared for all 10 090 combinations of file, grid product and municipality). Where an operator uses one title for the records of several network levels, the record's key now carries the level, so a choice made for such a record in 1.12.0 is asked for once more.

## 1.12.0 — 2026-11-09

- **Fixed: wrong municipal levy where the operator's file has several for one municipality** (#9, reported by @delixfe). A tariff file can carry any number of municipal levy records, and the integration kept whichever came last for a municipality — in the reported case the medium-voltage record (0.8 Rp/kWh) instead of the one for low-voltage customers (1.75 Rp/kWh). Every record is kept now, and the levy of an entry is settled in this order: your own choice; the only record, or several with one and the same rate; the record that carries the same customer type as the chosen grid tariff product. A check against all machine-readable files found several different levy records for one municipality in 20 of 183; for eight of those operators the grid product names the record (for six of them with every grid product).
- **New: choose the municipal levies on your bill.** Where the file does not tell — levies named by voltage level only in their title, or several levies that are all charged side by side — a new setup step lists the records with their rates; the ticked ones are added up. The same list is in the Configure dialog, where a choice also overrides the automatic pick. Reconfigure keeps a choice on offer.
- **New: repair issue for an ambiguous municipal levy.** An existing entry whose levy cannot be settled keeps the value it had and gets a repair issue that lists the records and points to the Configure dialog; it is withdrawn once a choice is made, and comes back if a chosen record is dropped from the file or renamed.
- **New attributes on the municipal levy sensor**: `tariff_record`, `customer_type` and `resolved_by` (`single_record`, `customer_type`, `selection`, `unresolved`), plus `records` with every record of the municipality where the file has more than one. The diagnostics download includes the same for the entry's municipality.
- **Fixed: Reconfigure reloads the entry.** A changed operator, municipality or product took effect only after the next restart or manual reload.
- **Existing entries**: where the grid product names the record, the municipal levy and with it the combined price are corrected without any action — they can change, typically upwards, to the figure on the bill. Everything else is unchanged; entity ids are kept.

## 1.11.1 — 2026-11-09

- **Version on the service card.** The integration's version now appears on its service card under Settings → Devices & services, where the entities are listed.

## 1.11.0 — 2026-11-09

- **Quality scale Bronze.** The integration keeps its coordinator in the config entry's runtime data, the README gained removal instructions and a quality-scale section, and the manifest declares the **bronze** tier. A test suite (tariff windows and the rate at a moment, record parser, validity selection, file decoding, config flow with operator search, product selection, duplicate, manual fallback, unreachable directory and reconfigure) runs on every push. No change to entities or configuration.

## 1.10.0 — 2026-11-08

- **New: reconfigure an entry in place.** The entry's menu under **Settings → Devices & services** now offers *Reconfigure*, which runs the same steps as the setup: operator, municipality and tariff products, for example after a move. The entry keeps its id and the user's options; entities of a selection that stays keep their ids and history, entities of one that is replaced are recreated. A change that would duplicate another entry is refused.

## 1.9.0 — 2026-11-07

- **New: cantonal levies from the operator's file** (#8). The `cantonalTaxes` section of the tariff file is parsed; each entry gets a sensor `sensor.elcom_<operator>_<id>_cantonal_levy_<entry>` (Rp/kWh in force — Geneva's PCP has a high and a low rate — with canton, label and validity as attributes). Which entries belong on your bill, and which of those are billed **without VAT**, is chosen in a new setup step and in the Configure dialog; the chosen ones go into the combined price, the VAT-exempt ones after the VAT. Nothing is preselected, because operators fill this section very differently: a survey of all machine-readable files found cantonal taxes (VD, NE, JU, GE, ZH) but also the federal levies, municipal concession fees and lump sums under this heading — adding them unasked would double-count the federal levies for some users. A chosen entry that later disappears from the file is named in the repair issue, like a vanished product.
- **New: `number.elcom_<operator>_<id>_vat_exempt_levies`** — an amount in Rp/kWh added to the combined price after VAT (default 0), for a cantonal tax such as Vaud's 0.6 Rp/kWh when the operator's file does not carry it. Also in the Configure dialog, and for manual entries.
- The `calculation` attribute of the combined price sensors shows the cantonal and the VAT-exempt parts when they are not 0; the per-component attributes gain `cantonal_levies_rp_kwh`, `cantonal_levies_vat_exempt_rp_kwh`, `cantonal_levies`, `cantonal_levies_vat_exempt` and `vat_exempt_levies_rp_kwh`. The price curve, the next-period preview, the calendar and the actions use the same arithmetic (now in one place, `levies.py`).
- The diagnostics download lists the parsed cantonal levies.
- **Existing entries are unchanged**: no cantonal levy is added until one is chosen, the new number starts at 0, entity ids are kept. The user agent now carries the current version.

## 1.8.1 — 2026-11-06

- **Changed: the diagnostics download no longer contains the entry's title and unique id.** The municipality stays in the entry data, because a tariff problem cannot be checked without it; the README says so.

## 1.8.0 — 2026-11-06

- **New: actions with response data.** `elcom_tariffs.get_price` returns the price in force at any moment (now by default) with its tariff level, how long it stays and the price that follows; `elcom_tariffs.get_price_schedule` returns the hourly price curve of a period (from the current hour to the end of tomorrow by default, up to 14 days) with minimum, maximum and average and, on request, the N cheapest hours — for shifting a load into them from a script, an automation or an Assist LLM. Both take the tariff entry as a field and work for automatic and manual entries alike; readable errors for an unknown or unloaded entry, a missing tariff selection and an invalid period. Field names and descriptions in all four languages; the README has an example with `response_variable`.

## 1.7.0 — 2026-11-03

- New: **tariff calendar** `calendar.elcom_<operator>_<id>_tariff` — every stretch of high or low tariff of the configured energy tariff as a calendar event, with the combined price as description. Swiss tariffs are time-of-use schedules, so the calendar is known for any date; it works with calendar triggers ("30 minutes before the next low-tariff stretch") and the calendar card. Created for tariffs with more than one level, automatic and manual entries alike.
- New: **next tariff period preview** `sensor.elcom_<operator>_<id>_price_next_period` — operators publish next year's tariffs months ahead (ElCom deadline 31 August), and the file then carries both sets. The sensor shows the combined price under the upcoming set at this very moment, directly comparable to the current price sensor, with the fixed high/low prices of both periods and the change in percent as attributes. Unavailable while the file holds no upcoming set.
- New: a **notification** the first time an upcoming tariff period appears in the file: energy + grid rates, high and low, old → new, with the change in percent. Once per period.
- New: a **repair issue** when the energy or grid product or the municipality chosen at setup is no longer in the operator's file (renamed or removed), naming what is missing and pointing to the Configure dialog, instead of silently unavailable sensors.
- New: **diagnostics download** (entry menu → Download diagnostics) with the entry's configuration and what was parsed from the operator's file, for issue reports.
- Fixed: **German, French and Italian weekday and month spellings** in tariff windows (`So` for Sunday above all — the VSE format prescribes `Su`, but a share of operators, mostly municipal utilities, writes the German abbreviations). Their files had no window at all on Sundays, so the combined price fell back to the levies alone every Sunday. Found in a survey of the operators' files; `Mo Di Mi Do Fr Sa So`, `Lu Ma Me Je Ve Sa Di`, `Lu Ma Me Gi Ve Sa Do` and `Mon … Sun` are now understood.
- Fixed: a moment no window of a product covers (a file missing a season or a day) now takes the product's lowest rate instead of zero.
- Fixed: prices an operator enters in Rp/kWh instead of the prescribed CHF/kWh (a file with "15.9 CHF/kWh" was found) are recognised by their size and read as Rp, with a warning in the log.
- Fixed: auto-detection of the tariff file on an operator's web page picked the **first `.json` link on the page**, which on several sites is the web-app manifest next to the favicons — setup then failed with an unreadable file although the tariff file was linked further down. Links that are site furniture (manifest, favicon, WordPress API) are skipped now, a link whose name mentions tariffs or prices is preferred, and single-quoted, upper-case and query-string links are recognised.
- Fixed: a tariff file **not encoded in UTF-8** (two operators export it in a Windows code page) could not be read at all; such a file is now decoded as Windows-1252 with a warning.
- Fixed: **municipal levies entered as whole numbers** such as 70, 85 or 230 instead of 0.0070, 0.0085 or 0.023 CHF/kWh (seven operators in the survey, among them a large one that notes a yearly cap in the comment) were added as 70, 85 or 230 Rp/kWh. No Swiss municipal levy reaches 10 Rp/kWh, so such figures are read as hundredths of a Rappen, and a figure between 0.1 and 10 as Rp, with a warning in the log.
- Changed: products without any price windows, or with every window priced at 0 (dynamic market-price products such as BKW "Sonne Scheint" or CKW "dynamic", or a product whose rates the operator left out of the file), are no longer offered at setup or shown as sensors — nothing in the file can price them.
- The fixes above come from a survey of the files of all 553 operators in ElCom's directory (one request per operator). 448 operators registered a link; 183 files are machine-readable (8 of them with next year's tariffs only, which setup handles), the others point to a web page without a file, a dead link or an invalid file, which no parser can mend. With these changes every one of the 183 files parses without a gap in any product's weekly schedule.
- Existing entities and their ids are unchanged.

## 1.6.0 — 2026-11-03

- New: the combined price sensor (`sensor.elcom_<operator>_<id>_price_current`, automatic and manual entries alike) carries the **price curve** as attributes: `raw_today` and `raw_tomorrow` list the price for every hour of today and tomorrow (`start`, `end`, `value` in CHF/kWh — the shape chart cards already know from market-price integrations, so existing ApexCharts examples work as they are), plus `min_today`, `max_today`, `avg_today` and `price_next_hour`. Swiss tariffs are time-of-use schedules, so the whole curve is known in advance from the operator's file.
- New: **next tariff change** on the combined price sensor (`next_change`, `next_price`, `next_level`) and on the tariff-level sensor (`next_change`, `next_level`), for countdown cards such as "Low tariff from 19:00". Weekday- and season-restricted windows are taken into account; a flat tariff reports no change.
- New: `binary_sensor.elcom_<operator>_<id>_high_tariff` — on while the configured energy tariff is on its high rate. The tariff-level sensor shows the same as text; the binary sensor is the handier form for automation conditions and conditional cards. Created only for tariffs with more than one level, with the same `next_change` / `next_level` attributes.
- New: the **Configure** dialog of an entry based on the operator's file lets you **re-select the municipality and the energy and grid tariff product** from the file as it is today. Operators rename products or restructure their file from one year to the next (one prefixed every product name with its own abbreviation and dropped the municipality section in November 2026); the renamed products appeared automatically under their new names, but the combined price sensors stayed `unavailable` until the entry was removed and set up again, losing renames and history. Changing the selection reloads the entry; entity ids are kept.
- Changed: an operator file **without a municipality section** no longer makes the combined price sensors unavailable — no municipal levy is added then (shown as 0 in the `calculation` attribute). Setup skips the municipality step for such a file instead of falling back to manual rates.
- Fixed: operators that close the last time window of the day with `23:59` instead of `24:00` (Technische Betriebe Flawil, for one) left the minute 23:59–00:00 without a tariff, so the combined price dropped to the levies alone for one minute every day. `23:59` is now treated as end of day.
- The municipality levy sensors show the operator's remark on the levy as attribute `comment` (BKW, for instance, notes a yearly cap there for levies it publishes as an implausibly high per-kWh figure).
- README: dashboard examples (ApexCharts price curve, countdown card, automation condition).
- Existing entities and their ids are unchanged; the attributes are refreshed at every tariff switch and at midnight, as before, so there is no additional load.

## 1.5.3 — 2026-11-03

- New: a **base fee sensor** for every energy and grid product that carries a monthly base price (`sensor.elcom_<operator>_<id>_grid_<product>_base_fee`, likewise for `energy`; CHF/month, or the unit the operator's file names). The base price used to be available only as an attribute of the product's rate sensor, while the metering fee had a sensor of its own. Only the sensors of the energy and grid product chosen at setup start enabled; those of the operator's other products are created disabled and can be enabled in their entity settings, like the municipality levies since 1.5.1. Products with a base price of 0 get no sensor. (#7, requested by @kunoGit)
- The metering fee sensor shows the unit named in the operator's file instead of always `CHF/month` (`CHF/M` is still shown as `CHF/month`).
- Existing entities are not changed; the new sensors are added after the update without a reload. The base fee is a flat amount per month and is deliberately not part of the per-kWh price sensors.

## 1.5.2 — 2026-11-02

- Fixed: an operator whose web server rejects Home Assistant's default user agent could not be set up and showed no values, although its registered tariff file is valid and publicly reachable. Technische Betriebe Flawil (TBF) answers every request whose user agent contains `aiohttp` with HTTP 406 Not Acceptable; Home Assistant's shared HTTP session identifies itself as `HomeAssistant/<version> aiohttp/<version> Python/<version>`. Requests to an operator's host (tariff file, link verification, auto-detection page) now carry the integration's own user agent, `SwissElectricityPrice/<version> (Home Assistant integration; +repository link)`. The ElCom directory queries are unchanged. (#7, reported by @kunoGit)
- Nothing to do after updating. An entry that fell back to manual rates because of this can be removed and set up again, or kept — the daily check will report that the operator's file now works.

## 1.5.1 — 2026-10-29

- Municipality levy sensors of the municipalities you did not choose are now created **disabled**. An operator such as BKW serves hundreds of municipalities, and all of their levy sensors used to start enabled; only the chosen one does now. The others stay available — enable any of them in its entity settings. An entry set up without a municipality keeps all of them enabled. (#5, reported by @Skylolerr)
- Existing entities are not changed: Home Assistant applies the disabled default only when an entity is first created. To clean up an existing entry, disable the unneeded sensors by hand or remove and re-add the entry.

## 1.5.0 — 2026-10-26

- Setup now asks whether the operator's **grid tariff already includes the federal levies** (grid surcharge Art. 35 EnG, system services, electricity reserve, solidarity surcharge). The official VSE tariff format defines the grid price as including them, and operators such as BKW publish it that way — for those, the previous default of adding 3.03 Rp/kWh counted the levies twice and the combined price came out about 3.3 Rp/kWh above the bill (incl. VAT). Other operators publish the grid price net of the levies and list them separately on the bill; for those the addition is right. The option defaults to *included*, which sets the national levies to 0; unticking it keeps the previous 3.03 Rp/kWh. The amount remains adjustable in the Configure dialog either way. (#3, reported with a bill-level breakdown by @DerAutomatiker)
- The combined price sensor's attributes show the choice (`grid_includes_national_levies`), next to the levy amount that is being added, so a mismatch with the bill is easy to spot.
- Existing entries are not changed: they keep the levy amount they have. If your bill shows the price too high by the levy amount, set the national-levies number to 0.
- README: new section on the two cases, with the figures.

## 1.4.1 — 2026-10-26

- Fixed: a tariff file holding more than one year's tariffs — operators commonly append next year's set to this year's, under the same product names — was parsed as one. Whichever year happened to come last in the file won for each product, municipality and metering fee, and the validity-year diagnostic reported the first set's year (2027 for BKW's file, whose 2027 tariffs precede the 2026 ones). Only the records valid today are used now, in the setup dialog's product and municipality lists as well as for every sensor. When the current period ends (New Year, typically), the file is re-read right then instead of at the next 24-hour fetch. A file with no record valid today falls back to the nearest upcoming set, or failing that the most recent one, with a warning in the log. (#1)
- Fixed: an operator whose registered link redirects straight to the tariff file instead of showing a web page (BKW's `www.bkw.ch/de/tarife-json`) could not be set up without pasting the file's URL by hand — the auto-detection only looked for a link to a `.json` file in the page and did not notice that the page *was* the file. The final URL of such a redirect is used directly now. (#1)
- Fixed: a municipality levy that applies to secondary meters only ("Konzessionsabgabe für Zweitzähler", listed by BKW next to the regular concession fee of the same municipality, usually at a lower rate) replaced the regular levy, because both carry the same municipality name and the secondary-meter one comes later in the file. Such records are recognised by their name or comment (German, French, Italian, English) and no longer override the regular levy; a municipality that has nothing but a secondary-meter levy keeps it. Reported, together with a proposed fix, by @DerAutomatiker in #2.
- Fixed: two products whose names differ only in characters that are dropped from entity ids — BKW's grid products "Benutzungsdauer <= 3500h/a" and "... > 3500h/a" — collapsed into one id, and Home Assistant refused the second entity ("does not generate unique IDs"). The later of two such names now gets a short code appended to its id; the first keeps the plain id, so existing entities are unaffected.
- When the link an operator registered with ElCom for the current year is unusable, the link registered for next year is tried before giving up — from autumn on, many operators have already reported next year's (often newer) link, and that file usually holds the current year's tariffs as well. Applies to setup and to every daily update; a manual URL override is never second-guessed this way.
- Nothing to do after updating: no re-configuration, no changes to existing entities.

## 1.4.0 — 2026-08-29

- Fixed: the high/low tariff switch was only evaluated at the moment the tariff file was fetched, once every 24 hours. Whatever tariff level applied at that moment stayed on for the rest of the day — the tariff-level sensor, every product sensor and the combined current price could show the high tariff straight through a low-tariff night (and vice versa). The active time window is now resolved against the clock every time a sensor is read, and the sensors are refreshed at the minute a window starts or ends (e.g. 22:00 and 06:00), without any additional network traffic. The 24-hour fetch of the tariff file itself is unchanged.
- Changed: the entity ids suggested for newly created entities now carry a short per-entry code after the operator name, and product sensors carry their category (`sensor.elcom_<operator>_<id>_energy_<product>`, `sensor.elcom_<operator>_<id>_price_current`, `number.elcom_<operator>_<id>_vat_percent`, see the README table). Two entries for the same operator no longer collide into `_2` ids, and an energy, grid and metering product sharing one name no longer collide within a single entry. The manual base-fee sensor is suggested as `..._base_fee` instead of `..._grundgebuehr`. **Existing entities keep the ids they already have** — a suggested id only applies when an entity is first created — so nothing changes for automations, dashboards or statistics.
- Products, metering fees and municipalities that appear in the operator's tariff file after setup (a product added for next year) are now created automatically at the next update instead of needing a reload. Entities whose product has disappeared from the file report `unavailable` instead of `unknown`, as the README always promised; they are kept rather than deleted, so renames and customizations survive a file that is only temporarily incomplete.
- Manual entries: the "working tariff file found" repair notification is withdrawn again when the operator's link stops working, or when the entry is reloaded or removed, instead of lingering forever. The daily link check no longer delays startup, so a manual entry's entities come up immediately even when the operator's host is slow to answer.
- Setup dialog: only the operators actually shown in the picker whose registered link points at a `.json` file (at most 60 per search) have their tariff-file link verified, instead of every such operator in ElCom's directory being contacted the moment the dialog opens. The first form appears faster, and servers of operators you did not search for are no longer contacted.
- Setup dialog: adding an operator/municipality/product combination (or a manual entry for an operator) that already exists now shows a translated message instead of the raw text "already_configured". The message shown when ElCom's directory comes back empty now says so, instead of talking about a not-yet-chosen operator.
- The national-levies and VAT number entities update immediately when changed, including from the Configure dialog.
- Metering-fee and manual base-fee sensors show their unit as `CHF/month` instead of the abbreviation `CHF/M`.
- Documentation: the README entity table now lists the manual-mode entities and describes the diagnostics validity-year sensor as it actually works — the year comes from the tariff data's own `startDate`, and only a file without one falls back to a year in the file name (the 1.2.0 note below described the fallback only). SECURITY.md lists every endpoint the integration talks to and why operator links may be plain `http://`.
- Internal: both coordinators are bound to their config entry explicitly (avoids a deprecation notice on recent Home Assistant versions), the device is registered with the proper service entry type, and coordinators are named per entry so log lines can be attributed when several operators are configured.
- Nothing to do after updating: no re-configuration, no changes to existing entities.

## 1.3.1 — 2026-08-29

- Fixed: an entry could end up permanently broken when the operator's tariff-file host was unreachable at startup. 1.3.0 set the number entities up before the first data fetch; when that fetch failed, Home Assistant retried the entry without unloading the platform it had already set up, and the retry aborted with "config entry has already been set up!". That turns a temporary network problem into a terminal setup error, which stops retrying altogether and needs a manual reload. All platforms are now set up once, after the first fetch has succeeded. The number entities may briefly show "unavailable" during such an outage — the trade-off 1.3.0 tried to avoid, but the entry now recovers on its own.
- Fixed: a malformed tariff file from an operator (a price or time window missing a field, an unexpected structure) raised an unhandled error and was reported as an unexpected failure. Such files are now reported like any other data problem, leaving the entities unavailable until the operator publishes a usable file again.
- Added an English translation file. Without it, English — the default language — fell back to raw translation keys throughout setup, the options dialog and repair notifications.
- The minimum supported Home Assistant version is now declared correctly as 2024.12.0. The options dialog (national levies / VAT) has always required it, and entry migration required 2024.3.0, but hacs.json still claimed 2024.1.0.
- Corrected the municipality levy sensor's description, which named the wrong unit.

## 1.3.0 — 2026-07-17

- Setup now asks for your energy tariff product and grid tariff product separately, picked directly from the operator's own product names, instead of inferring the grid product from a single "customer tariff" selection. The previous naming-convention guess (energy product name + " Netz") does not reliably hold across operators — verified against real operator data, where the two products carry the same customer category but neither the same name nor a matching category label. Existing entries are migrated automatically, reproducing the same guess they already relied on, so already-working setups keep working unchanged.
- Fixed: a config entry's national-levies and VAT number entities (and, by extension, every other entity of that instance) could get stuck showing "unavailable" after a Home Assistant restart if the operator's tariff-file host happened to be briefly unreachable at boot — the whole entry's setup was gated on that first network fetch succeeding, even for the two number entities that only ever read local config values and never needed the network at all. They're now set up independently of it.
- Fixed: adjusting the national-levies or VAT number briefly dropped every entity of that instance to "unavailable" and re-fetched the operator's tariff file over the network, just to make the combined-price sensors pick up the new rate. They now update immediately from already-fetched data instead.

## 1.2.0 — 2026-07-17

- Five new diagnostic sensors per operator instance (`sensor.elcom_<operator>_diagnostics_host` / `_path` / `_filename` / `_year` / `_last_checked`) showing which tariff-file source is currently in use: the resolved tariff-file's host, directory path, and file name (split apart so no single value is too long to fit the diagnostics card; the full URL and the ElCom-registered URL are available as attributes on the host sensor), the year found in the filename, and the timestamp of the last successful check — useful for spotting a stale or misdetected link without digging through the logs. Not shown for fully manual rate entries, which have no tariff file to report on.
- Setting up the same operator + municipality + customer-tariff combination (or the same operator twice in manual mode) a second time is now rejected instead of silently creating a duplicate entry.

## 1.1.0 — 2026-07-17

Initial public release.

- Nationwide Swiss coverage: works with any grid operator registered with ElCom, not just a single utility
- Config flow with a searchable operator picker (search by name, refine and resubmit) sourced live from ElCom's official LINDAS registry, instead of scrolling through ~600 entries
- Each operator is labeled with a direct-link or auto-detect hint so link-quality issues are visible before setup, not after — the "direct link" hint is backed by a live reachability + content check (not just the URL's shape), since ElCom's self-reported registry is often stale or points at soft-404 pages
- Manual tariff file URL override during setup, for the (common) case where ElCom's registered link for an operator doesn't work at all
- Fully manual rate entry as a further fallback, offered automatically when neither the registered link nor a manual URL resolves: high/low tariff rate, high-tariff time window and weekdays, optional monthly base/grid fee — still gets a current-price sensor and adjustable national levies/VAT
- The operator's ElCom registration is re-checked on every update (not just once at setup): operators re-report their tariff-file link annually, and a stale link that keeps answering with old data would otherwise never be noticed. The stored link is corrected automatically when it changes.
- The actual tariff-file link is freshly re-discovered on every update instead of being cached after the first resolve — so a changed filename behind an operator's page that itself didn't change is picked up too, not just an outright broken link.
- A user-supplied manual URL override is never touched by either of the above — it stays exactly as entered.
- A manual rate entry is re-checked once a day in the background for a newly working operator link, raising a repair notification (Settings → System → Repairs) when found, since municipality/customer tariff still need to be picked by hand before switching over.
- All energy + grid tariff products as `sensor.elcom_<operator>_<product>`, with automatic high/low tariff switching by weekday + time
- Fixed high-tariff / low-tariff reference sensors (`_high` / `_low`) alongside every time-based tariff sensor
- `sensor.elcom_<operator>_tariff_level` — indicator of whether the configured tariff is currently on high or low tariff
- Metering fees and all served municipalities' surcharges as individual sensors
- `sensor.elcom_<operator>_price_current` / `_high` / `_low` — combined price (energy + grid + municipal surcharge + national levies + VAT) for the configured municipality and customer tariff, with a `calculation` attribute spelling out the full calculation
- `number.elcom_<operator>_national_levies` / `number.elcom_<operator>_vat_percent` — national levies and VAT rate, directly adjustable
- Multi-language support (German, English, French, Italian) for entity names, device info, tariff-level labels, and the calculation text
- Multi-instance: one entry per operator/municipality/customer-tariff combination
- Data refreshed every 24 hours
