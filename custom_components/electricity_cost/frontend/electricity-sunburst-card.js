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

const VERSION = "0.7.0";
const UNTRACKED = "__untracked__";
const REST = "__rest__";
const PALETTE = [
  "#e53935", "#fb8c00", "#fdd835", "#43a047", "#00897b", "#039be5",
  "#3949ab", "#8e24aa", "#d81b60", "#6d4c41", "#7cb342", "#00acc1",
];
const TEXTS = {
  sv: { untracked: "Ej mätt", rest: "Övrigt i", total: "Totalt", noData: "Inga enheter med effektsensor hittades.", loading: "Läser energiinställningarna…" },
  en: { untracked: "Untracked", rest: "Other in", total: "Total", noData: "No devices with a power sensor found.", loading: "Reading the energy settings…" },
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

class ElectricitySunburstCard extends HTMLElement {
  setConfig(config) {
    if (config.areas && !Array.isArray(config.areas)) throw new Error("areas must be a list of area ids");
    if (config.parents && !["outside", "inside"].includes(config.parents)) throw new Error("parents must be outside or inside");
    if (config.chart && !["sunburst", "sankey", "none"].includes(config.chart)) throw new Error("chart must be sunburst, sankey or none");
    this._config = { parents: "outside", group_by_area: true, chart: "sunburst", list: true, ...config };
    this._signature = null;
    this._collapsed = this._collapsed || new Set();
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
    const language = (this._hass && ((this._hass.locale && this._hass.locale.language) || this._hass.language)) || "en";
    return TEXTS[language.split("-")[0]] || TEXTS.en;
  }

  _render() {
    if (!this.shadowRoot || !this._config) return;
    const texts = this._texts();
    const locale = (this._hass && this._hass.locale && this._hass.locale.language) || undefined;
    const title = this._config.title ? `<h1 class="card-header">${escapeHtml(this._config.title)}</h1>` : "";
    let body;
    if (this._error) body = `<div class="note">${escapeHtml(this._error)}</div>`;
    else if (!this._hass || !this._prefs) body = `<div class="note">${escapeHtml(texts.loading)}</div>`;
    else body = this._body(texts, locale);
    this.shadowRoot.innerHTML = `<style>${STYLE}</style><ha-card>${title}${body}</ha-card>`;
    this._bind(locale);
  }

  _body(texts, locale) {
    const root = colorize(buildTree(this._hass, this._prefs, this._config, texts));
    this._root = root;
    this._nodes = [];
    if (!root.children.length) return `<div class="note">${escapeHtml(texts.noData)}</div>`;
    let chart = "";
    if (this._config.chart === "sunburst") chart = this._sunburst(root, locale);
    else if (this._config.chart === "sankey") chart = this._sankey(root, locale);
    const list = this._config.list === false ? "" : this._list(root, locale);
    return chart + list;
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
          `<text y="${named ? 8 : 3}" class="value">${escapeHtml(formatWatts(arc.node.value, locale))}</text></g>`;
      }
      return `<g class="hit" data-node="${this._ref(arc.node)}"><path d="${d}" fill="${fill}"></path>${label}</g>`;
    }).join("");
    const center = `<text x="${c}" y="${c - 6}" class="center-name" id="center-name">${escapeHtml(root.name)}</text>` +
      `<text x="${c}" y="${c + 14}" class="center-value" id="center-value">${escapeHtml(formatWatts(root.value, locale))}</text>`;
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
        `<text x="${tx}" y="${cy + 11}" class="s-value">${escapeHtml(formatWatts(node.value, locale))}</text></g>`;
    }).join("");
    return `<div class="chart"><svg class="sankey" viewBox="-2 -2 ${plan.width + 4} ${plan.height + 4}" role="img">${links}${bars}</svg></div>`;
  }

  _list(root, locale) {
    const rows = [];
    const share = (value) => (root.value > 0 ? (value / root.value) * 100 : 0);
    const add = (node, depth, hidden) => {
      const index = this._ref(node);
      const open = !this._collapsed.has(node.id);
      const toggle = node.children.length ? `<ha-icon class="chevron${open ? " open" : ""}" icon="mdi:chevron-right"></ha-icon>` : `<span class="chevron"></span>`;
      const color = shade(node.color, node.depth, node.rest);
      const pct = share(node.value);
      rows.push(
        `<div class="row depth-${Math.min(depth, 3)}${hidden ? " hidden" : ""}${node.entity || node.untracked || node.children.length ? " clickable" : ""}" data-node="${index}">` +
        `${toggle}<span class="dot" style="background:${color}"></span>` +
        `<span class="label">${escapeHtml(node.label || node.name)}</span>` +
        `<span class="amount">${escapeHtml(formatWatts(node.value, locale))}</span>` +
        `<span class="pct">${pct < 1 && pct > 0 ? "<1" : Math.round(pct)} %</span>` +
        `<span class="track"><span class="fill" style="width:${Math.min(pct, 100)}%;background:${color}"></span></span></div>`,
      );
      node.children.forEach((child) => add(child, depth + 1, hidden || !open));
    };
    root.children.forEach((child) => add(child, 0, false));
    const total = this._config.chart === "sunburst" ? "" :
      `<div class="total"><span>${escapeHtml(root.name)}</span><span>${escapeHtml(formatWatts(root.value, locale))}</span></div>`;
    return `${total}<div class="list">${rows.join("")}</div>`;
  }

  _openMoreInfo(entityId) {
    if (!entityId) return;
    this.dispatchEvent(new CustomEvent("hass-more-info", { bubbles: true, composed: true, detail: { entityId } }));
  }

  _bind(locale) {
    if (!this._nodes) return;
    const name = this.shadowRoot.getElementById("center-name");
    const value = this.shadowRoot.getElementById("center-value");
    const show = (node) => {
      if (!name || !value) return;
      if (!node) {
        name.textContent = this._root.name;
        value.textContent = formatWatts(this._root.value, locale);
        return;
      }
      const share = this._root.value > 0 ? Math.round((node.value / this._root.value) * 100) : 0;
      name.textContent = clip(node.label || node.name, 18);
      value.textContent = `${formatWatts(node.value, locale)} · ${share} %`;
    };
    this.shadowRoot.querySelectorAll("[data-node]").forEach((element) => {
      const node = this._nodes[Number(element.dataset.node)];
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
        this._openMoreInfo(node.entity || (node.untracked || node === this._root ? this._config.source : null));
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
  ha-card { padding-bottom: 12px; overflow: hidden; }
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
  .row {
    display: grid; grid-template-columns: 20px 12px 1fr auto 44px; grid-template-rows: auto 4px;
    align-items: center; column-gap: 8px; row-gap: 4px; padding: 7px 8px; border-radius: 10px;
  }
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
    description: "Live power per area, device and part: rings, flow or list.",
    documentationURL: "https://github.com/vanhanit/ha-electricity-cost#sunburst-card",
  });
  console.info(`%c electricity-sunburst-card ${VERSION} `, "background:#43a047;color:#fff");
}
