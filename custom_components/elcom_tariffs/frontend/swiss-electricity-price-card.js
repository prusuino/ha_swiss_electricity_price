/* =====================================================================
 * Swiss Electricity Price - price curve card
 * =====================================================================
 * type: custom:swiss-electricity-price-card
 *   entity      the "current electricity price" sensor (required)
 *   name        title instead of the operator's name
 *   run_hours   how long the load runs that the cheapest stretch is looked
 *               for (default 2, steps of a quarter of an hour)
 *   height      height of the curve in px (default 170)
 *   show_price, show_tomorrow, show_stats, show_window   false hides that part
 *   curve_color, window_color             a Home Assistant or CSS color
 *
 * Draws the attributes raw_today and raw_tomorrow of the sensor. Everything
 * is worked out in the browser; the card asks no server and switches nothing.
 * All texts are set as text, never as HTML.
 * ===================================================================== */
(() => {
  const DOMAIN = "elcom_tariffs";
  const CARD = "swiss-electricity-price-card";
  const MINUTE = 60000;
  const HOUR = 60 * MINUTE;
  const SVG = "http://www.w3.org/2000/svg";
  const RUN = { least: 0.25, most: 24, usual: 2 };

  const TEXTS = {
    en: {
      unit: "Rp./kWh", now: "Now", dynamic: "Dynamic tariff", today: "Today", tomorrow: "Tomorrow", pending: "tomorrow not published yet",
      lowest: "Lowest today", average: "Average today", highest: "Highest today",
      cheapest: "Cheapest stretch for", shorter: "Shorter run", longer: "Longer run", at_once: "Starting now",
      flat: "The price stays the same for the whole time shown.", none: "No stretch of this length in the published prices.",
      from: "from", next: "from", table: "Show as a table", chart: "Show as a chart", time: "Time", price: "Price",
      missing: "Sensor not found", no_curve: "This sensor has no price curve. Choose the sensor for the current electricity price.",
      unavailable: "No prices at the moment", curve: "Price curve, arrow keys move through the prices",
      entity: "Price sensor", name: "Title", run_hours: "Length of the run", height: "Height of the curve",
      show_tomorrow: "Prices of tomorrow", show_price: "Current price", show_stats: "Lowest, average, highest",
      show_window: "Cheapest stretch", curve_color: "Color of the curve", window_color: "Color of the cheapest stretch",
    },
    de: {
      unit: "Rp./kWh", now: "Jetzt", dynamic: "Dynamischer Tarif", today: "Heute", tomorrow: "Morgen", pending: "morgen noch nicht veröffentlicht",
      lowest: "Tiefster heute", average: "Schnitt heute", highest: "Höchster heute",
      cheapest: "Günstigstes Zeitfenster für", shorter: "Kürzere Laufzeit", longer: "Längere Laufzeit", at_once: "Bei Start jetzt",
      flat: "Der Preis bleibt in der ganzen Zeit gleich.", none: "Kein Zeitfenster dieser Länge in den veröffentlichten Preisen.",
      from: "ab", next: "ab", table: "Als Tabelle zeigen", chart: "Als Kurve zeigen", time: "Zeit", price: "Preis",
      missing: "Sensor nicht gefunden", no_curve: "Dieser Sensor hat keine Preiskurve. Wähle den Sensor für den aktuellen Strompreis.",
      unavailable: "Im Moment keine Preise", curve: "Preiskurve, die Pfeiltasten gehen durch die Preise",
      entity: "Preis-Sensor", name: "Titel", run_hours: "Laufzeit", height: "Höhe der Kurve",
      show_tomorrow: "Preise von morgen", show_price: "Aktueller Preis", show_stats: "Tiefster, Schnitt, höchster",
      show_window: "Günstigstes Zeitfenster", curve_color: "Farbe der Kurve", window_color: "Farbe des Zeitfensters",
    },
    fr: {
      unit: "ct./kWh", now: "Maintenant", dynamic: "Tarif dynamique", today: "Aujourd'hui", tomorrow: "Demain", pending: "demain pas encore publié",
      lowest: "Minimum du jour", average: "Moyenne du jour", highest: "Maximum du jour",
      cheapest: "Période la moins chère pour", shorter: "Durée plus courte", longer: "Durée plus longue", at_once: "En démarrant maintenant",
      flat: "Le prix reste le même sur toute la durée affichée.", none: "Aucune période de cette durée dans les prix publiés.",
      from: "dès", next: "dès", table: "Afficher en tableau", chart: "Afficher en courbe", time: "Heure", price: "Prix",
      missing: "Capteur introuvable", no_curve: "Ce capteur n'a pas de courbe de prix. Choisissez le capteur du prix actuel de l'électricité.",
      unavailable: "Aucun prix pour le moment", curve: "Courbe des prix, les flèches parcourent les prix",
      entity: "Capteur de prix", name: "Titre", run_hours: "Durée de marche", height: "Hauteur de la courbe",
      show_tomorrow: "Prix de demain", show_price: "Prix actuel", show_stats: "Minimum, moyenne, maximum",
      show_window: "Période la moins chère", curve_color: "Couleur de la courbe", window_color: "Couleur de la période",
    },
    it: {
      unit: "ct./kWh", now: "Adesso", dynamic: "Tariffa dinamica", today: "Oggi", tomorrow: "Domani", pending: "domani non ancora pubblicato",
      lowest: "Minimo di oggi", average: "Media di oggi", highest: "Massimo di oggi",
      cheapest: "Fascia più economica per", shorter: "Durata più breve", longer: "Durata più lunga", at_once: "Avviando adesso",
      flat: "Il prezzo resta uguale per tutto il periodo mostrato.", none: "Nessuna fascia di questa durata nei prezzi pubblicati.",
      from: "dalle", next: "dalle", table: "Mostra come tabella", chart: "Mostra come curva", time: "Ora", price: "Prezzo",
      missing: "Sensore non trovato", no_curve: "Questo sensore non ha una curva dei prezzi. Scegli il sensore del prezzo attuale dell'elettricità.",
      unavailable: "Nessun prezzo al momento", curve: "Curva dei prezzi, le frecce scorrono i prezzi",
      entity: "Sensore del prezzo", name: "Titolo", run_hours: "Durata del funzionamento", height: "Altezza della curva",
      show_tomorrow: "Prezzi di domani", show_price: "Prezzo attuale", show_stats: "Minimo, media, massimo",
      show_window: "Fascia più economica", curve_color: "Colore della curva", window_color: "Colore della fascia",
    },
  };
  const languageOf = (hass) => {
    const language = String((hass && hass.language) || document.documentElement.lang || "en").split("-")[0];
    return Object.prototype.hasOwnProperty.call(TEXTS, language) ? language : "en";
  };
  const text = (hass, key) => TEXTS[languageOf(hass)][key];

  /* ---- numbers ------------------------------------------------------ */

  /* The curve as [{ start, end, value }] in ms and CHF/kWh, without gaps
   * filled and without anything that is not a price. */
  const readSlots = (list) =>
    (Array.isArray(list) ? list : [])
      .filter((s) => s && typeof s.value === "number" && Number.isFinite(s.value))
      .map((s) => ({ start: Date.parse(s.start), end: Date.parse(s.end), value: s.value }))
      .filter((s) => s.end > s.start)
      .sort((a, b) => a.start - b.start);

  /* The mean price from `begin` to `end`, or null when a part has none. */
  const meanOf = (slots, begin, end) => {
    let paid = 0;
    let covered = 0;
    for (const s of slots) {
      const length = Math.min(end, s.end) - Math.max(begin, s.start);
      if (length > 0) {
        paid += s.value * length;
        covered += length;
      }
    }
    return covered === end - begin ? Math.round((paid / covered) * 1e5) / 1e5 : null;
  };

  /* The unbroken stretch of `length` ms with the lowest mean price from
   * `from` on; the earliest of several. The mean of a moving stretch is
   * lowest where it begins or ends on a change of price, as in the action
   * get_cheapest_window. */
  const cheapestStretch = (slots, from, length) => {
    const begins = new Set([from]);
    for (const s of slots) {
      for (const edge of [s.start, s.end]) {
        begins.add(edge);
        begins.add(edge - length);
      }
    }
    let best = null;
    for (const begin of [...begins].filter((b) => b >= from).sort((a, b) => a - b)) {
      const value = meanOf(slots, begin, begin + length);
      if (value !== null && (!best || value < best.value)) best = { start: begin, end: begin + length, value };
    }
    return best;
  };

  /* Round steps for the price axis, in Rappen. */
  const axisStep = (range) => [1, 2, 5, 10, 20, 50, 100, 200].find((step) => range / step <= 4) || 500;

  const priceText = (hass, chf, digits = 1) =>
    (chf * 100).toLocaleString(`${languageOf(hass)}-CH`, { minimumFractionDigits: digits, maximumFractionDigits: digits });
  const runText = (hours) => {
    const minutes = Math.round(hours * 60);
    const h = Math.floor(minutes / 60);
    const m = minutes % 60;
    return [h ? `${h} h` : "", m ? `${m} min` : ""].filter(Boolean).join(" ");
  };

  /* A color of Home Assistant by its name ("teal", "primary") or any CSS
   * color; null for what is neither. */
  const colorOf = (value) => {
    if (typeof value !== "string" || !value) return null;
    if (/^[a-z][a-z-]*$/.test(value)) return `var(--${value}-color, ${value})`;
    return CSS.supports("color", value) ? value : null;
  };

  /* ---- drawing ------------------------------------------------------ */

  const element = (tag, className, content) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (content !== undefined) node.textContent = content;
    return node;
  };
  const shape = (tag, attributes, content) => {
    const node = document.createElementNS(SVG, tag);
    for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
    if (content !== undefined) node.textContent = content;
    return node;
  };

  const STYLE = `
    :host { --curve: #2a78d6; --window: #008300; }
    :host(.dark) { --curve: #3987e5; --window: #1fa83a; }
    ha-card { height: 100%; box-sizing: border-box; padding: 14px 16px 12px; overflow: hidden; }
    .head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
    .now { min-width: 0; cursor: pointer; border-radius: 8px; background: none; border: none; padding: 0; margin: 0;
           text-align: left; color: inherit; font: inherit; }
    .title { font-size: 14px; color: var(--secondary-text-color); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .price { font-size: 30px; line-height: 1.25; font-weight: 500; color: var(--primary-text-color); white-space: nowrap; }
    .price small { font-size: 14px; font-weight: 400; color: var(--secondary-text-color); margin-left: 5px; }
    .level { font-size: 13px; line-height: 18px; min-height: 18px; color: var(--secondary-text-color); overflow: hidden;
             text-overflow: ellipsis; white-space: nowrap; }
    .icon { flex: none; width: 36px; height: 36px; display: grid; place-items: center; border: none; border-radius: 50%;
            background: none; color: var(--secondary-text-color); cursor: pointer; padding: 0; }
    .icon svg { width: 20px; height: 20px; fill: currentColor; }
    .icon:hover, .step:hover { background: rgba(127, 127, 127, 0.18); }
    button:focus-visible, .plot:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 2px; }
    .plot { position: relative; margin-top: 8px; touch-action: pan-y; outline: none; border-radius: 4px; }
    .plot svg { display: block; width: 100%; overflow: visible; }
    .plot text { font-size: 11px; fill: var(--secondary-text-color); font-family: inherit; }
    .grid { stroke: var(--divider-color, rgba(127, 127, 127, 0.3)); stroke-width: 1; }
    .fill { stroke: none; fill-opacity: 0.22; }
    .edge { fill: none; stroke-width: 2; stroke-linejoin: round; }
    .past { opacity: 0.45; }
    .marker { stroke: var(--primary-text-color); stroke-width: 1; }
    .cursor { stroke: var(--secondary-text-color); stroke-width: 1; stroke-dasharray: 3 3; }
    .tip { position: absolute; top: 0; padding: 4px 8px; border-radius: 6px; font-size: 12px; line-height: 17px; white-space: nowrap;
           pointer-events: none; color: var(--primary-text-color); background: var(--card-background-color, #fff);
           border: 1px solid var(--divider-color, #ccc); }
    .tip b { font-weight: 600; }
    .table { position: relative; overflow: auto; margin-top: 8px; }
    table { width: 100%; border-collapse: collapse; font-size: 13px; font-variant-numeric: tabular-nums; }
    th { text-align: left; font-weight: 500; color: var(--secondary-text-color); position: sticky; top: 0;
         background: var(--card-background-color, #fff); }
    th, td { padding: 4px 2px; border-bottom: 1px solid var(--divider-color, #ccc); }
    th:last-child, td:last-child { text-align: right; }
    .stats { display: flex; gap: 8px; margin-top: 10px; }
    .stat { flex: 1 1 0; min-width: 0; font-size: 12px; line-height: 17px; color: var(--secondary-text-color); }
    .stat div { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .stat .value { font-size: 15px; line-height: 21px; color: var(--primary-text-color); }
    .run { margin-top: 10px; padding-top: 8px; border-top: 1px solid var(--divider-color, #ccc); }
    .ask { display: flex; align-items: center; gap: 4px; font-size: 13px; color: var(--secondary-text-color); }
    .ask .label { display: flex; align-items: center; gap: 7px; flex: 1; min-width: 0; }
    .ask .key { flex: none; width: 10px; height: 10px; border-radius: 3px; background: var(--window); }
    .step { flex: none; width: 32px; height: 32px; border: none; border-radius: 50%; background: none; color: var(--primary-text-color);
            font-size: 20px; line-height: 1; cursor: pointer; padding: 0; }
    .step:disabled { opacity: 0.3; cursor: default; }
    .length { flex: none; min-width: 74px; text-align: center; color: var(--primary-text-color); }
    .answer { font-size: 15px; line-height: 21px; min-height: 21px; color: var(--primary-text-color); }
    .compare { font-size: 12px; line-height: 17px; min-height: 17px; color: var(--secondary-text-color); }
    .note { padding: 24px 0; text-align: center; color: var(--secondary-text-color); }
    [hidden] { display: none !important; }`;

  const ICONS = {
    table: "M3 4h18v16H3V4m2 4v3h6V8H5m8 0v3h6V8h-6m-8 5v5h6v-5H5m8 0v5h6v-5h-6z",
    chart: "M3 20V4h2v14h16v2H3m4-4v-4h3V8h4v5h3V6h3v10H7z",
  };

  class SwissElectricityPriceCard extends HTMLElement {
    static getStubConfig(hass) {
      return { entity: priceSensors(hass)[0] || "" };
    }

    static getConfigForm() {
      const main = document.querySelector("home-assistant");
      const own = priceSensors(main && main.hass);
      const entity = own.length ? { include_entities: own } : { filter: { domain: "sensor", integration: DOMAIN } };
      const hass = main && main.hass;
      const part = (name) => ({ name, default: true, selector: { boolean: {} } });
      return {
        schema: [
          { name: "entity", required: true, selector: { entity } },
          { name: "name", selector: { text: {} } },
          { name: "", type: "grid", schema: [part("show_price"), part("show_tomorrow"), part("show_stats"), part("show_window")] },
          { name: "", type: "grid", schema: [
            { name: "run_hours", default: RUN.usual, selector: { number: { min: RUN.least, max: RUN.most, step: 0.25, mode: "box", unit_of_measurement: "h" } } },
            { name: "height", default: 170, selector: { number: { min: 100, max: 600, step: 10, mode: "box", unit_of_measurement: "px" } } },
            { name: "curve_color", selector: { ui_color: {} } },
            { name: "window_color", selector: { ui_color: {} } },
          ] },
        ],
        computeLabel: (field) => text(hass, field.name),
      };
    }

    setConfig(config) {
      if (!config || typeof config.entity !== "string") throw new Error("Please define the price sensor as entity");
      const run = config.run_hours === undefined || config.run_hours === null ? RUN.usual : Number(config.run_hours);
      if (!(run >= RUN.least && run <= RUN.most)) throw new Error(`run_hours must be between ${RUN.least} and ${RUN.most}`);
      const height = config.height === undefined || config.height === null ? 170 : Number(config.height);
      if (!(height >= 100 && height <= 600)) throw new Error("height must be between 100 and 600");
      this._config = config;
      this._height = height;
      for (const [option, variable] of [["curve_color", "--curve"], ["window_color", "--window"]]) {
        const color = colorOf(config[option]);
        if (color) this.style.setProperty(variable, color);
        else this.style.removeProperty(variable);
      }
      this._run = Math.round(run * 4) / 4;
      if (!this._card) this._build();
      this._update();
    }

    set hass(hass) {
      const before = this._hass;
      this._hass = hass;
      if (!this._config) return;
      const id = this._config.entity;
      const same =
        before && before.states[id] === hass.states[id] && before.language === hass.language &&
        before.locale === hass.locale && before.themes === hass.themes;
      if (!same) this._update();
    }

    connectedCallback() {
      if (this._resize) this._resize.observe(this._plot);
      clearInterval(this._timer);
      // the line of the moment and the cheapest stretch move on with the clock
      this._timer = setInterval(() => {
        if (!document.hidden) this._update();
      }, MINUTE);
      this._update();
    }

    disconnectedCallback() {
      clearInterval(this._timer);
      if (this._resize) this._resize.disconnect();
    }

    getCardSize() {
      return 6;
    }

    getGridOptions() {
      return { columns: 12, min_columns: 6, rows: "auto" };
    }

    _build() {
      const root = this.attachShadow({ mode: "open" });
      this._card = element("ha-card");
      this._note = element("div", "note");
      this._body = element("div");

      const head = element("div", "head");
      this._now = element("button", "now");
      this._now.type = "button";
      this._now.addEventListener("click", () => {
        this.dispatchEvent(
          new CustomEvent("hass-more-info", { bubbles: true, composed: true, detail: { entityId: this._config.entity } })
        );
      });
      this._title = element("div", "title");
      this._price = element("div", "price");
      this._level = element("div", "level");
      this._now.append(this._title, this._price, this._level);
      this._toggle = element("button", "icon");
      this._toggle.type = "button";
      this._toggle.addEventListener("click", () => {
        this._asTable = !this._asTable;
        this._update();
      });
      head.append(this._now, this._toggle);

      this._plot = element("div", "plot");
      this._plot.tabIndex = 0;
      this._plot.setAttribute("role", "img");
      this._svg = shape("svg", {});
      this._tip = element("div", "tip");
      this._tip.hidden = true;
      this._tip.setAttribute("aria-live", "polite");
      this._plot.append(this._svg, this._tip);
      const point = (ev) => this._pointAt(ev.clientX);
      this._plot.addEventListener("pointermove", point);
      this._plot.addEventListener("pointerdown", point);
      this._plot.addEventListener("pointerleave", (ev) => {
        if (ev.pointerType === "mouse") this._point(null);
      });
      this._plot.addEventListener("blur", () => this._point(null));
      this._plot.addEventListener("keydown", (ev) => {
        const move = { ArrowLeft: -1, ArrowRight: 1 }[ev.key];
        if (move) this._step(move);
        else if (ev.key === "Escape") this._point(null);
        else return;
        ev.preventDefault();
      });

      this._table = element("div", "table");
      this._stats = element("div", "stats");

      this._runBox = element("div", "run");
      const ask = element("div", "ask");
      const label = element("span", "label");
      this._ask = element("span");
      label.append(element("span", "key"), this._ask);
      this._less = this._stepper("\u2212", -1);
      this._more = this._stepper("+", 1);
      this._length = element("span", "length");
      ask.append(label, this._less, this._length, this._more);
      this._answer = element("div", "answer");
      this._compare = element("div", "compare");
      this._runBox.append(ask, this._answer, this._compare);

      this._body.append(head, this._plot, this._table, this._stats, this._runBox);
      this._card.append(this._note, this._body);
      root.append(element("style", "", STYLE), this._card);
      this._resize = new ResizeObserver(() => {
        if (this._plot.clientWidth !== this._width) this._draw();
      });
      if (this.isConnected) this._resize.observe(this._plot);
    }

    _stepper(sign, direction) {
      const button = element("button", "step", sign);
      button.type = "button";
      button.addEventListener("click", () => {
        // by the quarter-hour up to an hour, then by the half
        const step = this._run + Math.min(0, direction) * 0.01 < 1 ? 0.25 : 0.5;
        this._run = Math.min(RUN.most, Math.max(RUN.least, this._run + direction * step));
        this._update();
      });
      return button;
    }

    /* ---- what is shown ---------------------------------------------- */

    /* Swiss tariffs follow the Swiss clock, wherever the browser is. */
    _format(options) {
      const locale = (this._hass && this._hass.locale) || {};
      const hour12 = { 12: true, 24: false }[locale.time_format];
      const zone = this._hass && this._hass.config && this._hass.config.time_zone;
      const language = languageOf(this._hass);
      const cycle = options.hour && hour12 !== undefined ? { hourCycle: hour12 ? "h12" : "h23" } : {};
      return new Intl.DateTimeFormat(language === "en" ? "en-GB" : `${language}-CH`, {
        ...options, ...cycle, ...(zone ? { timeZone: zone } : {}),
      });
    }

    _clock(ms) {
      return this._format({ hour: "2-digit", minute: "2-digit" }).format(ms);
    }

    _dayKey(ms) {
      return this._format({ year: "numeric", month: "2-digit", day: "2-digit" }).format(ms);
    }

    _day(ms) {
      if (this._dayKey(ms) === this._dayKey(Date.now())) return text(this._hass, "today");
      if (this._today.length && ms >= this._today[this._today.length - 1].end) return text(this._hass, "tomorrow");
      return this._format({ weekday: "short", day: "numeric", month: "numeric" }).format(ms);
    }

    _span(slot) {
      return `${this._clock(slot.start)}\u2013${this._clock(slot.end)}`;
    }

    _update() {
      const hass = this._hass;
      if (!hass || !this._card) return;
      const state = hass.states[this._config.entity];
      const attributes = (state && state.attributes) || {};
      this._today = readSlots(attributes.raw_today);
      this._tomorrow = this._config.show_tomorrow === false ? [] : readSlots(attributes.raw_tomorrow);
      this._slots = [...this._today, ...this._tomorrow];
      let note = "";
      if (!state) note = `${text(hass, "missing")}: ${this._config.entity || "\u2013"}`;
      else if (state.state === "unavailable") note = text(hass, "unavailable");
      else if (!Array.isArray(attributes.raw_today)) note = text(hass, "no_curve");
      else if (!this._slots.length) note = text(hass, "unavailable");
      this._note.textContent = note;
      this._note.hidden = !note;
      this._body.hidden = Boolean(note);
      this.classList.toggle("dark", Boolean(hass.themes && hass.themes.darkMode));
      if (note) return;

      this._moment = Date.now();
      this._drawHead(state, attributes);
      this._drawStats();
      this._drawRun();
      this._plot.hidden = Boolean(this._asTable);
      this._table.hidden = !this._asTable;
      if (this._asTable) this._drawTable();
      else {
        this._tableShown = false;
        this._draw();
      }
    }

    _drawHead(state, attributes) {
      const hass = this._hass;
      const device = hass.devices && hass.entities && hass.entities[this._config.entity];
      const operator = device && hass.devices[device.device_id];
      this._title.textContent =
        this._config.name || (operator && (operator.name_by_user || operator.name)) || attributes.friendly_name || this._config.entity;
      const price = Number.parseFloat(state.state);
      this._price.replaceChildren(
        Number.isFinite(price) ? priceText(hass, price) : "\u2013",
        element("small", "", text(hass, "unit"))
      );
      const parts = [];
      // tariff_level can be that of the energy product ("high") with a dynamic grid
      // tariff. A curve by the quarter-hour is a dynamic price.
      if (this._slots.some((s) => s.end - s.start < HOUR)) parts.push(text(hass, "dynamic"));
      else if (typeof attributes.tariff_level === "string") parts.push(attributes.tariff_level);
      const change = Date.parse(attributes.next_change);
      if (typeof attributes.next_price === "number" && change > this._moment) {
        const day = this._dayKey(change) === this._dayKey(this._moment) ? "" : `${this._day(change)} `;
        parts.push(`${text(hass, "next")} ${day}${this._clock(change)}: ${priceText(hass, attributes.next_price)}`);
      }
      this._level.textContent = parts.join(" \u00b7 ");
      this._level.title = this._level.textContent;
      this._price.hidden = this._level.hidden = this._config.show_price === false;
      const label = text(hass, this._asTable ? "chart" : "table");
      const icon = shape("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" });
      icon.append(shape("path", { d: ICONS[this._asTable ? "chart" : "table"] }));
      this._toggle.replaceChildren(icon);
      this._toggle.title = label;
      this._toggle.setAttribute("aria-label", label);
    }

    _drawStats() {
      const slots = this._today;
      this._stats.hidden = !slots.length || this._config.show_stats === false;
      if (this._stats.hidden) return;
      const low = slots.reduce((a, b) => (b.value < a.value ? b : a));
      const high = slots.reduce((a, b) => (b.value > a.value ? b : a));
      const mean = meanOf(slots, slots[0].start, slots[slots.length - 1].end);
      const flat = low.value === high.value;
      const stat = (key, value, slot) => {
        const node = element("div", "stat");
        node.append(
          element("div", "", text(this._hass, key)),
          element("div", "value", value === null ? "\u2013" : priceText(this._hass, value)),
          element("div", "", slot && !flat ? `${text(this._hass, "from")} ${this._clock(slot.start)}` : "\u00a0")
        );
        return node;
      };
      this._stats.replaceChildren(
        stat("lowest", low.value, low), stat("average", mean, null), stat("highest", high.value, high)
      );
    }

    _drawRun() {
      const hass = this._hass;
      this._window = null;
      this._runBox.hidden = this._config.show_window === false;
      if (this._runBox.hidden) return;
      const from = Math.ceil(this._moment / MINUTE) * MINUTE;
      const length = Math.round(this._run * HOUR);
      const ahead = this._slots.filter((s) => s.end > from);
      const best = cheapestStretch(ahead, from, length);
      const flat = ahead.every((s) => s.value === ahead[0].value);
      this._ask.textContent = text(hass, "cheapest");
      this._length.textContent = runText(this._run);
      this._less.disabled = this._run <= RUN.least;
      this._more.disabled = this._run >= RUN.most;
      this._less.setAttribute("aria-label", text(hass, "shorter"));
      this._more.setAttribute("aria-label", text(hass, "longer"));
      this._compare.textContent = "";
      if (!best) {
        this._answer.textContent = text(hass, "none");
        return;
      }
      if (flat) {
        this._answer.textContent = text(hass, "flat");
        return;
      }
      this._window = best;
      const unit = text(hass, "unit");
      // a run past midnight names both days
      const when =
        this._dayKey(best.start) === this._dayKey(best.end - 1)
          ? `${this._day(best.start)} ${this._span(best)}`
          : `${this._day(best.start)} ${this._clock(best.start)} \u2013 ${this._day(best.end)} ${this._clock(best.end)}`;
      this._answer.textContent = `${when} \u00b7 ${priceText(hass, best.value)} ${unit}`;
      const now = meanOf(ahead, from, from + length);
      if (now !== null) this._compare.textContent = `${text(hass, "at_once")}: ${priceText(hass, now)} ${unit}`;
    }

    _drawTable() {
      const hass = this._hass;
      // equal prices in a row become one line
      const rows = [];
      for (const s of this._slots) {
        const last = rows[rows.length - 1];
        const midnight = this._tomorrow.length && s.start === this._tomorrow[0].start;
        if (last && last.end === s.start && last.value === s.value && !midnight) last.end = s.end;
        else rows.push({ ...s });
      }
      const table = element("table");
      const head = element("tr");
      head.append(element("th", "", text(hass, "time")), element("th", "", `${text(hass, "price")} (${text(hass, "unit")})`));
      const top = element("thead");
      top.append(head);
      const body = element("tbody");
      for (const s of rows) {
        const row = element("tr");
        row.append(element("td", "", `${this._day(s.start)} ${this._span(s)}`), element("td", "", priceText(hass, s.value, 2)));
        body.append(row);
      }
      table.append(top, body);
      this._table.style.height = `${this._height + 34}px`; // as high as the curve with its axis
      const place = this._tableShown ? this._table.scrollTop : null;
      this._table.replaceChildren(table);
      // opened at the price of the moment, afterwards left where it was scrolled to
      const current = body.children[rows.findIndex((s) => s.end > this._moment)];
      this._table.scrollTop = place !== null ? place : current ? current.offsetTop - top.offsetHeight : 0;
      this._tableShown = true;
    }

    _draw() {
      if (!this._hass || !this._slots || !this._slots.length || this._asTable) return;
      const width = this._plot.clientWidth;
      this._width = width;
      if (!width) return;
      const hass = this._hass;
      const slots = this._slots;
      const first = slots[0].start;
      const last = slots[slots.length - 1].end;
      const values = slots.map((s) => s.value * 100);
      const low = Math.min(0, ...values);
      const high = Math.max(1, ...values);
      const step = axisStep(high - low);
      const bottom = Math.floor(low / step) * step;
      const top = Math.ceil(high / step) * step;
      const box = { left: 26, right: width - 2, top: 16, bottom: this._height };
      const x = (ms) => box.left + ((ms - first) / (last - first)) * (box.right - box.left);
      const y = (rp) => box.bottom - ((rp - bottom) / (top - bottom)) * (box.bottom - box.top);
      this._scale = { first, last, x, y, box };
      const svg = this._svg;
      svg.setAttribute("viewBox", `0 0 ${width} ${this._height + 34}`);
      svg.setAttribute("height", this._height + 34);
      const nodes = [];

      for (let rp = bottom; rp <= top; rp += step) {
        nodes.push(shape("line", { class: "grid", x1: box.left, x2: box.right, y1: y(rp), y2: y(rp) }));
        nodes.push(shape("text", { x: box.left - 6, y: y(rp) + 4, "text-anchor": "end" }, String(rp)));
      }

      // hours: as many as fit, always counted from midnight
      const hourOf = (ms) => Number(this._format({ hour: "2-digit", hourCycle: "h23" }).formatToParts(ms).find((p) => p.type === "hour").value);
      const room = (box.right - box.left) / ((last - first) / HOUR);
      const every = [1, 2, 3, 6, 12].find((n) => room * n >= 34) || 24;
      for (let t = first; t < last; t += HOUR) {
        const hour = hourOf(t);
        if (hour % every || (t > first && hourOf(t - HOUR) === hour)) continue;
        if (hour === 0 && t > first) nodes.push(shape("line", { class: "grid", x1: x(t), x2: x(t), y1: box.top, y2: box.bottom + 30 }));
        nodes.push(shape("text", { x: x(t), y: box.bottom + 14, "text-anchor": t === first ? "start" : "middle" }, String(hour).padStart(2, "0")));
      }
      const dayName = (list, key, extra) => {
        if (!list.length) return;
        const middle = (x(list[0].start) + x(list[list.length - 1].end)) / 2;
        nodes.push(shape("text", { x: middle, y: box.bottom + 29, "text-anchor": "middle" }, `${text(hass, key)}${extra}`));
      };
      dayName(this._today, "today", this._tomorrow.length || this._config.show_tomorrow === false ? "" : ` \u00b7 ${text(hass, "pending")}`);
      dayName(this._tomorrow, "tomorrow", "");

      // the curve as steps: a price holds until the next one
      const base = y(0);
      const area = (from, to, color, extra = "") => {
        let fill = "";
        let edge = "";
        let end = null;
        for (const s of slots) {
          const a = Math.max(from, s.start);
          const b = Math.min(to, s.end);
          if (b <= a) continue;
          const level = y(s.value * 100).toFixed(2);
          if (end === a) {
            fill += `V${level}H${x(b).toFixed(2)}`;
            edge += `V${level}H${x(b).toFixed(2)}`;
          } else {
            fill += `${fill ? `V${base.toFixed(2)}Z` : ""}M${x(a).toFixed(2)} ${base.toFixed(2)}V${level}H${x(b).toFixed(2)}`;
            edge += `M${x(a).toFixed(2)} ${level}H${x(b).toFixed(2)}`;
          }
          end = b;
        }
        if (!fill) return;
        nodes.push(shape("path", { class: `fill ${extra}`, d: `${fill}V${base.toFixed(2)}Z`, style: `fill: var(${color})` }));
        nodes.push(shape("path", { class: `edge ${extra}`, d: edge, style: `stroke: var(${color})` }));
      };
      const now = Math.min(last, Math.max(first, this._moment));
      area(first, now, "--curve", "past");
      if (this._window) {
        area(now, this._window.start, "--curve");
        area(this._window.end, last, "--curve");
        area(this._window.start, this._window.end, "--window");
      } else {
        area(now, last, "--curve");
      }

      if (this._moment >= first && this._moment < last) {
        const at = x(this._moment);
        const anchor = at < box.left + 30 ? "start" : at > box.right - 30 ? "end" : "middle";
        nodes.push(shape("line", { class: "marker", x1: at, x2: at, y1: box.top - 3, y2: box.bottom }));
        nodes.push(shape("text", { x: at, y: box.top - 6, "text-anchor": anchor }, text(hass, "now")));
      }
      this._cursor = shape("line", { class: "cursor", y1: box.top, y2: box.bottom, visibility: "hidden" });
      nodes.push(this._cursor);
      svg.replaceChildren(...nodes);
      this._plot.setAttribute("aria-label", `${this._title.textContent}: ${text(hass, "curve")}`);
      if (this._pointed) this._point(slots.find((s) => s.start === this._pointed.start) || null);
    }

    /* ---- reading a single price -------------------------------------- */

    _pointAt(clientX) {
      if (!this._scale) return;
      const { first, last, box } = this._scale;
      const at = clientX - this._plot.getBoundingClientRect().left;
      const ms = first + ((at - box.left) / (box.right - box.left)) * (last - first);
      this._point(this._slots.find((s) => ms >= s.start && ms < s.end) || null);
    }

    _step(move) {
      const slots = this._slots;
      const index = this._pointed
        ? slots.findIndex((s) => s.start === this._pointed.start) + move
        : slots.findIndex((s) => s.end > this._moment);
      this._point(slots[Math.min(slots.length - 1, Math.max(0, index))]);
    }

    _point(slot) {
      this._pointed = slot;
      this._tip.hidden = !slot;
      if (!this._cursor) return;
      this._cursor.setAttribute("visibility", slot ? "visible" : "hidden");
      if (!slot) return;
      const at = this._scale.x((slot.start + slot.end) / 2);
      this._cursor.setAttribute("x1", at);
      this._cursor.setAttribute("x2", at);
      this._tip.replaceChildren(
        `${this._day(slot.start)} ${this._span(slot)}`,
        element("br"),
        element("b", "", `${priceText(this._hass, slot.value, 2)} ${text(this._hass, "unit")}`)
      );
      const width = this._tip.offsetWidth;
      const beside = at + 10 + width > this._width ? at - 10 - width : at + 10;
      this._tip.style.left = `${Math.max(0, beside)}px`;
    }
  }

  /* The combined price sensors of the integration, one per entry. */
  function priceSensors(hass) {
    return Object.values((hass && hass.entities) || {})
      .filter((e) => e.platform === DOMAIN && e.translation_key === "price_current")
      .map((e) => e.entity_id)
      .sort();
  }

  if (!customElements.get(CARD)) customElements.define(CARD, SwissElectricityPriceCard);
  window.customCards = window.customCards || [];
  if (!window.customCards.some((c) => c.type === CARD)) {
    window.customCards.push({
      type: CARD,
      name: "Swiss Electricity Price Card",
      description: "The price curve of today and tomorrow with the cheapest stretch for a run",
      preview: true,
      documentationURL: "https://github.com/prusuino/ha_swiss_electricity_price#the-price-card",
    });
  }
})();
