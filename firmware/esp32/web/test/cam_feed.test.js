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
