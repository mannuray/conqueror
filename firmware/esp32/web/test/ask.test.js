// Ask the tank on /logo (Tank Logo LLD §32, Plan T1): the Ask line's states. Pure, so Node can test it.
// Run: node --test firmware/esp32/web/test/ask.test.js
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const Ask = require("../ask.js");

function go(s, ev) { return Ask.step(s, ev); }
const ready = { e: "ask", text: "drive", base: null, lib: false, running: false, feed: true };
function thinking() { return go(Ask.start(), ready).s; }
function answered() { return go(thinking(), { t: "answer", id: 1, program: "FORWARD 20\n", say: "I'll drive." }).s; }

test("an ask sends the request and thinks", () => {
  const r = go(Ask.start(), Object.assign({}, ready, { base: "FORWARD 10\n", lib: true }));
  assert.equal(r.s.st, "thinking");
  assert.deepEqual(r.out, [{ send: { t: "ask", id: 1, text: "drive", base: "FORWARD 10\n", lib: true } }]);
});

test("an answer replaces the draft and checks it", () => {
  const r = go(thinking(), { t: "answer", id: 1, program: "FORWARD 20\n", say: "I'll drive." });
  assert.equal(r.s.st, "checking");
  assert.equal(r.s.msg, "I'll drive.");
  assert.deepEqual(r.out, [{ draft: "FORWARD 20\n" }]);
});

test("a clean check of the draft runs it", () => {
  const r = go(answered(), { e: "checked", ok: true, text: "FORWARD 20\n", diags: [] });
  assert.equal(r.s.st, "running");
  assert.deepEqual(r.out, [{ run: true }]);
});

test("a check reply for another program never runs", () => {
  const r = go(answered(), { e: "checked", ok: true, text: "FORWARD 99\n", diags: [] });
  assert.equal(r.s.st, "idle");  // final review I2: the ask is over, never a later run
  assert.deepEqual(r.out, []);
});

test("errors send one fix, errors after the fix show the mistake and do not run", () => {
  const diags = [{ line: 1, col: 1, code: 7001, msg: "I don't know how to FROB." }];
  let r = go(answered(), { e: "checked", ok: false, text: "FORWARD 20\n", diags: diags });
  assert.equal(r.s.st, "fixing");
  assert.deepEqual(r.out, [{ send: { t: "fix", id: 1, diags: diags } }]);
  r = go(r.s, { t: "answer", id: 1, program: "FORWARD 21\n", say: "Fixed." });
  assert.equal(r.s.st, "checking");
  r = go(r.s, { e: "checked", ok: false, text: "FORWARD 21\n", diags: diags });
  assert.equal(r.s.st, "idle");
  assert.match(r.s.msg, /mistake/);
  assert.deepEqual(r.out, []);
});

test("ASK does nothing while a program runs or the helper is not connected", () => {
  let r = go(Ask.start(), Object.assign({}, ready, { running: true }));
  assert.equal(r.s.st, "idle"); assert.deepEqual(r.out, []);
  r = go(Ask.start(), Object.assign({}, ready, { feed: false }));
  assert.equal(r.s.st, "idle"); assert.match(r.s.msg, /not connected/); assert.deepEqual(r.out, []);
  r = go(Ask.start(), Object.assign({}, ready, { text: "   " }));
  assert.deepEqual(r.out, []);
  r = go(thinking(), Object.assign({}, ready, { text: "again" }));  // one ask at a time
  assert.deepEqual(r.out, []);
});

test("start over clears the draft and a late answer is ignored", () => {
  let r = go(thinking(), { e: "start_over" });
  assert.equal(r.s.st, "idle");
  assert.deepEqual(r.out, [{ send: { t: "start_over" } }, { clear: true }]);
  r = go(r.s, { t: "answer", id: 1, program: "FORWARD 20\n", say: "late" });
  assert.deepEqual(r.out, []);
  assert.equal(r.s.st, "idle");
});

test("cannot shows the reason and no program", () => {
  const r = go(thinking(), { t: "cannot", id: 1, say: "I can't climb stairs." });
  assert.equal(r.s.st, "idle"); assert.equal(r.s.msg, "I can't climb stairs."); assert.deepEqual(r.out, []);
});

test("ask_failed says why", () => {
  const r = go(thinking(), { t: "ask_failed", id: 1, why: "no model set up" });
  assert.equal(r.s.st, "idle"); assert.match(r.s.msg, /no model set up/);
});

test("an answer to another id is ignored", () => {
  const r = go(thinking(), { t: "answer", id: 7, program: "X\n", say: "?" });
  assert.equal(r.s.st, "thinking"); assert.deepEqual(r.out, []);
});

test("the run's end ends the ask", () => {
  const run = go(answered(), { e: "checked", ok: true, text: "FORWARD 20\n", diags: [] }).s;
  assert.equal(go(run, { e: "ended" }).s.st, "idle");
});

