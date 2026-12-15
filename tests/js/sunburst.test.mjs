// Run with: node --test tests/js
import { test } from "node:test";
import assert from "node:assert/strict";

globalThis.HTMLElement = class {};
globalThis.customElements = { get: () => true, define() {} };
const { buildTree, colorize, layout, sankeyLayout, watts } = await import("../../custom_components/electricity_cost/frontend/electricity-sunburst-card.js");

const texts = { untracked: "Ej mätt", rest: "Övrigt i", total: "Totalt" };
const st = (v, u = "W") => ({ state: String(v), attributes: { unit_of_measurement: u } });
const hass = {
  states: {
    "sensor.meter": st(2000), "sensor.heat": st(1.1, "kW"), "sensor.a": st(400), "sensor.b": st(500),
    "sensor.fridge": st(50), "sensor.tv": st(0), "sensor.garage": st(900), "sensor.off": st("unavailable"),
  },
  entities: {
    "sensor.heat": { area_id: "home" }, "sensor.a": { area_id: "elsewhere" }, "sensor.b": {},
    "sensor.fridge": { device_id: "d1" }, "sensor.tv": { area_id: "living" }, "sensor.garage": { area_id: "garage" },
    "sensor.off": { area_id: "home" },
  },
  devices: { d1: { area_id: "kitchen" } },
  areas: { home: { name: "Hemma" }, kitchen: { name: "Kök" }, living: { name: "Vardagsrum" }, garage: { name: "Garaget" } },
};
const prefs = { device_consumption: [
  { name: "Uppvärmning", stat_consumption: "e.heat", stat_rate: "sensor.heat" },
  { name: "Uppvärmning fas A", stat_consumption: "e.a", stat_rate: "sensor.a", included_in_stat: "e.heat" },
  { name: "Uppvärmning fas B", stat_consumption: "e.b", stat_rate: "sensor.b", included_in_stat: "e.heat" },
  { name: "Kylskåp", stat_consumption: "e.fridge", stat_rate: "sensor.fridge" },
  { name: "TV", stat_consumption: "e.tv", stat_rate: "sensor.tv" },
  { name: "Garage", stat_consumption: "e.garage", stat_rate: "sensor.garage" },
  { name: "Trasig", stat_consumption: "e.off", stat_rate: "sensor.off" },
  { name: "Utan effekt", stat_consumption: "e.none" },
]};

test("watts converts kW and rejects text", () => {
  assert.equal(watts(st(1.5, "kW")), 1500);
  assert.equal(watts(st("unknown")), null);
  assert.equal(watts(undefined), null);
});

test("sums sit outside their parts, grouped by the area of the top device", () => {
  const root = buildTree(hass, prefs, { source: "sensor.meter", areas: ["home", "kitchen", "living"] }, texts);
  assert.equal(root.value, 2000);
  const names = root.children.map((c) => c.name);
  assert.deepEqual(names, ["Hemma", "Kök", "Ej mätt"]); // TV at 0 W is left out, untracked last
  const heat = root.children[0].children[0];
  assert.equal(heat.name, "Uppvärmning");
  assert.equal(heat.value, 1100);
  // Phase A follows its parent into Hemma although its own area differs.
  assert.deepEqual(heat.children.map((c) => [c.label, c.value]), [["Fas B", 500], ["Fas A", 400], [undefined, 200]]);
  assert.ok(heat.children[2].rest);
  assert.equal(root.children[2].value, 2000 - 1100 - 50);
});

test("without a meter the whole is the sum, and nothing is untracked", () => {
  const root = buildTree(hass, prefs, { group_by_area: false }, texts);
  assert.equal(root.value, 1100 + 50 + 900);
  assert.ok(!root.children.some((c) => c.untracked));
  assert.deepEqual(root.children.map((c) => c.name), ["Uppvärmning", "Garage", "Kylskåp"]);
});

test("layout puts parents on the outer ring and spans the full circle", () => {
  const root = buildTree(hass, prefs, { source: "sensor.meter", areas: ["home", "kitchen"] }, texts);
  const { arcs, levels } = layout(root, true);
  assert.equal(levels, 3);
  const top = arcs.filter((a) => a.level === 0);
  assert.ok(Math.abs(top.at(-1).end - 2 * Math.PI) < 1e-9);
  assert.ok(top.every((a) => a.ring === 0));
  const phase = arcs.find((a) => a.node.label === "Fas A");
  assert.equal(phase.ring, 2);
  const inside = layout(root, false).arcs.find((a) => a.node.label === "Fas A");
  assert.equal(inside.ring, 0);
});

test("every area gets its own colour, kept inside it; untracked has none", () => {
  const root = colorize(buildTree(hass, prefs, { source: "sensor.meter", areas: ["home", "kitchen"] }, texts));
  const [home, kitchen, untracked] = root.children;
  assert.notEqual(home.color, kitchen.color);
  assert.equal(home.children[0].children[0].color, home.color);
  assert.equal(home.children[0].children[0].depth, 3);
  assert.equal(untracked.color, null);
});

test("the flow stacks each parent's links inside its bar and gives labels room", () => {
  const root = colorize(buildTree(hass, prefs, { source: "sensor.meter", areas: ["home", "kitchen"] }, texts));
  const plan = sankeyLayout(root, { width: 400 });
  const bar = (name) => plan.bars.find((b) => (b.node.label || b.node.name) === name);
  const rootBar = plan.bars[0];
  assert.equal(rootBar.node, root);
  // Columns step to the right with depth.
  assert.ok(bar("Fas A").x > bar("Uppvärmning").x && bar("Uppvärmning").x > bar("Hemma").x);
  // Bars follow the power: the heating is about 22 times the fridge.
  assert.ok(Math.abs(bar("Uppvärmning").h / bar("Kylskåp").h - 22) < 0.01);
  // Siblings never overlap, even the small ones.
  const kids = root.children.map((c) => plan.bars.find((b) => b.node === c));
  for (let i = 1; i < kids.length; i++) assert.ok(kids[i].y >= kids[i - 1].y + kids[i - 1].slot);
  // The links out of the root start inside its bar.
  const out = plan.links.filter((l) => l.from === rootBar);
  assert.ok(out.every((l) => l.y0 >= rootBar.y && l.y0 + l.thickness <= rootBar.y + rootBar.h + 1e-6));
  assert.ok(plan.height > 0 && plan.width === 400);
});
