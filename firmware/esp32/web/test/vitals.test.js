// Review S-W1: one battery curve and one set of WiFi levels for every page (vitals.js).
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const V = require("../vitals.js");
const T = require("../tank_model.js");

test("battPct: the 2S curve, ends clamped; the model uses the same one", () => {
  assert.equal(V.battPct(8.6), 100);
  assert.equal(V.battPct(7.6), 50);
  assert.equal(V.battPct(7.7), 58);  // between 7.6 (50) and 7.8 (65)
  assert.equal(V.battPct(6.0), 0);
  assert.equal(T.battPct, V.battPct);
});

test("wifiLevel and wifiWeak: the levels Drive, Settings and the strip show", () => {
  assert.deepEqual([-40, -55, -60, -65, -70, -75, -90].map(V.wifiLevel), ["full", "high", "high", "low", "low", "zero", "zero"]);
  assert.equal(V.wifiLevel(null), "zero");
  assert.equal(V.wifiLevel(undefined), "zero");
  assert.deepEqual([-64, -65, null].map(V.wifiWeak), [false, true, true]);
  assert.equal(V.WIFI_ICON[V.wifiLevel(-50)], "wifi");
});
