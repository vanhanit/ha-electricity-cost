/**
 * Electricity sunburst card: live power per area, device and part.
 *
 * Shown as rings with each sum outside its parts, as a flow (sankey) from
 * the meter to the parts, and as a list. Tap a device for its history.
 *
 * The devices and how they nest come from the energy dashboard settings:
 * every device with a power sensor (stat_rate), nested under the device
 * named in its "included_in_stat", and grouped by area. The card has no
 * build step and no dependencies.
 *
 *   type: custom:electricity-sunburst-card
 *   title: Hemma
 *   source: sensor.hemma_grid_home_effekt   # the meter: its value is the whole
 *   areas: [hemma, kok, kontor]             # only devices in these areas
 *   parents: outside                        # or inside: sums in the middle
 *   chart: sunburst                         # or sankey, or none
 *   list: true                              # the list of areas and devices
 */

const VERSION = "0.9.0";
const UNTRACKED = "__untracked__";
const REST = "__rest__";
const PALETTE = [
  "#e53935", "#fb8c00", "#fdd835", "#43a047", "#00897b", "#039be5",
  "#3949ab", "#8e24aa", "#d81b60", "#6d4c41", "#7cb342", "#00acc1",
];
const TEXTS = {
  sv: {
    untracked: "Ej mätt", rest: "Övrigt i", total: "Totalt", noData: "Inga enheter med effektsensor hittades.", loading: "Läser energiinställningarna…",
    periods: { day: "Dag", week: "Vecka", month: "Månad", year: "År" },
    current: { day: "Idag", week: "Veckan", month: "Månaden", year: "Året" },
    week: "v.", energy: "Energi", cost: "Kostnad", fees: "varav fasta avgifter", avgPrice: "Snittpris", allIn: "allt inräknat",
    spot: "Spotpris exkl. moms", yours: "Din förbrukning", market: "Snitt", plain: "rakt snitt", weightedNote: "Snittet är dagarnas snittpris vägda med din förbrukning per dag, så att årstiden inte påverkar jämförelsen. Rakt snitt: alla timmar lika.", below: "under snittet", above: "över snittet",
    spotVs: "Spot mot snitt", share: "Andel", spotTip: "Din spot {yours} · snitt samma dagar {reference}",
    history: "Din spot mot snittet", compare: "Jämfört med snittet", noEnergy: "Ingen förbrukning för perioden.",
  },
  en: {
    untracked: "Untracked", rest: "Other in", total: "Total", noData: "No devices with a power sensor found.", loading: "Reading the energy settings…",
    periods: { day: "Day", week: "Week", month: "Month", year: "Year" },
    current: { day: "Today", week: "This week", month: "This month", year: "This year" },
    week: "w.", energy: "Energy", cost: "Cost", fees: "of which fixed fees", avgPrice: "Average price", allIn: "everything included",
    spot: "Spot price excl. VAT", yours: "Your consumption", market: "Average", plain: "plain average", weightedNote: "The average is each day's average price weighted by your use that day, so the season does not sway the comparison. Plain average: every hour alike.", below: "below average", above: "above average",
    spotVs: "Spot vs average", share: "Share", spotTip: "Your spot {yours} · average of the same days {reference}",
    history: "Your spot against the average", compare: "Compared with the average", noEnergy: "No consumption in the period.",
  },
};

/** Watts from a state object, or null when it has no number. */
export function watts(state) {
  if (!state) return null;
  const value = Number.parseFloat(state.state);
  if (!Number.isFinite(value)) return null;
  const unit = (state.attributes && state.attributes.unit_of_measurement) || "W";
  if (unit === "kW") return value * 1000;
  if (unit === "MW") return value * 1e6;
  return value;
}

/** The area of an entity: its own, else its device's. */
export function areaOf(hass, entityId) {
  const entry = hass.entities && hass.entities[entityId];
  if (!entry) return null;
  if (entry.area_id) return entry.area_id;
  const device = entry.device_id && hass.devices && hass.devices[entry.device_id];
  return (device && device.area_id) || null;
}

/**
 * The tree to draw. Pure, so it can be tested without a browser.
 *
 * Returns {id, name, value, children, entity, color?} nodes. The root's value
 * is the meter (or the sum of its children without one); a parent that is
 * larger than its children keeps the difference as a REST child, and the
 * root's difference is the UNTRACKED child.
 */
export function liveMeasure(hass, config) {
  return {
    key: "stat_rate",
    value: (d) => watts(hass.states[d.stat_rate]),
    source: config.source ? watts(hass.states[config.source]) : null,
    sourceEntity: config.source || null,
    floor: 1,
  };
}

/**
 * Energy and cost of a period instead of live power.
 *
 * ``kwh`` and ``costs`` are keyed by the devices' energy sensors; ``total``
 * is the site's summary from the integration's get_summary action.
 */
export function energyMeasure(kwh, costs, total, sourceEntity) {
  const spots = (total && total.devices_spot) || {};
  return {
    spot: (d) => spotSums(spots[d.stat_consumption]),
    untrackedSpot: total ? spotSums(total.untracked_spot) : null,
    rootSpot: total ? spotSums({ kwh: total.imported_kwh, average_spot_price: total.average_spot_price,
      market_spot_price_day_weighted: marketReference(total) }) : null,
    key: "stat_consumption",
    value: (d) => (kwh[d.stat_consumption] == null ? null : kwh[d.stat_consumption]),
    cost: (d) => (costs[d.stat_consumption] == null ? null : costs[d.stat_consumption]),
    source: total ? total.load_kwh : null,
    sourceCost: total ? total.energy_cost : null,
    sourceEntity: sourceEntity || null,
    floor: 0.01,
    // Statistics of a sum sensor may start later than those of its parts.
    parentsCoverParts: true,
  };
}