test("the feed closing while thinking ends the ask", () => {
  const r = go(thinking(), { e: "feed_closed" });
  assert.equal(r.s.st, "idle"); assert.match(r.s.msg, /not connected/);
});

test("the feed is wanted while an ask is under way", () => {
  assert.equal(Ask.wantsFeed(Ask.start()), false);
  assert.equal(Ask.wantsFeed(thinking()), true);
  assert.equal(Ask.wantsFeed(answered()), true);
});

test("wire applies the steps through the page's hands", () => {
  const did = [];
  const h = {
    send: (m) => { did.push(["send", m.t]); return true; },
    draft: (t) => did.push(["draft", t]), run: () => did.push(["run"]), clear: () => did.push(["clear"]),
    show: (s) => did.push(["show", s.st])
  };
  const a = Ask.wire(h);
  a.ev(ready);
  a.ev({ t: "answer", id: 1, program: "FORWARD 20\n", say: "ok" });
  a.ev({ e: "checked", ok: true, text: "FORWARD 20\n", diags: [] });
  assert.deepEqual(did.filter((d) => d[0] !== "show"), [["send", "ask"], ["draft", "FORWARD 20\n"], ["run"]]);
  assert.equal(a.state().st, "running");
});

// ---- final review fixes (I1, I2): no stuck state, never a late surprise run
const T = 1000000;
function at(ev, now) { return Object.assign({ now: now }, ev); }

test("an answer with CRLF line ends still runs on its clean check", () => {
  let r = go(thinking(), { t: "answer", id: 1, program: "FORWARD 20\r\nRIGHT 90\r\n", say: "ok" });
  assert.deepEqual(r.out, [{ draft: "FORWARD 20\nRIGHT 90\n" }]);
  r = go(r.s, { e: "checked", ok: true, text: "FORWARD 20\nRIGHT 90\n", diags: [] });
  assert.deepEqual(r.out, [{ run: true }]);
});

test("a check of other text ends the ask and never runs - not even when the draft is checked later", () => {
  let r = go(answered(), { e: "checked", ok: true, text: "FORWARD 99\n", diags: [] });
  assert.equal(r.s.st, "idle"); assert.match(r.s.msg, /changed/); assert.deepEqual(r.out, []);
  r = go(r.s, { e: "checked", ok: true, text: "FORWARD 20\n", diags: [] });  // the draft reopened minutes later
  assert.deepEqual(r.out, []);
});

test("a check that never comes back ends the ask after a few seconds", () => {
  let s = go(at(ready, T), at({}, T)).s;
  s = go(Ask.start(), at(ready, T)).s;
  s = go(s, at({ t: "answer", id: 1, program: "FORWARD 20\n", say: "ok" }, T + 1000)).s;
  assert.equal(go(s, { e: "tick", now: T + 1000 + Ask.CHECK_MS - 1 }).s.st, "checking");
  const r = go(s, { e: "tick", now: T + 1000 + Ask.CHECK_MS + 1 });
  assert.equal(r.s.st, "idle"); assert.deepEqual(r.out, []);
  assert.deepEqual(go(r.s, { e: "checked", ok: true, text: "FORWARD 20\n", diags: [] }).out, []);
});

test("thinking ends on the page's own deadline", () => {
  const s = go(Ask.start(), at(ready, T)).s;
  assert.equal(go(s, { e: "tick", now: T + Ask.THINK_MS - 1 }).s.st, "thinking");
  const r = go(s, { e: "tick", now: T + Ask.THINK_MS + 1 });
  assert.equal(r.s.st, "idle"); assert.match(r.s.msg, /no answer/);
});

test("an answer the page cannot take now (busy) ends the ask without a run", () => {
  const did = [];
  const a = Ask.wire({ send: () => true, draft: () => false, run: () => did.push("run"), clear: () => {}, show: () => {} });
  a.ev(ready);
  a.ev({ t: "answer", id: 1, program: "FORWARD 20\n", say: "ok" });
  assert.equal(a.state().st, "idle"); assert.match(a.state().msg, /busy/);
  a.ev({ e: "checked", ok: true, text: "FORWARD 20\n", diags: [] });
  assert.deepEqual(did, []);
});

test("wire shows only on a change", () => {
  let shown = 0;
  const a = Ask.wire({ send: () => true, draft: () => true, run: () => {}, clear: () => {}, show: () => { shown++; } });
  a.ev({ e: "tick", now: T }); a.ev({ e: "tick", now: T + 100 });
  assert.equal(shown, 0);
  a.ev(at(ready, T));
  assert.equal(shown, 1);
});

test("once someone has asked, the page keeps the feed (follow-ups keep their history)", () => {
  const s = go(go(thinking(), { t: "cannot", id: 1, say: "no" }).s, {}).s;
  assert.equal(s.st, "idle");
  assert.equal(Ask.wantsFeed(s), true);
  assert.equal(Ask.wantsFeed(go(s, { e: "start_over" }).s), false);
});
