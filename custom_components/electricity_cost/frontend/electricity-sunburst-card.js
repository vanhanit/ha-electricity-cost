/**
 * Electricity sunburst card: live power as rings, sums outside their parts.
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
 */

const VERSION = "0.5.0";
const UNTRACKED = "__untracked__";
const REST = "__rest__";
const PALETTE = [
  "#e53935", "#fb8c00", "#fdd835", "#43a047", "#00897b", "#039be5",
  "#3949ab", "#8e24aa", "#d81b60", "#6d4c41", "#7cb342", "#00acc1",
];
const TEXTS = {
  sv: { untracked: "Ej mätt", rest: "Övrigt i", total: "Totalt", noData: "Inga enheter med effektsensor hittades." },
  en: { untracked: "Untracked", rest: "Other in", total: "Total", noData: "No devices with a power sensor found." },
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
export function buildTree(hass, prefs, config, texts) {
  const devices = (prefs.device_consumption || []).filter((d) => d.stat_rate);
  const byStat = new Map(devices.map((d) => [d.stat_consumption, d]));
  const wanted = config.areas ? new Set(config.areas) : null;
  const excluded = new Set(config.exclude || []);
  const name = (d) =>
    d.name || (hass.states[d.stat_rate] && hass.states[d.stat_rate].attributes.friendly_name) || d.stat_rate;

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
    if (excluded.has(d.stat_rate)) return false;
    if (!wanted) return true;
    return wanted.has(areaOf(hass, topOf(d).stat_rate));
  });

  const nodes = new Map();
  for (const d of included) {
    nodes.set(d.stat_consumption, {
      id: d.stat_rate,
      entity: d.stat_rate,
      name: name(d),
      value: Math.max(watts(hass.states[d.stat_rate]) || 0, 0),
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
  const meter = config.source ? watts(hass.states[config.source]) : null;
  const root = {
    id: "root",
    entity: config.source || null,
    name: config.title || texts.total,
    value: meter == null ? measured : Math.max(meter, 0),
    children: level,
  };
  if (meter != null && meter - measured > Math.max(1, meter * 0.005)) {
    root.children = [...level, { id: UNTRACKED, name: texts.untracked, value: meter - measured, children: [], untracked: true }];
  }

  // Parents with their own meter keep what their parts do not explain.
  const addRest = (node) => {
    if (!node.children.length) return;
    node.children.forEach(addRest);
    if (!node.device) return;
    const parts = node.children.reduce((sum, c) => sum + c.value, 0);
    const rest = node.value - parts;
    if (rest > Math.max(1, node.value * 0.01)) {
      node.children.push({ id: `${node.id}:rest`, name: `${texts.rest} ${node.name}`, value: rest, children: [], rest: true });
    }
  };
  root.children.forEach(addRest);

  const minimum = config.min_watts == null ? 1 : config.min_watts;
  const prune = (node) => {
    node.children = node.children.filter((c) => c.value >= minimum).map(prune);
    node.children.sort((a, b) => (a.untracked ? 1 : b.untracked ? -1 : b.value - a.value));
    return node;
  };
  return prune(root);
}

/** Polar arcs for every node below the root, with start and end angles. */
export function layout(root, parentsOutside) {
  const depth = (node) => (node.children.length ? 1 + Math.max(...node.children.map(depth)) : 0);
  const levels = Math.max(depth(root), 1);
  const arcs = [];
  const place = (node, start, span, level, color) => {
    const total = Math.max(node.value, node.children.reduce((sum, c) => sum + c.value, 0), 1e-9);
    let angle = start;
    node.children.forEach((child, index) => {
      const childSpan = (span * child.value) / total;
      const childColor = level === 0 ? (child.untracked ? null : PALETTE[index % PALETTE.length]) : color;
      const ring = parentsOutside ? level : levels - 1 - level;
      arcs.push({ node: child, start: angle, end: angle + childSpan, ring, level, color: childColor });
      place(child, angle, childSpan, level + 1, childColor);
      angle += childSpan;
    });
  };
  place(root, 0, Math.PI * 2, 0, null);
  return { arcs, levels };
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

/** The colour of a ring: the area's colour, lighter for each level inside. */
function shade(color, level, rest) {
  if (!color) return "var(--disabled-color, #9e9e9e)";
  const mix = Math.min(0.12 + level * 0.2, 0.75) + (rest ? 0.15 : 0);
  return `color-mix(in srgb, ${color} ${Math.round((1 - mix) * 100)}%, var(--card-background-color, #fff))`;
}

function formatWatts(value, locale) {
  const fmt = (v, digits) => v.toLocaleString(locale, { maximumFractionDigits: digits, minimumFractionDigits: digits });
  return value >= 1000 ? `${fmt(value / 1000, 2)} kW` : `${fmt(Math.round(value), 0)} W`;
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

class ElectricitySunburstCard extends HTMLElement {
  setConfig(config) {
    if (config.areas && !Array.isArray(config.areas)) throw new Error("areas must be a list of area ids");
    if (config.parents && !["outside", "inside"].includes(config.parents)) throw new Error("parents must be outside or inside");
    this._config = { parents: "outside", group_by_area: true, ...config };
    this._signature = null;
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    this._render();
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._prefs && !this._loading) this._loadPrefs();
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
    this._render();
    // Pick up changes to the energy settings now and then.
    clearTimeout(this._reload);
    this._reload = setTimeout(() => { this._prefs = null; }, 10 * 60 * 1000);
  }

  _watched() {
    const ids = [];
    if (this._config && this._config.source) ids.push(this._config.source);
    for (const d of (this._prefs && this._prefs.device_consumption) || []) if (d.stat_rate) ids.push(d.stat_rate);
    return ids;
  }

  _texts() {
    const language = (this._hass && (this._hass.locale?.language || this._hass.language)) || "en";
    return TEXTS[language.split("-")[0]] || TEXTS.en;
  }

  _render() {
    if (!this.shadowRoot || !this._config) return;
    const texts = this._texts();
    const locale = (this._hass && this._hass.locale && this._hass.locale.language) || undefined;
    const title = this._config.title ? `<h1 class="card-header">${escapeHtml(this._config.title)}</h1>` : "";
    let body;
    if (this._error) body = `<div class="note">${escapeHtml(this._error)}</div>`;
    else if (!this._hass || !this._prefs) body = `<div class="note">…</div>`;
    else body = this._chart(texts, locale);
    this.shadowRoot.innerHTML = `<style>${STYLE}</style><ha-card>${title}${body}</ha-card>`;
    this._bind(texts, locale);
  }

  _chart(texts, locale) {
    const root = buildTree(this._hass, this._prefs, this._config, texts);
    if (!root.children.length) return `<div class="note">${escapeHtml(texts.noData)}</div>`;
    const outside = this._config.parents !== "inside";
    const { arcs, levels } = layout(root, outside);
    const size = 300;
    const c = size / 2;
    const hole = 46;
    const outer = c - 4;
    const thickness = (outer - hole) / levels;
    this._arcs = arcs;
    this._root = root;
    const paths = arcs.map((arc, index) => {
      const ringOuter = outer - arc.ring * thickness;
      const ringInner = ringOuter - thickness + 1.5;
      const fill = shade(arc.color, arc.level, arc.node.rest);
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
        const text = arc.node.label || arc.node.name;
        const fits = Math.max(Math.floor(room / 5), 0);
        const short = text.length > fits ? `${text.slice(0, Math.max(fits - 1, 0))}…` : text;
        const named = fits >= 4;
        label = `<g transform="translate(${x} ${y}) rotate(${turn})">` +
          (named ? `<text y="-2" class="name">${escapeHtml(short)}</text>` : "") +
          `<text y="${named ? 8 : 3}" class="value">${escapeHtml(formatWatts(arc.node.value, locale))}</text></g>`;
      }
      return `<g class="arc${arc.node.entity ? " link" : ""}" data-index="${index}"><path d="${d}" fill="${fill}"><title>${escapeHtml(arc.node.name)}: ${escapeHtml(formatWatts(arc.node.value, locale))}</title></path>${label}</g>`;
    }).join("");
    const center = `<text x="${c}" y="${c - 6}" class="center-name" id="center-name">${escapeHtml(root.name)}</text>` +
      `<text x="${c}" y="${c + 14}" class="center-value" id="center-value">${escapeHtml(formatWatts(root.value, locale))}</text>`;
    const legend = root.children.map((child, index) => {
      const arc = arcs.find((a) => a.node === child);
      const share = root.value > 0 ? Math.round((child.value / root.value) * 100) : 0;
      return `<li data-index="${arcs.indexOf(arc)}"><span class="dot" style="background:${shade(arc.color, 0, false)}"></span>` +
        `<span class="label">${escapeHtml(child.name)}</span><span class="amount">${escapeHtml(formatWatts(child.value, locale))} · ${share} %</span></li>`;
    }).join("");
    return `<div class="chart"><svg viewBox="0 0 ${size} ${size}" role="img">${paths}<g class="center">${center}</g></svg></div><ul class="legend">${legend}</ul>`;
  }

  _bind(texts, locale) {
    const svg = this.shadowRoot.querySelector("svg");
    if (!svg || !this._arcs) return;
    const name = this.shadowRoot.getElementById("center-name");
    const value = this.shadowRoot.getElementById("center-value");
    const show = (arc) => {
      if (!arc) {
        name.textContent = this._root.name;
        value.textContent = formatWatts(this._root.value, locale);
        return;
      }
      const share = this._root.value > 0 ? Math.round((arc.node.value / this._root.value) * 100) : 0;
      name.textContent = arc.node.name.length > 18 ? `${arc.node.name.slice(0, 17)}…` : arc.node.name;
      value.textContent = `${formatWatts(arc.node.value, locale)} · ${share} %`;
    };
    const target = (event) => {
      const element = event.target.closest("[data-index]");
      return element ? this._arcs[Number(element.dataset.index)] : null;
    };
    this.shadowRoot.querySelectorAll("[data-index]").forEach((element) => {
      element.addEventListener("mouseenter", (event) => show(target(event)));
      element.addEventListener("mouseleave", () => show(null));
      element.addEventListener("click", (event) => {
        const arc = target(event);
        if (arc && arc.node.entity) {
          this.dispatchEvent(new CustomEvent("hass-more-info", { bubbles: true, composed: true, detail: { entityId: arc.node.entity } }));
        }
      });
    });
  }

  getCardSize() {
    return 6;
  }

  getGridOptions() {
    return { columns: 6, min_columns: 4, rows: "auto" };
  }

  static getStubConfig() {
    return { parents: "outside" };
  }
}

const STYLE = `
  ha-card { padding-bottom: 8px; }
  .card-header { margin: 0; padding: 12px 16px 0; font-size: var(--ha-card-header-font-size, 20px); font-weight: var(--ha-font-weight-normal, 400); }
  .chart { padding: 8px 16px 0; }
  svg { width: 100%; max-width: 380px; display: block; margin: 0 auto; }
  .arc path { stroke: var(--card-background-color, #fff); stroke-width: 1; transition: opacity 0.15s; }
  .arc:hover path { opacity: 0.8; }
  .link { cursor: pointer; }
  text { text-anchor: middle; pointer-events: none; fill: var(--primary-text-color); }
  .name { font-size: 8px; }
  .value { font-size: 8px; font-weight: 600; }
  .center-name { font-size: 12px; fill: var(--secondary-text-color); }
  .center-value { font-size: 17px; font-weight: 600; }
  .legend { list-style: none; margin: 8px 16px 0; padding: 0; display: grid; grid-template-columns: 1fr; gap: 2px; font-size: 13px; }
  .legend li { display: flex; align-items: center; gap: 8px; cursor: default; }
  .dot { width: 10px; height: 10px; border-radius: 50%; flex: none; }
  .label { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .amount { color: var(--secondary-text-color); font-variant-numeric: tabular-nums; }
  .note { padding: 16px; color: var(--secondary-text-color); }
`;

if (!customElements.get("electricity-sunburst-card")) {
  customElements.define("electricity-sunburst-card", ElectricitySunburstCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "electricity-sunburst-card",
    name: "Electricity sunburst",
    description: "Live power per area and device as rings, with each sum outside its parts.",
    documentationURL: "https://github.com/vanhanit/ha-electricity-cost#sunburst-card",
  });
  console.info(`%c electricity-sunburst-card ${VERSION} `, "background:#43a047;color:#fff");
}