export function buildTree(hass, prefs, config, texts, measure = liveMeasure(hass, config)) {
  const key = measure.key;
  const devices = (prefs.device_consumption || []).filter((d) => d[key]);
  const byStat = new Map(devices.map((d) => [d.stat_consumption, d]));
  const wanted = config.areas ? new Set(config.areas) : null;
  const excluded = new Set(config.exclude || []);
  const name = (d) =>
    d.name || (hass.states[d[key]] && hass.states[d[key]].attributes.friendly_name) || d[key];

  // Top-level devices decide the area; their children follow them.
  const topOf = (d) => {
    const seen = new Set();
    let current = d;
    while (current.included_in_stat && byStat.has(current.included_in_stat) && !seen.has(current)) {
      seen.add(current);
      current = byStat.get(current.included_in_stat);
    }
    return current;
  };
  const included = devices.filter((d) => {
    if (excluded.has(d.stat_rate) || excluded.has(d.stat_consumption)) return false;
    if (!wanted) return true;
    return wanted.has(areaOf(hass, topOf(d)[key]));
  });

  const nodes = new Map();
  for (const d of included) {
    nodes.set(d.stat_consumption, {
      id: d[key],
      entity: d[key],
      name: name(d),
      value: Math.max(measure.value(d) || 0, 0),
      children: [],
      device: d,
    });
  }
  const tops = [];
  for (const node of nodes.values()) {
    const parent = node.device.included_in_stat && nodes.get(node.device.included_in_stat);
    if (parent) parent.children.push(node);
    else tops.push(node);
  }
  // "Uppvärmning fas A" inside "Uppvärmning" is shown as "Fas A".
  for (const node of nodes.values()) {
    const parent = node.device.included_in_stat && nodes.get(node.device.included_in_stat);
    if (parent && node.name.toLowerCase().startsWith(`${parent.name.toLowerCase()} `)) {
      const short = node.name.slice(parent.name.length + 1).trim();
      if (short) node.label = short.charAt(0).toUpperCase() + short.slice(1);
    }
  }

  if (measure.parentsCoverParts) {
    const cover = (node) => {
      node.children.forEach(cover);
      node.value = Math.max(node.value, node.children.reduce((sum, c) => sum + c.value, 0));
    };
    tops.forEach(cover);
  }

  let level = tops;
  if (config.group_by_area !== false) {
    const groups = new Map();
    for (const node of tops) {
      const areaId = areaOf(hass, node.entity) || "";
      if (!groups.has(areaId)) {
        const area = hass.areas && hass.areas[areaId];
        groups.set(areaId, { id: `area:${areaId}`, name: area ? area.name : "–", value: 0, children: [] });
      }
      groups.get(areaId).children.push(node);
    }
    level = [...groups.values()];
    for (const group of level) group.value = group.children.reduce((sum, c) => sum + c.value, 0);
  }

  const measured = level.reduce((sum, n) => sum + n.value, 0);
  const meter = measure.source;
  const floor = measure.floor;
  const root = {
    id: "root",
    entity: measure.sourceEntity,
    name: (measure.key === "stat_rate" && config.title) || texts.total,
    value: meter == null ? measured : Math.max(meter, 0),
    children: level,
  };
  if (meter != null && meter - measured > Math.max(floor, meter * 0.005)) {
    root.children = [...level, { id: UNTRACKED, name: texts.untracked, value: meter - measured, children: [], untracked: true }];
  }

  // Parents with their own meter keep what their parts do not explain.
  const addRest = (node) => {
    if (!node.children.length) return;
    node.children.forEach(addRest);
    if (!node.device) return;
    const parts = node.children.reduce((sum, c) => sum + c.value, 0);
    const rest = node.value - parts;
    if (rest > Math.max(floor, node.value * 0.01)) {
      node.children.push({ id: `${node.id}:rest`, name: `${texts.rest} ${node.name}`, value: rest, children: [], rest: true });
    }
  };
  root.children.forEach(addRest);
  if (measure.cost) addCosts(root, measure);
  if (measure.spot) addSpots(root, measure);

  const minimum = config.min_watts == null ? floor : config.min_watts;
  const prune = (node) => {
    node.children = node.children.filter((c) => c.value >= minimum).map(prune);
    node.children.sort((a, b) => (a.untracked ? 1 : b.untracked ? -1 : b.value - a.value));
    return node;
  };
  return prune(root);
}

/**
 * Spreads money over the tree: a device's own cost, else the sum of its
 * parts; an area the sum of its devices; what is left of the site's cost
 * goes to the untracked part.
 */
function addCosts(root, measure) {
  const sum = (nodes) => nodes.reduce((total, n) => total + (n.cost || 0), 0);
  const visit = (node) => {
    const parts = node.children.filter((c) => !c.rest);
    parts.forEach(visit);
    const partsCost = sum(parts);
    const own = node.device ? measure.cost(node.device) : null;
    node.cost = own != null && own >= partsCost ? own : partsCost;
    const rest = node.children.find((c) => c.rest);
    if (rest) rest.cost = Math.max(node.cost - partsCost, 0);
  };
  const known = root.children.filter((c) => !c.untracked);
  known.forEach(visit);
  root.cost = measure.sourceCost == null ? sum(known) : measure.sourceCost;
  const untracked = root.children.find((c) => c.untracked);
  if (untracked) untracked.cost = Math.max(root.cost - sum(known), 0);
}

/** A consumer's spot comparison from get_summary as sums that add up. */
export function spotSums(entry) {
  if (!entry || !(entry.kwh > 0) || entry.average_spot_price == null || entry.market_spot_price_day_weighted == null) return null;
  return { kwh: entry.kwh, spot: entry.kwh * entry.average_spot_price, reference: entry.kwh * entry.market_spot_price_day_weighted };
}

/** Your spot price and its yardstick from sums: { yours, reference, diff % }. */
export function spotOf(sums) {
  if (!sums || !(sums.kwh > 0) || !sums.reference) return null;
  const yours = sums.spot / sums.kwh;
  const reference = sums.reference / sums.kwh;
  return { yours, reference, diff: ((yours - reference) / Math.abs(reference)) * 100 };
}

/**
 * Spreads the spot comparison over the tree: a device's own, else the sum
 * of its parts; the rest of a device is its own minus its parts; an area
 * the sum of its devices.
 */
function addSpots(root, measure) {
  const add = (nodes) => {
    const known = nodes.map((n) => n.spot).filter(Boolean);
    if (!known.length) return null;
    return known.reduce((a, b) => ({ kwh: a.kwh + b.kwh, spot: a.spot + b.spot, reference: a.reference + b.reference }));
  };
  const visit = (node) => {
    const parts = node.children.filter((c) => !c.rest);
    parts.forEach(visit);
    const fromParts = add(parts);
    const own = node.device ? measure.spot(node.device) : null;
    node.spot = own || fromParts;
    const rest = node.children.find((c) => c.rest);
    if (rest && own && fromParts && own.kwh > fromParts.kwh) {
      rest.spot = { kwh: own.kwh - fromParts.kwh, spot: own.spot - fromParts.spot, reference: own.reference - fromParts.reference };
    }
  };
  root.children.filter((c) => !c.untracked).forEach(visit);
  const untracked = root.children.find((c) => c.untracked);
  if (untracked) untracked.spot = measure.untrackedSpot;
  root.spot = measure.rootSpot;
}

const pad = (n) => String(n).padStart(2, "0");
/** A local date as YYYY-MM-DD. */
export function isoDate(day) {
  return `${day.getFullYear()}-${pad(day.getMonth() + 1)}-${pad(day.getDate())}`;
}

/**
 * The day, week (Monday first), month or year around ``now``, moved
 * ``offset`` whole periods back (negative) or forward. End is exclusive.
 */
