// The tank's vitals as every page shows them (review S-W1, web review 2026-11-04): the battery's percent from its
// resting voltage and the WiFi strength from its RSSI - one rule, one place. pack_web.py puts it before tank_model.js
// (the strip pages) and into / at its VITALS marker; node loads it with require. (// comments: stripped when packed)
var cqVitals = (function () {
  "use strict";
  // 2S Li-ion, resting voltage -> percent
  var BATT_CURVE = [[8.4, 100], [8.2, 90], [8.0, 80], [7.8, 65], [7.6, 50], [7.4, 35], [7.2, 20], [7.0, 10], [6.8, 5], [6.6, 0]];
  function battPct(v) {
    if (v >= BATT_CURVE[0][0]) return 100;
    for (var i = 1; i < BATT_CURVE.length; ++i) {
      var hi = BATT_CURVE[i - 1], lo = BATT_CURVE[i];
      if (v >= lo[0]) return Math.round(lo[1] + (v - lo[0]) / (hi[0] - lo[0]) * (hi[1] - lo[1]));
    }
    return 0;
  }
  // WiFi by RSSI: "full" | "high" | "low" | "zero" (no reading = no signal); weak from -65 dBm
  function wifiLevel(rssi) {
    if (typeof rssi !== "number") return "zero";
    return rssi > -55 ? "full" : rssi > -65 ? "high" : rssi > -75 ? "low" : "zero";
  }
  function wifiWeak(rssi) { return typeof rssi !== "number" || rssi <= -65; }
  // the Lucide icon of a level (bridge LLD R25)
  var WIFI_ICON = { full: "wifi", high: "wifi-high", low: "wifi-low", zero: "wifi-zero", off: "wifi-off" };
  return { battPct: battPct, wifiLevel: wifiLevel, wifiWeak: wifiWeak, WIFI_ICON: WIFI_ICON };
})();
if (typeof module !== "undefined") module.exports = cqVitals;
