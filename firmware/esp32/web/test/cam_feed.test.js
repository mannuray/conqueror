// The shared camera code of /ai and /logo (Tank Logo LLD §30, Plan C1).
// Run: node --test firmware/esp32/web/test/cam_feed.test.js
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const C = require("../cam_feed.js");

function frame(header, cam, depth) {
  const head = Buffer.from(JSON.stringify(Object.assign({}, header, { cam: cam.length, depth: depth ? depth.length : 0 })));
  const len = Buffer.alloc(4);
  len.writeUInt32BE(head.length, 0);
  const b = Buffer.concat([len, head, Buffer.from(cam), Buffer.from(depth || [])]);
  return b.buffer.slice(b.byteOffset, b.byteOffset + b.length);
}

// A canvas context that records what is drawn.
function fakeCtx() {
  const calls = [];
  const ctx = {
    calls, lineWidth: 1, strokeStyle: "", fillStyle: "", font: "",
    strokeRect(x, y, w, h) { calls.push({ op: "stroke", x, y, w, h, lineWidth: this.lineWidth, strokeStyle: this.strokeStyle }); },
    fillRect(x, y, w, h) { calls.push({ op: "fillRect", x, y, w, h }); },
    fillText(t, x, y) { calls.push({ op: "text", t, x, y }); },
    measureText(t) { return { width: t.length * 6 }; }
  };
  return ctx;
}
const COLS = { thing: "T", person: "P", tag: "G" };

test("splitFrame and headText read a frame (moved from ai.js)", () => {
  const f = frame({ seq: 3, boxes: [["toy", 0.9, 100, 100, 100, 100]] }, [0xff, 0xd8, 1], null);
  const s = C.splitFrame(f, C.headText(f));
  assert.equal(s.header.seq, 3);
  assert.deepEqual(Array.from(s.cam), [0xff, 0xd8, 1]);
  assert.equal(s.depth, null);
  assert.equal(C.headText(new ArrayBuffer(2)), null);
});

test("boxRect scales 0..1000 to the canvas", () => {
  assert.deepEqual(C.boxRect(["toy", 0.9, 100, 500, 250, 100], 640, 480), { word: "toy", score: 0.9, x: 64, y: 240, w: 160, h: 48 });
});

test("boxLabel says the word and how sure, in per cent", () => {
  assert.equal(C.boxLabel(["ball", 0.823, 0, 0, 1, 1]), "ball 82 %");
  assert.equal(C.boxLabel(["person", 1, 0, 0, 1, 1]), "person 100 %");
  assert.equal(C.boxLabel(["toy", 0.005, 0, 0, 1, 1]), "toy 1 %");
});

test("isWant is the running word's thing", () => {
  assert.equal(C.isWant(["ball", 0.9, 0, 0, 1, 1], "ball"), true);
  assert.equal(C.isWant(["ball", 0.9, 0, 0, 1, 1], "person"), false);
  assert.equal(C.isWant(["ball", 0.9, 0, 0, 1, 1], null), false);
});

test("labelY keeps a label inside the picture at the top edge", () => {
  assert.equal(C.labelY({ y: 40 }), 37);
  assert.equal(C.labelY({ y: 5 }), 16);
});

test("drawBoxes with no boxes draws nothing", () => {
  const ctx = fakeCtx();
  C.drawBoxes(ctx, undefined, 640, 480, null, COLS);
  C.drawBoxes(ctx, [], 640, 480, null, COLS);
  assert.equal(ctx.calls.length, 0);
});

test("drawBoxes draws the wanted box thick and a person in the person ink", () => {
  const ctx = fakeCtx();
  C.drawBoxes(ctx, [["ball", 0.8, 100, 100, 100, 100], ["person", 0.7, 500, 100, 200, 600]], 640, 480, "ball", COLS);
  const strokes = ctx.calls.filter((c) => c.op === "stroke");
  assert.equal(strokes.length, 2);
  assert.equal(strokes[0].lineWidth, 4);
  assert.equal(strokes[0].strokeStyle, "T");
  assert.equal(strokes[1].lineWidth, 2);
  assert.equal(strokes[1].strokeStyle, "P");
  assert.deepEqual(ctx.calls.filter((c) => c.op === "text").map((c) => c.t), ["ball 80 %", "person 70 %"]);
});

test("camSource: the feed once it says hello, the tank stream when it goes", () => {
  assert.equal(C.camSource("tank", "feed_open"), "feed");
  for (const ev of ["feed_closed", "ai_at_null", "ai_at_bad"]) {
    assert.equal(C.camSource("feed", ev), "tank", ev);
    assert.equal(C.camSource("tank", ev), "tank", ev);
  }
  assert.equal(C.camSource("feed", "other"), "feed");
});

test("feedWanted: only a seen camera, a known helper and a version the page speaks", () => {
  const url = "ws://192.168.31.87:8770/feed";
  assert.equal(C.feedWanted(false, url, C.PROTO), false);  // HIDE closes the feed
  assert.equal(C.feedWanted(true, null, C.PROTO), false);
  assert.equal(C.feedWanted(true, url, C.PROTO + 1), false);
  assert.equal(C.feedWanted(true, url, C.PROTO), true);
});

test("viewFrom: CLEAN only when chosen, AI otherwise", () => {
  assert.equal(C.viewFrom("clean"), "clean");
  for (const v of [null, "ai", "x"]) assert.equal(C.viewFrom(v), "ai");
});