export function periodRange(now, period, offset = 0) {
  const d = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  let start;
  let end;
  if (period === "day") {
    start = new Date(d.getFullYear(), d.getMonth(), d.getDate() + offset);
    end = new Date(start.getFullYear(), start.getMonth(), start.getDate() + 1);
  } else if (period === "week") {
    const monday = d.getDate() - ((d.getDay() + 6) % 7);
    start = new Date(d.getFullYear(), d.getMonth(), monday + 7 * offset);
    end = new Date(start.getFullYear(), start.getMonth(), start.getDate() + 7);
  } else if (period === "month") {
    start = new Date(d.getFullYear(), d.getMonth() + offset, 1);
    end = new Date(start.getFullYear(), start.getMonth() + 1, 1);
  } else {
    start = new Date(d.getFullYear() + offset, 0, 1);
    end = new Date(start.getFullYear() + 1, 0, 1);
  }
  return { start, end };
}

/** The finer steps a period is split into, for the history bars. */
export const STEP = { day: "hour", week: "day", month: "day", year: "month" };

/** ISO week number of a date. */
export function isoWeek(day) {
  const t = new Date(Date.UTC(day.getFullYear(), day.getMonth(), day.getDate()));
  t.setUTCDate(t.getUTCDate() + 4 - (t.getUTCDay() || 7));
  const yearStart = new Date(Date.UTC(t.getUTCFullYear(), 0, 1));
  return Math.ceil(((t - yearStart) / 86400000 + 1) / 7);
}

/** Total change of each statistic from a statistics_during_period answer. */
export function sumChanges(result) {
  const totals = {};
  for (const [id, rows] of Object.entries(result || {})) {
    totals[id] = rows.reduce((sum, row) => sum + (Number.isFinite(row.change) ? row.change : 0), 0);
  }
  return totals;
}

/**
 * The average to compare your spot price with: each day's average weighted
 * by your use that day (the season left out), else the plain average.
 */
export function marketReference(summary) {
  if (!summary) return null;
  return summary.market_spot_price_day_weighted != null ? summary.market_spot_price_day_weighted : summary.market_spot_price;
}

/** How far the consumption-weighted spot price is from the period's average, in %. */
export function spotDifference(summary) {
  const reference = marketReference(summary);
  if (!summary || summary.average_spot_price == null || !reference) return null;
  return ((summary.average_spot_price - reference) / Math.abs(reference)) * 100;
}

/** Gives every node a colour: one per area, kept by everything inside it. */
export function colorize(root) {
  root.children.forEach((child, index) => {
    const color = child.untracked ? null : PALETTE[index % PALETTE.length];
    const paint = (node, depth) => {
      node.color = color;
      node.depth = depth;
      node.children.forEach((c) => paint(c, depth + 1));
    };
    paint(child, 1);
  });
  root.depth = 0;
  return root;
}

function depthOf(node) {
  return node.children.length ? 1 + Math.max(...node.children.map(depthOf)) : 0;
}

/** Polar arcs for every node below the root, with start and end angles. */
export function layout(root, parentsOutside) {
  const levels = Math.max(depthOf(root), 1);
  const arcs = [];
  const place = (node, start, span, level) => {
    const total = Math.max(node.value, node.children.reduce((sum, c) => sum + c.value, 0), 1e-9);
    let angle = start;
    node.children.forEach((child) => {
      const childSpan = (span * child.value) / total;
      const ring = parentsOutside ? level : levels - 1 - level;
      arcs.push({ node: child, start: angle, end: angle + childSpan, ring, level, color: child.color });
      place(child, angle, childSpan, level + 1);
      angle += childSpan;
    });
  };
  place(root, 0, Math.PI * 2, 0);
  return { arcs, levels };
}

/**
 * A left-to-right flow from the whole to its parts.
 *
 * Every node gets a bar whose height follows its power and a slot tall
 * enough for its label; links leave the parent's bar stacked in order.
 */
export function sankeyLayout(root, options = {}) {
  const width = options.width || 400;
  const labelWidth = options.labelWidth || 112;
  const barWidth = 8;
  const slot = options.minSlot || 30;
  const gap = 4;
  const levels = Math.max(depthOf(root), 1);
  const leaves = (node) => (node.children.length ? node.children.reduce((n, c) => n + leaves(c), 0) : 1);
  const scale = (Math.max(leaves(root), 4) * (slot + gap) * 0.9) / Math.max(root.value, 1e-9);
  const step = (width - labelWidth - barWidth) / levels;
  const bars = [];
  const links = [];
  const height = (node) => Math.max(node.value * scale, 2);
  const need = (node) => {
    const own = Math.max(height(node), slot);
    if (!node.children.length) return own;
    const kids = node.children.reduce((sum, c) => sum + need(c), 0) + gap * (node.children.length - 1);
    return Math.max(own, kids);
  };
  const place = (node, depth, top) => {
    const bar = { node, x: depth * step, y: top, w: barWidth, h: height(node), slot: need(node), depth, color: node.color };
    bars.push(bar);
    let childTop = top;
    let linkTop = top;
    for (const child of node.children) {
      const childBar = place(child, depth + 1, childTop);
      const thickness = Math.min(childBar.h, Math.max(bar.y + bar.h - linkTop, 0)) || childBar.h;
      links.push({ from: bar, to: childBar, y0: linkTop, y1: childBar.y, thickness, color: child.color });
      linkTop += thickness;
      childTop += childBar.slot + gap;
    }
    return bar;
  };
  place(root, 0, 0);
  const total = Math.max(...bars.map((b) => b.y + Math.max(b.slot, b.h)));
  return { bars, links, width, height: total, step, labelWidth, barWidth };
}

function polar(cx, cy, radius, angle) {
  return [cx + radius * Math.sin(angle), cy - radius * Math.cos(angle)];
}

function arcPath(cx, cy, inner, outer, start, end) {
  if (end - start >= Math.PI * 2 - 1e-6) {
    // A full ring: two half arcs each way.
    const [ox1, oy1] = polar(cx, cy, outer, 0);
    const [ox2, oy2] = polar(cx, cy, outer, Math.PI);
    const [ix1, iy1] = polar(cx, cy, inner, 0);
    const [ix2, iy2] = polar(cx, cy, inner, Math.PI);
    return `M${ox1},${oy1}A${outer},${outer} 0 1 1 ${ox2},${oy2}A${outer},${outer} 0 1 1 ${ox1},${oy1}Z` +
      `M${ix1},${iy1}A${inner},${inner} 0 1 0 ${ix2},${iy2}A${inner},${inner} 0 1 0 ${ix1},${iy1}Z`;
  }
  const large = end - start > Math.PI ? 1 : 0;
  const [x1, y1] = polar(cx, cy, outer, start);
  const [x2, y2] = polar(cx, cy, outer, end);
  const [x3, y3] = polar(cx, cy, inner, end);
  const [x4, y4] = polar(cx, cy, inner, start);
  return `M${x1},${y1}A${outer},${outer} 0 ${large} 1 ${x2},${y2}L${x3},${y3}A${inner},${inner} 0 ${large} 0 ${x4},${y4}Z`;
}

