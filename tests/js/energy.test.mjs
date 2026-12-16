// Run with: node --test tests/js
import { test } from "node:test";
import assert from "node:assert/strict";

globalThis.HTMLElement = class {};
globalThis.customElements = { get: () => true, define() {} };
const { buildTree, energyMeasure, isoDate, isoWeek, periodRange, spotDifference, sumChanges } =
  await import("../../custom_components/electricity_cost/frontend/electricity-sunburst-card.js");

const texts = { untracked: "Ej mätt", rest: "Övrigt i", total: "Totalt" };
const hass = {
  states: {},
  entities: { "sensor.heat_e": { area_id: "home" }, "sensor.fridge_e": { area_id: "kitchen" } },
  devices: {},
  areas: { home: { name: "Hemma" }, kitchen: { name: "Kök" } },
};
const prefs = { device_consumption: [
  { name: "Uppvärmning", stat_consumption: "sensor.heat_e" },
  { name: "Fas A", stat_consumption: "sensor.a_e", included_in_stat: "sensor.heat_e" },
  { name: "Fas B", stat_consumption: "sensor.b_e", included_in_stat: "sensor.heat_e" },
  { name: "Kylskåp", stat_consumption: "sensor.fridge_e" },
] };

test("energy tree carries kWh and cost, parents cover their parts", () => {
  // The sum sensor's statistics started late: less than its parts.
  const kwh = { "sensor.heat_e": 5, "sensor.a_e": 4, "sensor.b_e": 3, "sensor.fridge_e": 1 };
  const costs = { "sensor.a_e": 0.8, "sensor.b_e": 0.6, "sensor.fridge_e": 0.2 };
  const total = { load_kwh: 10, energy_cost: 2 };
  const root = buildTree(hass, prefs, { group_by_area: false }, texts, energyMeasure(kwh, costs, total, "sensor.site"));
  assert.equal(root.value, 10);
  assert.equal(root.cost, 2);
  const heat = root.children.find((n) => n.name === "Uppvärmning");
  assert.equal(heat.value, 7);
  assert.ok(Math.abs(heat.cost - 1.4) < 1e-9);
  const untracked = root.children.find((n) => n.untracked);
  assert.ok(Math.abs(untracked.value - 2) < 1e-9);
  assert.ok(Math.abs(untracked.cost - 0.4) < 1e-9);
});

test("a device's own cost wins over smaller parts", () => {
  const kwh = { "sensor.heat_e": 8, "sensor.a_e": 4, "sensor.b_e": 3 };
  const costs = { "sensor.heat_e": 2, "sensor.a_e": 0.8, "sensor.b_e": 0.6 };
  const root = buildTree(hass, prefs, { group_by_area: false }, texts, energyMeasure(kwh, costs, { load_kwh: 8, energy_cost: 2 }));
  const heat = root.children.find((n) => n.name === "Uppvärmning");
  assert.equal(heat.cost, 2);
  const rest = heat.children.find((n) => n.rest);
  assert.ok(Math.abs(rest.cost - 0.6) < 1e-9);
  assert.ok(Math.abs(rest.value - 1) < 1e-9);
});

test("period ranges are local calendar periods", () => {
  const now = new Date(2026, 11, 16, 15, 30); // Wednesday
  const day = periodRange(now, "day");
  assert.equal(isoDate(day.start), "2026-12-16");
  assert.equal(isoDate(day.end), "2026-12-17");
  assert.equal(isoDate(periodRange(now, "day", -16).start), "2026-11-30");
  const week = periodRange(now, "week");
  assert.equal(isoDate(week.start), "2026-12-14");
  assert.equal(isoDate(week.end), "2026-12-21");
  assert.equal(isoDate(periodRange(now, "week", -1).start), "2026-12-07");
  const month = periodRange(now, "month", -11);
  assert.equal(isoDate(month.start), "2026-01-01");
  assert.equal(isoDate(month.end), "2026-02-01");
  assert.equal(isoDate(periodRange(now, "month", -12).start), "2025-12-01");
  const year = periodRange(now, "year");
  assert.equal(isoDate(year.start), "2026-01-01");
  assert.equal(isoDate(year.end), "2027-01-01");
  // Sunday belongs to the week that started on Monday.
  assert.equal(isoDate(periodRange(new Date(2026, 11, 20), "week").start), "2026-12-14");
});

test("ISO week numbers", () => {
  assert.equal(isoWeek(new Date(2026, 11, 16)), 51);
  assert.equal(isoWeek(new Date(2027, 0, 1)), 53);
  assert.equal(isoWeek(new Date(2026, 0, 1)), 1);
});

test("statistics changes add up per statistic", () => {
  const totals = sumChanges({ "sensor.a": [{ change: 1.5 }, { change: 2 }, { change: null }], "sensor.b": [] });
  assert.deepEqual(totals, { "sensor.a": 3.5, "sensor.b": 0 });
  assert.deepEqual(sumChanges(undefined), {});
});

test("spot difference against the market average", () => {
  assert.equal(spotDifference({ average_spot_price: 0.08, market_spot_price: 0.1 }).toFixed(1), "-20.0");
  assert.equal(spotDifference({ average_spot_price: 0.12, market_spot_price: 0.1 }).toFixed(1), "20.0");
  assert.equal(spotDifference({ average_spot_price: null, market_spot_price: 0.1 }), null);
  assert.equal(spotDifference({ average_spot_price: 0.1, market_spot_price: 0 }), null);
});

test("the day-weighted average is the yardstick when there is one", async () => {
  const { marketReference } = await import("../../custom_components/electricity_cost/frontend/electricity-sunburst-card.js");
  const year = { average_spot_price: 0.0623, market_spot_price: 0.0599, market_spot_price_day_weighted: 0.09 };
  assert.equal(marketReference(year), 0.09);
  assert.ok(spotDifference(year) < -30);
  assert.equal(marketReference({ market_spot_price: 0.05, market_spot_price_day_weighted: null }), 0.05);
  assert.equal(marketReference(null), null);
});