// A WebSocket stand-in: the test plays the engine.
class FakeWS {
  constructor(url) { this.url = url; this.closed = false; FakeWS.last = this; }
  close() { this.closed = true; if (this.onclose) this.onclose(); }
}

test("open: hello in a known version, status, frames and the close reach the page", () => {
  const got = [];
  const s = C.open("ws://x:8770/feed", {
    hello: () => got.push("hello"), status: (m) => got.push("status " + m.word),
    frame: (b) => got.push("frame " + b.byteLength), close: () => got.push("close")
  }, FakeWS);
  assert.equal(s.binaryType, "arraybuffer");
  s.onmessage({ data: JSON.stringify({ t: "hello", proto: C.PROTO }) });
  s.onmessage({ data: JSON.stringify({ t: "status", word: "ball" }) });
  s.onmessage({ data: new ArrayBuffer(8) });
  s.onmessage({ data: "not json" });
  s.close();
  assert.deepEqual(got, ["hello", "status ball", "frame 8", "close"]);
});

test("open: a hello in another version closes the socket, no hello and no close (M2: no reconnect)", () => {
  const got = [];
  const s = C.open("ws://x", { hello: () => got.push("hello"), close: () => got.push("close") }, FakeWS);
  s.onmessage({ data: JSON.stringify({ t: "hello", proto: C.PROTO + 1 }) });
  assert.equal(s.closed, true);
  assert.deepEqual(got, []);
});

test("shut: closes without telling the page", () => {
  const got = [];
  const s = C.open("ws://x", { close: () => got.push("close") }, FakeWS);
  C.shut(s);
  assert.equal(s.closed, true);
  assert.deepEqual(got, []);
  C.shut(null);  // nothing open: nothing to do
});

function mapFrame() {
  const head = Buffer.from(JSON.stringify({ kind: "map", cam: 0, depth: 0 }));
  const len = Buffer.alloc(4); len.writeUInt32BE(head.length, 0);
  const b = Buffer.concat([len, head]);
  return b.buffer.slice(b.byteOffset, b.byteOffset + b.length);
}

test("decoder: one picture at a time, the newest waiting, maps and broken frames skipped", async () => {
  const shown = [], pending = [];
  const decode = (bytes) => new Promise((res) => pending.push(() => res("pic" + bytes.length)));
  const take = C.decoder((pic, boxes) => shown.push([pic, boxes.length]), decode);
  take(frame({ boxes: [["ball", 0.9, 0, 0, 1, 1]] }, [1], null));
  take(frame({}, [1, 2], null));        // waits
  take(frame({}, [1, 2, 3], null));     // replaces the waiting one
  take(mapFrame());                     // never a picture
  take(new ArrayBuffer(2));             // broken: skipped
  pending.shift()();
  await new Promise((r) => setTimeout(r, 0));
  pending.shift()();
  await new Promise((r) => setTimeout(r, 0));
  assert.deepEqual(shown, [["pic1", 1], ["pic3", 0]]);
  assert.equal(pending.length, 0);
});

// Plan C1 final review minors (design-notes §299).
test("decoder: a picture whose drawing throws does not stop the next ones (M1)", async () => {
  const shown = [];
  let first = true;
  const take = C.decoder((pic) => { if (first) { first = false; throw new Error("draw"); } shown.push(pic); },
    (bytes) => Promise.resolve("pic" + bytes.length));
  take(frame({}, [1], null));
  await new Promise((r) => setTimeout(r, 0));
  take(frame({}, [1, 2], null));
  await new Promise((r) => setTimeout(r, 0));
  assert.deepEqual(shown, ["pic2"]);
});

test("open: a hello in another version tells the page once and never reconnects through close (M2)", () => {
  const got = [];
  const s = C.open("ws://x", { bad: (m) => got.push("bad " + m.proto), close: () => got.push("close") }, FakeWS);
  s.onmessage({ data: JSON.stringify({ t: "hello", proto: C.PROTO + 1 }) });
  assert.equal(s.closed, true);
  assert.deepEqual(got, ["bad " + (C.PROTO + 1)]);
});

test("watch: a feed silent for over 3 s is shut and the page told it closed (M3)", () => {
  const got = [];
  const s = C.open("ws://x", { close: () => got.push("close") }, FakeWS, () => 1000);
  assert.equal(C.watch(s, 3900), false);
  s.onmessage({ data: JSON.stringify({ t: "status" }) });  // any message counts
  assert.equal(C.watch(s, 3900), false);
  assert.equal(C.watch(s, 4100), true);
  assert.equal(s.closed, true);
  assert.deepEqual(got, ["close"]);
  assert.equal(C.watch(null, 9999), false);
});

test("open: the feed's other text messages reach on.text (Ask, Tank Logo LLD §32)", () => {
  const got = [];
  const s = C.open("ws://x", { status: () => got.push("status"), text: (m) => got.push(m.t + " " + m.id) }, FakeWS);
  s.onmessage({ data: JSON.stringify({ t: "status", word: null }) });
  s.onmessage({ data: JSON.stringify({ t: "answer", id: 3, program: "FORWARD 1", say: "ok" }) });
  s.onmessage({ data: JSON.stringify({ t: "ask_failed", id: 4, why: "busy" }) });
  assert.deepEqual(got, ["status", "answer 3", "ask_failed 4"]);
});