/** The colour of a node: the area's colour, lighter for each level inside. */
function shade(color, depth, rest) {
  if (!color) return "var(--disabled-color, #9e9e9e)";
  const mix = Math.min(Math.max(depth - 1, 0) * 0.22, 0.66) + (rest ? 0.15 : 0);
  if (mix <= 0) return color;
  return `color-mix(in srgb, ${color} ${Math.round((1 - mix) * 100)}%, var(--card-background-color, #fff))`;
}

function formatWatts(value, locale) {
  const fmt = (v, digits) => v.toLocaleString(locale, { maximumFractionDigits: digits, minimumFractionDigits: digits });
  return value >= 1000 ? `${fmt(value / 1000, 2)} kW` : `${fmt(Math.round(value), 0)} W`;
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

function clip(text, length) {
  return text.length > length ? `${text.slice(0, Math.max(length - 1, 1))}…` : text;
}

function formatKwh(value, locale) {
  const digits = value >= 100 ? 0 : value >= 10 ? 1 : 2;
  return `${value.toLocaleString(locale, { maximumFractionDigits: digits, minimumFractionDigits: digits })} kWh`;
}

function formatMoney(value, locale, currency) {
  return value.toLocaleString(locale, { style: "currency", currency: currency || "EUR", maximumFractionDigits: 2, minimumFractionDigits: 2 });
}

/** A price per kWh: cents for euros, else the currency itself. */
function formatPrice(value, locale, currency) {
  if (!currency || currency === "EUR") {
    return `${(value * 100).toLocaleString(locale, { maximumFractionDigits: 1, minimumFractionDigits: 1 })} c/kWh`;
  }
  return `${value.toLocaleString(locale, { maximumFractionDigits: 3 })} ${currency}/kWh`;
}

const PERIODS = ["day", "week", "month", "year"];
const REFRESH_MS = 5 * 60 * 1000;

class ElectricitySunburstCard extends HTMLElement {
  setConfig(config) {
    if (config.areas && !Array.isArray(config.areas)) throw new Error("areas must be a list of area ids");
    if (config.parents && !["outside", "inside"].includes(config.parents)) throw new Error("parents must be outside or inside");
    if (config.chart && !["sunburst", "sankey", "both", "none"].includes(config.chart)) throw new Error("chart must be sunburst, sankey, both or none");
    if (config.mode && !["live", "energy"].includes(config.mode)) throw new Error("mode must be live or energy");
    if (config.mode === "energy" && !config.site && !config.config_entry) throw new Error("energy mode needs site: an entity of the Electricity Cost site");
    if (config.period && !PERIODS.includes(config.period)) throw new Error("period must be day, week, month or year");
    this._config = { parents: "outside", group_by_area: true, chart: "sunburst", list: true, mode: "live", ...config };
    this._energy = this._config.mode === "energy";
    this._period = this._period || this._config.period || "month";
    this._offset = this._offset || 0;
    this._signature = null;
    this._collapsed = this._collapsed || new Set();
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    this._render();
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._prefs && !this._loading) this._loadPrefs();
    if (this._energy) {
      // Energy of a period changes slowly: fetch it, not every state change.
      if (this._prefs && !this._fetching && (!this._data || Date.now() - this._fetchedAt > REFRESH_MS)) this._loadPeriod();
      return;
    }
    const signature = this._watched().map((id) => hass.states[id] && hass.states[id].state).join("|");
    if (signature !== this._signature) {
      this._signature = signature;
      this._render();
    }
  }

  get hass() {
    return this._hass;
  }

  async _loadPrefs() {
    this._loading = true;
    try {
      this._prefs = await this._hass.callWS({ type: "energy/get_prefs" });
      this._error = null;
    } catch (err) {
      this._error = (err && err.message) || String(err);
    }
    this._loading = false;
    this._signature = null;
    if (this._energy && this._prefs) this._loadPeriod();
    else this._render();
    // Pick up changes to the energy settings now and then.
    clearTimeout(this._reload);
    this._reload = setTimeout(() => { this._prefs = null; }, 10 * 60 * 1000);
  }

  async _entryId() {
    if (this._config.config_entry) return this._config.config_entry;
    if (!this._entry) {
      const entry = await this._hass.callWS({ type: "config/entity_registry/get", entity_id: this._config.site });
      this._entry = entry.config_entry_id;
    }
    return this._entry;
  }

  async _summary(entryId, range, step) {
    const answer = await this._hass.callWS({
      type: "call_service",
      domain: "electricity_cost",
      service: "get_summary",
      service_data: { config_entry_id: entryId, start: isoDate(range.start), end: isoDate(range.end), period: step },
      return_response: true,
    });
    return answer.response;
  }

  /** Summary, device energy and the comparison for the chosen period. */
  async _loadPeriod() {
    this._fetching = true;
    const period = this._period;
    const offset = this._offset;
    const ask = `${period}:${offset}`;
    this._render();
    try {
      const entryId = await this._entryId();
      const range = periodRange(new Date(), period, offset);
      const ids = (this._prefs.device_consumption || []).map((d) => d.stat_consumption).filter(Boolean);
      const [summary, stats] = await Promise.all([
        this._summary(entryId, range, STEP[period]),
        ids.length ? this._hass.callWS({
          type: "recorder/statistics_during_period",
          start_time: range.start.toISOString(),
          end_time: range.end.toISOString(),
          statistic_ids: ids,
          period: period === "year" ? "month" : period === "day" ? "hour" : "day",
          types: ["change"],
          units: { energy: "kWh" },
        }) : {},
      ]);
      if (this._config.compare !== false && (!this._compare || Date.now() - this._comparedAt > REFRESH_MS)) {
        const now = new Date();
        const rows = await Promise.all(PERIODS.map((p) => this._summary(entryId, periodRange(now, p), "year")));
        this._compare = PERIODS.map((p, i) => ({ period: p, total: rows[i].total }));
        this._comparedAt = Date.now();
      }
      if (ask === `${this._period}:${this._offset}`) {
        this._data = { summary, kwh: sumChanges(stats), range };
        this._fetchedAt = Date.now();
        this._error = null;
      }
    } catch (err) {
      this._error = (err && err.message) || String(err);
      this._fetchedAt = Date.now();
    }
    this._fetching = false;
    if (ask !== `${this._period}:${this._offset}`) this._loadPeriod();
    else this._render();
  }

  _watched() {
    const ids = [];
    if (this._config && this._config.source) ids.push(this._config.source);
    for (const d of (this._prefs && this._prefs.device_consumption) || []) if (d.stat_rate) ids.push(d.stat_rate);
    return ids;
  }

  _texts() {
    const language = (this._hass && ((this._hass.locale && this._hass.locale.language) || this._hass.language)) || "en";
    return TEXTS[language.split("-")[0]] || TEXTS.en;
  }

  _currency() {
    return (this._hass && this._hass.config && this._hass.config.currency) || "EUR";
  }

  /** Power or energy, and money when there is a cost. */
  _amount(node, locale, withCost = false) {
    if (!this._energy) return formatWatts(node.value, locale);
    const energy = formatKwh(node.value, locale);
    return withCost && node.cost != null ? `${energy} · ${formatMoney(node.cost, locale, this._currency())}` : energy;
  }

  _render() {
    if (!this.shadowRoot || !this._config) return;
    const texts = this._texts();
    const locale = (this._hass && this._hass.locale && this._hass.locale.language) || undefined;
    const title = this._config.title ? `<h1 class="card-header">${escapeHtml(this._config.title)}</h1>` : "";
    let body;
    if (this._error && !(this._energy && this._data)) body = `<div class="note">${escapeHtml(this._error)}</div>`;
    else if (!this._hass || !this._prefs) body = `<div class="note">${escapeHtml(texts.loading)}</div>`;
    else if (this._energy) body = this._energyBody(texts, locale);
    else body = this._body(texts, locale);
    this.shadowRoot.innerHTML = `<style>${STYLE}</style><ha-card><div class="frame">${title}${body}</div></ha-card>`;
    this._bind(locale);
  }

  _body(texts, locale, measure) {
    const root = colorize(buildTree(this._hass, this._prefs, this._config, texts, measure));
    this._root = root;
    this._nodes = [];
    if (!root.children.length) return `<div class="note">${escapeHtml(this._energy ? texts.noEnergy : texts.noData)}</div>`;
    const chart = this._config.chart;
    const list = this._config.list === false ? "" : this._list(root, locale);
    const sunburst = chart === "sunburst" || chart === "both" ? this._sunburst(root, locale) : "";
    const sankey = chart === "sankey" || chart === "both" ? this._sankey(root, locale) : "";
    if (chart === "both") return `<div class="duo"><div>${sunburst}${list}</div><div>${sankey}${this._extra || ""}</div></div>`;
    return sunburst + sankey + list + (this._extra || "");
  }

  _periodLabel(range, locale, texts) {
    const start = range.start;
    if (this._period === "day") return start.toLocaleDateString(locale, { weekday: "short", day: "numeric", month: "short", year: "numeric" });
    if (this._period === "week") {
      const last = new Date(range.end.getFullYear(), range.end.getMonth(), range.end.getDate() - 1);
      const fmt = { day: "numeric", month: "short" };
      return `${texts.week} ${isoWeek(start)} · ${start.toLocaleDateString(locale, fmt)} – ${last.toLocaleDateString(locale, fmt)}`;
    }
    if (this._period === "month") return start.toLocaleDateString(locale, { month: "long", year: "numeric" });
    return String(start.getFullYear());
  }

  _energyBody(texts, locale) {
    const currency = this._currency();
    const range = periodRange(new Date(), this._period, this._offset);
    const tabs = PERIODS.map((p) =>
      `<button class="tab${p === this._period ? " on" : ""}" data-period="${p}">${escapeHtml(texts.periods[p])}</button>`).join("");
    const nav = `<div class="nav"><button class="step" data-step="-1" aria-label="‹"><ha-icon icon="mdi:chevron-left"></ha-icon></button>` +
      `<span class="when">${escapeHtml(this._periodLabel(range, locale, texts))}</span>` +
      `<button class="step" data-step="1" aria-label="›"${this._offset >= 0 ? " disabled" : ""}><ha-icon icon="mdi:chevron-right"></ha-icon></button></div>`;
    const head = `<div class="controls"><div class="tabs">${tabs}</div>${nav}</div>`;
    const data = this._data;
    const busy = this._fetching ? " busy" : "";
    if (!data) return `${head}<div class="note">${escapeHtml(texts.loading)}</div>`;
    const total = data.summary.total;
    const measure = energyMeasure(data.kwh, total.devices_cost || {}, total, this._config.site);

    // The money and the spot price of the period.
    const diff = spotDifference(total);
    const cls = diff == null ? "" : diff <= 0 ? "good" : "bad";
    const tiles = `<div class="tiles">` +
      `<div class="tile"><span class="k">${escapeHtml(texts.energy)}</span><span class="v">${escapeHtml(formatKwh(total.load_kwh || 0, locale))}</span></div>` +
      `<div class="tile"><span class="k">${escapeHtml(texts.cost)}</span><span class="v">${escapeHtml(formatMoney(total.net_cost || 0, locale, currency))}</span>` +
      `<span class="s">${escapeHtml(texts.fees)} ${escapeHtml(formatMoney(total.fixed_cost || 0, locale, currency))}</span></div>` +
      `<div class="tile"><span class="k">${escapeHtml(texts.avgPrice)}</span><span class="v">${total.average_price == null ? "–" : escapeHtml(formatPrice(total.average_price, locale, currency))}</span>` +
      `<span class="s">${escapeHtml(texts.allIn)}</span></div>` +
      `<div class="tile ${cls}"><span class="k">${escapeHtml(texts.spot)}</span>` +
      `<span class="v">${total.average_spot_price == null ? "–" : escapeHtml(formatPrice(total.average_spot_price, locale, currency))}</span>` +
      `<span class="s">${marketReference(total) == null ? "" : `${escapeHtml(texts.market)} ${escapeHtml(formatPrice(marketReference(total), locale, currency))}`}` +
      `${diff == null ? "" : ` · <b>${diff > 0 ? "+" : "−"}${Math.abs(diff).toFixed(0)} %</b>`}</span></div></div>`;

    this._extra = this._history(data.summary.rows || [], locale, texts) + this._comparison(locale, texts);
    return `${head}<div class="period${busy}">${tiles}${this._body(texts, locale, measure)}</div>`;
  }

  /** One bar per hour, day or month: how far your spot was from the average. */
  _history(rows, locale, texts) {
    const points = rows.map((row) => ({ row, diff: spotDifference(row) })).filter((p) => p.diff != null);
    if (points.length < 2) return "";
    const width = 400;
    const height = 90;
    const mid = height / 2;
    const top = Math.max(...points.map((p) => Math.abs(p.diff)), 10);
    const slot = width / points.length;
    const bars = points.map((p, i) => {
      const h = (Math.min(Math.abs(p.diff), top) / top) * (mid - 4);
      const y = p.diff > 0 ? mid - h : mid;
      const when = new Date(p.row.start).toLocaleString(locale, this._period === "year" ? { month: "short" } : this._period === "day" ? { hour: "2-digit", minute: "2-digit" } : { weekday: "short", day: "numeric" });
      const tip = `${when}: ${p.diff > 0 ? "+" : "−"}${Math.abs(p.diff).toFixed(0)} % · ${formatPrice(p.row.average_spot_price, locale, this._currency())} / ${formatPrice(marketReference(p.row), locale, this._currency())}`;
      return `<rect x="${i * slot + slot * 0.15}" y="${y}" width="${Math.max(slot * 0.7, 1)}" height="${Math.max(h, 0.5)}" rx="1" class="${p.diff > 0 ? "bad" : "good"}"><title>${escapeHtml(tip)}</title></rect>`;
    }).join("");
    return `<div class="section"><div class="section-head">${escapeHtml(texts.history)}<span class="hint">± ${top.toFixed(0)} %</span></div>` +
      `<svg class="history" viewBox="0 0 ${width} ${height}" preserveAspectRatio="none"><line x1="0" x2="${width}" y1="${mid}" y2="${mid}" class="axis"></line>${bars}</svg></div>`;
  }

  /** Your spot price and the average of today, this week, month and year. */
  _comparison(locale, texts) {
    if (this._config.compare === false || !this._compare) return "";
    const currency = this._currency();
    const rows = this._compare.map(({ period, total }) => {
      const diff = spotDifference(total);
      const yours = total.average_spot_price == null ? "–" : formatPrice(total.average_spot_price, locale, currency);
      const reference = marketReference(total);
      const market = reference == null ? "–" : formatPrice(reference, locale, currency);
      const plain = total.market_spot_price == null ? "" : formatPrice(total.market_spot_price, locale, currency);
      const badge = diff == null ? "" : `<span class="badge ${diff <= 0 ? "good" : "bad"}">${diff > 0 ? "+" : "−"}${Math.abs(diff).toFixed(0)} %</span>`;
      return `<div class="crow"><span>${escapeHtml(texts.current[period])}</span><span class="num">${escapeHtml(yours)}</span><span class="num muted">${escapeHtml(market)}</span><span class="num faint">${escapeHtml(plain)}</span>${badge}</div>`;
    }).join("");
    return `<div class="section"><div class="section-head">${escapeHtml(texts.compare)}</div>` +
      `<div class="crow head"><span></span><span class="num">${escapeHtml(texts.yours)}</span><span class="num">${escapeHtml(texts.market)}</span><span class="num">${escapeHtml(texts.plain)}</span><span></span></div>${rows}` +
      `<div class="footnote">${escapeHtml(texts.weightedNote)}</div></div>`;
  }

  /** An index for a node, used by the click and hover handlers. */
  _ref(node) {
    this._nodes.push(node);
    return this._nodes.length - 1;
  }

  _sunburst(root, locale) {
    const { arcs, levels } = layout(root, this._config.parents !== "inside");
    const size = 300;
    const c = size / 2;
    const hole = 46;
    const outer = c - 4;
    const thickness = (outer - hole) / levels;
    const paths = arcs.map((arc) => {
      const ringOuter = outer - arc.ring * thickness;
      const ringInner = ringOuter - thickness + 1.5;
      const fill = shade(arc.color, arc.node.depth, arc.node.rest);
      const d = arcPath(c, c, ringInner, ringOuter, arc.start, arc.end);
      let label = "";
      const mid = (arc.start + arc.end) / 2;
      const radius = (ringInner + ringOuter) / 2;
      const room = (arc.end - arc.start) * radius;
      if (room > 30 && thickness > 16) {
        // Along the ring, turned so that it never reads upside down.
        const [x, y] = polar(c, c, radius, mid);
        let turn = (mid * 180) / Math.PI;
        if (turn > 90 && turn < 270) turn -= 180;
        const fits = Math.max(Math.floor(room / 5), 0);
        const named = fits >= 4;
        label = `<g transform="translate(${x} ${y}) rotate(${turn})">` +
          (named ? `<text y="-2" class="name">${escapeHtml(clip(arc.node.label || arc.node.name, fits))}</text>` : "") +
          `<text y="${named ? 8 : 3}" class="value">${escapeHtml(this._amount(arc.node, locale))}</text></g>`;
      }
      return `<g class="hit" data-node="${this._ref(arc.node)}"><path d="${d}" fill="${fill}"></path>${label}</g>`;
    }).join("");
    const money = this._energy && root.cost != null
      ? `<text x="${c}" y="${c + 30}" class="center-cost" id="center-cost">${escapeHtml(formatMoney(root.cost, locale, this._currency()))}</text>` : "";
    const center = `<text x="${c}" y="${c - (money ? 12 : 6)}" class="center-name" id="center-name">${escapeHtml(root.name)}</text>` +
      `<text x="${c}" y="${c + (money ? 8 : 14)}" class="center-value" id="center-value">${escapeHtml(this._amount(root, locale))}</text>${money}`;
    return `<div class="chart"><svg class="sunburst" viewBox="0 0 ${size} ${size}" role="img">${paths}<g>${center}</g></svg></div>`;
  }

  _sankey(root, locale) {
    const plan = sankeyLayout(root, { width: 400 });
    const links = plan.links.map((link) => {
      const x0 = link.from.x + link.from.w;
      const x1 = link.to.x;
      const mx = (x0 + x1) / 2;
      const t = link.thickness;
      const d = `M${x0},${link.y0}C${mx},${link.y0} ${mx},${link.y1} ${x1},${link.y1}` +
        `L${x1},${link.y1 + t}C${mx},${link.y1 + t} ${mx},${link.y0 + t} ${x0},${link.y0 + t}Z`;
      return `<path class="link" d="${d}" fill="${shade(link.color, link.to.node.depth, link.to.node.rest)}"></path>`;
    }).join("");
    const bars = plan.bars.map((bar) => {
      const node = bar.node;
      const fill = bar.depth === 0 ? "var(--primary-text-color)" : shade(bar.color, node.depth, node.rest);
      const tx = bar.x + bar.w + 5;
      const room = bar.depth === Math.max(...plan.bars.map((b) => b.depth)) ? plan.labelWidth : plan.step - 8;
      const chars = Math.max(Math.floor(room / 6.2), 4);
      const cy = bar.y + Math.max(Math.min(bar.h, bar.slot), 26) / 2;
      return `<g class="hit" data-node="${this._ref(node)}">` +
        `<rect x="${bar.x}" y="${bar.y}" width="${bar.w}" height="${bar.h}" rx="2" fill="${fill}"></rect>` +
        `<rect x="${bar.x}" y="${bar.y}" width="${room + bar.w}" height="${Math.max(bar.h, 26)}" fill="transparent"></rect>` +
        `<text x="${tx}" y="${cy - 2}" class="s-name">${escapeHtml(clip(node.label || node.name, chars))}</text>` +
        `<text x="${tx}" y="${cy + 11}" class="s-value">${escapeHtml(clip(this._amount(node, locale, true), Math.max(chars + 4, 12)))}</text></g>`;
    }).join("");
    return `<div class="chart"><svg class="sankey" viewBox="-2 -2 ${plan.width + 4} ${plan.height + 4}" role="img">${links}${bars}</svg></div>`;
  }

  _list(root, locale) {
    const texts = this._texts();
    const rows = [];
    const share = (value) => (root.value > 0 ? (value / root.value) * 100 : 0);
    const money = this._energy;
    const add = (node, depth, hidden) => {
      const index = this._ref(node);
      const open = !this._collapsed.has(node.id);
      const toggle = node.children.length ? `<ha-icon class="chevron${open ? " open" : ""}" icon="mdi:chevron-right"></ha-icon>` : `<span class="chevron"></span>`;
      const color = shade(node.color, node.depth, node.rest);
      const pct = share(node.value);
      const cost = money ? `<span class="cost">${node.cost == null ? "" : escapeHtml(formatMoney(node.cost, locale, this._currency()))}</span>` : "";
      let spot = "";
      if (money) {
        const own = spotOf(node.spot);
        if (own) {
          const price = (v) => formatPrice(v, locale, this._currency());
          const tip = texts.spotTip.replace("{yours}", price(own.yours)).replace("{reference}", price(own.reference));
          const sign = own.diff > 0.5 ? "+" : own.diff < -0.5 ? "−" : "±";
          spot = `<span class="spotc ${own.diff <= 0 ? "good" : "bad"}" title="${escapeHtml(tip)}">` +
            `<span class="p">${escapeHtml(price(own.yours).replace("/kWh", ""))}</span><b>${sign}${Math.abs(own.diff).toFixed(0)} %</b></span>`;
        } else {
          spot = `<span class="spotc"></span>`;
        }
      }
      rows.push(
        `<div class="row depth-${Math.min(depth, 3)}${money ? " money" : ""}${hidden ? " hidden" : ""}${node.entity || node.untracked || node.children.length ? " clickable" : ""}" data-node="${index}">` +
        `${toggle}<span class="dot" style="background:${color}"></span>` +
        `<span class="label">${escapeHtml(node.label || node.name)}</span>` +
        `<span class="amount">${escapeHtml(this._amount(node, locale))}</span>${cost}${spot}` +
        `<span class="pct">${pct < 1 && pct > 0 ? "<1" : Math.round(pct)} %</span>` +
        `<span class="track"><span class="fill" style="width:${Math.min(pct, 100)}%;background:${color}"></span></span></div>`,
      );
      node.children.forEach((child) => add(child, depth + 1, hidden || !open));
    };
    root.children.forEach((child) => add(child, 0, false));
    if (money) {
      rows.unshift(`<div class="row money head"><span></span><span></span><span class="label"></span>` +
        `<span class="amount">${escapeHtml(texts.energy)}</span><span class="cost">${escapeHtml(texts.cost)}</span>` +
        `<span class="spotc"><span class="long">${escapeHtml(texts.spotVs)}</span><span class="short">Spot</span></span><span class="pct">${escapeHtml(texts.share)}</span></div>`);
    }
    const total = this._config.chart === "sunburst" || this._config.chart === "both" ? "" :
      `<div class="total"><span>${escapeHtml(root.name)}</span><span>${escapeHtml(this._amount(root, locale, true))}</span></div>`;
    return `${total}<div class="list">${rows.join("")}</div>`;
  }

  _openMoreInfo(entityId) {
    if (!entityId) return;
    this.dispatchEvent(new CustomEvent("hass-more-info", { bubbles: true, composed: true, detail: { entityId } }));
  }

  _bind(locale) {
    this.shadowRoot.querySelectorAll("[data-period]").forEach((element) => {
      element.addEventListener("click", () => {
        if (element.dataset.period === this._period) return;
        this._period = element.dataset.period;
        this._offset = 0;
        this._loadPeriod();
      });
    });
    this.shadowRoot.querySelectorAll("[data-step]").forEach((element) => {
      element.addEventListener("click", () => {
        this._offset = Math.min(this._offset + Number(element.dataset.step), 0);
        this._loadPeriod();
      });
    });
    if (!this._nodes) return;
    const name = this.shadowRoot.getElementById("center-name");
    const value = this.shadowRoot.getElementById("center-value");
    const cost = this.shadowRoot.getElementById("center-cost");
    const money = (node) => (node.cost == null ? "" : formatMoney(node.cost, locale, this._currency()));
    const show = (node) => {
      if (!name || !value) return;
      if (!node) {
        name.textContent = this._root.name;
        value.textContent = this._amount(this._root, locale);
        if (cost) cost.textContent = money(this._root);
        return;
      }
      const share = this._root.value > 0 ? Math.round((node.value / this._root.value) * 100) : 0;
      name.textContent = clip(node.label || node.name, 18);
      value.textContent = `${this._amount(node, locale)} · ${share} %`;
      if (cost) cost.textContent = money(node);
    };
    this.shadowRoot.querySelectorAll("[data-node]").forEach((element) => {
      const node = this._nodes[Number(element.dataset.node)];
      if (!node) return;
      element.addEventListener("mouseenter", () => show(node));
      element.addEventListener("mouseleave", () => show(null));
      element.addEventListener("click", () => {
        const isRow = element.classList.contains("row");
        if (isRow && node.children.length && !node.entity) {
          // An area: open or close it.
          if (this._collapsed.has(node.id)) this._collapsed.delete(node.id);
          else this._collapsed.add(node.id);
          this._render();
          return;
        }
        const whole = this._energy ? this._config.site : this._config.source;
        this._openMoreInfo(node.entity || (node.untracked || node === this._root ? whole : null));
      });
    });
  }

  getCardSize() {
    return 8;
  }

  getGridOptions() {
    return { columns: 12, min_columns: 6, rows: "auto" };
  }

  static getStubConfig() {
    return { parents: "outside", chart: "sunburst", list: true };
  }
}

const STYLE = `
  ha-card { display: block; padding-bottom: 12px; overflow: hidden; }
  .frame { container: card / inline-size; }
  .duo { display: grid; grid-template-columns: 1fr; gap: 8px; }
  @container card (min-width: 760px) { .duo { grid-template-columns: 1fr 1fr; align-items: start; } }
  .controls { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; padding: 12px 12px 0; }
  .tabs { display: inline-flex; background: var(--secondary-background-color, rgba(127,127,127,0.12)); border-radius: 18px; padding: 3px; }
  .tab { border: 0; background: none; color: var(--primary-text-color); font: inherit; font-size: 13px; padding: 5px 12px; border-radius: 15px; cursor: pointer; }
  .tab.on { background: var(--primary-color); color: var(--text-primary-color, #fff); }
  .nav { display: inline-flex; align-items: center; gap: 4px; }
  .when { font-size: 14px; font-weight: 500; min-width: 120px; text-align: center; }
  .step { border: 0; background: none; color: var(--primary-text-color); cursor: pointer; padding: 4px; border-radius: 50%; display: inline-flex; }
  .step:hover:not([disabled]) { background: var(--secondary-background-color, rgba(127,127,127,0.12)); }
  .step[disabled] { opacity: 0.3; cursor: default; }
  .period { transition: opacity 0.2s; }
  .period.busy { opacity: 0.5; }
  .tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 8px; padding: 12px 12px 0; }
  .tile { display: flex; flex-direction: column; gap: 2px; padding: 10px 12px; border-radius: 12px; background: var(--secondary-background-color, rgba(127,127,127,0.08)); }
  .tile .k { font-size: 12px; color: var(--secondary-text-color); }
  .tile .v { font-size: 20px; font-weight: 600; font-variant-numeric: tabular-nums; }
  .tile .s { font-size: 12px; color: var(--secondary-text-color); }
  .tile.good .v, .badge.good { color: var(--success-color, #43a047); }
  .tile.bad .v, .badge.bad { color: var(--error-color, #e53935); }
  .section { margin: 12px 16px 0; }
  .section-head { display: flex; justify-content: space-between; font-size: 14px; font-weight: 500; margin-bottom: 6px; }
  .hint { font-size: 12px; color: var(--secondary-text-color); font-weight: 400; }
  svg.history { height: 90px; }
  .history .axis { stroke: var(--divider-color, rgba(127,127,127,0.3)); stroke-width: 1; }
  .history rect.good { fill: var(--success-color, #43a047); }
  .history rect.bad { fill: var(--error-color, #e53935); }
  .crow { display: grid; grid-template-columns: 1fr auto auto auto 56px; gap: 12px; align-items: center; padding: 6px 0; border-bottom: 1px solid var(--divider-color, rgba(127,127,127,0.15)); font-size: 14px; }
  .crow.head { font-size: 12px; color: var(--secondary-text-color); border-bottom: 0; padding-bottom: 0; }
  .crow .num { text-align: right; font-variant-numeric: tabular-nums; }
  .crow .muted { color: var(--secondary-text-color); }
  .crow .faint { color: var(--secondary-text-color); opacity: 0.6; font-size: 12px; }
  .footnote { font-size: 12px; color: var(--secondary-text-color); margin-top: 6px; line-height: 1.4; }
  .badge { text-align: right; font-weight: 600; font-variant-numeric: tabular-nums; }
  .center-cost { font-size: 13px; fill: var(--secondary-text-color); text-anchor: middle; }
  .card-header { margin: 0; padding: 12px 16px 0; font-size: var(--ha-card-header-font-size, 20px); font-weight: var(--ha-font-weight-normal, 400); }
  .chart { padding: 8px 12px 0; }
  svg { width: 100%; display: block; margin: 0 auto; }
  svg.sunburst { max-width: 360px; }
  svg.sankey { max-width: 640px; }
  .hit { cursor: pointer; }
  .hit path, .hit rect { transition: opacity 0.15s; }
  .hit:hover path, .hit:hover rect { opacity: 0.8; }
  .sunburst path { stroke: var(--card-background-color, #fff); stroke-width: 1; }
  .link { opacity: 0.45; }
  text { pointer-events: none; fill: var(--primary-text-color); }
  .sunburst text { text-anchor: middle; }
  .name { font-size: 8px; }
  .value { font-size: 8px; font-weight: 600; }
  .center-name { font-size: 12px; fill: var(--secondary-text-color); }
  .center-value { font-size: 17px; font-weight: 600; }
  .s-name { font-size: 11px; }
  .s-value { font-size: 10px; fill: var(--secondary-text-color); font-variant-numeric: tabular-nums; }
  .total { display: flex; justify-content: space-between; margin: 12px 16px 4px; font-size: 15px; font-weight: 500; }
  .list { margin: 8px 8px 0; }
  .list { container: list / inline-size; }
  .row {
    display: grid; grid-template-columns: 20px 12px 1fr auto 44px; grid-template-rows: auto 4px;
    align-items: center; column-gap: 8px; row-gap: 4px; padding: 7px 8px; border-radius: 10px;
  }
  .row.money { grid-template-columns: 20px 12px 1fr auto 64px 104px 40px; }
  .row.money.head { font-size: 11px; color: var(--secondary-text-color); padding-bottom: 0; cursor: default; }
  .row.money.head span { font-size: 11px; font-weight: 400; color: var(--secondary-text-color); }
  .spotc { display: flex; justify-content: flex-end; gap: 6px; font-size: 13px; font-variant-numeric: tabular-nums; white-space: nowrap; }
  .spotc .p { color: var(--secondary-text-color); }
  .spotc .short { display: none; }
  .spotc.good b { color: var(--success-color, #43a047); }
  .spotc.bad b { color: var(--error-color, #e53935); }
  .spotc b { font-weight: 600; min-width: 40px; text-align: right; }
  @container list (max-width: 480px) { .row.money { grid-template-columns: 20px 12px 1fr auto 60px 46px 36px; } .spotc .p, .spotc .long { display: none; } .spotc .short { display: inline; } }
  .cost { text-align: right; font-variant-numeric: tabular-nums; color: var(--secondary-text-color); font-size: 13px; }
  .row.money .track { grid-column: 3 / 8; }
  .row.clickable { cursor: pointer; }
  .row.clickable:hover { background: var(--secondary-background-color, rgba(127,127,127,0.08)); }
  .row.hidden { display: none; }
  .row.depth-0 .label { font-weight: 500; }
  .row.depth-1 { padding-left: 20px; }
  .row.depth-2 { padding-left: 36px; }
  .row.depth-3 { padding-left: 52px; }
  .row:not(.depth-0) .label, .row:not(.depth-0) .amount { font-size: 13px; }
  .chevron { --mdc-icon-size: 18px; width: 18px; height: 18px; color: var(--secondary-text-color); transition: transform 0.15s; }
  .chevron.open { transform: rotate(90deg); }
  .dot { width: 10px; height: 10px; border-radius: 50%; }
  .label { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .amount { font-variant-numeric: tabular-nums; text-align: right; }
  .pct { color: var(--secondary-text-color); font-size: 12px; text-align: right; font-variant-numeric: tabular-nums; }
  .track { grid-column: 3 / 6; height: 4px; border-radius: 2px; background: var(--divider-color, rgba(127,127,127,0.2)); overflow: hidden; }
  .fill { display: block; height: 100%; border-radius: 2px; }
  .note { padding: 16px; color: var(--secondary-text-color); }
`;

if (!customElements.get("electricity-sunburst-card")) {
  customElements.define("electricity-sunburst-card", ElectricitySunburstCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "electricity-sunburst-card",
    name: "Electricity sunburst",
    description: "Power now, or energy and cost of a day, week, month or year, per area, device and part.",
    documentationURL: "https://github.com/vanhanit/ha-electricity-cost#sunburst-card",
  });
  console.info(`%c electricity-sunburst-card ${VERSION} `, "background:#43a047;color:#fff");
}
