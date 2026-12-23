/* The camera code /ai and /logo share (Tank Logo LLD §30, Plan C1): the AI feed's frames, the boxes on a picture
   and their labels. Plain functions, no DOM, so Node can test them (node --test firmware/esp32/web/test/
   cam_feed.test.js). pack_web.py puts this file into both pages at their CAMFEED marker. */
var CamFeed = (function () {
  "use strict";

  var PROTO = 1;  // the AI feed's version these pages speak (AI engine LLD §22.2)
  function protoOk(n) { return n === PROTO; }

  // One frame from the engine: a 4-byte big-endian header length, the header JSON, the camera JPEG, the depth JPEG,
  // then the class picture zlib-packed when the header has marks [w, h, n] (AI engine LLD §26.2, final review I1).
  // text: the header already decoded (headText), so a frame's header is read once (review E-B5).
  function splitFrame(buf, text) {
    if (buf.byteLength < 4) throw new Error("short frame");
    var n = new DataView(buf).getUint32(0);
    if (4 + n > buf.byteLength) throw new Error("short frame");
    var header = JSON.parse(text != null ? text : new TextDecoder().decode(new Uint8Array(buf, 4, n)));
    var at = 4 + n, cam = header.cam | 0, depth = header.depth | 0, m = header.marks;
    var mz = m ? m[2] | 0 : 0, mw = m ? m[0] | 0 : 0, mh = m ? m[1] | 0 : 0;
    if (at + cam + depth + mz > buf.byteLength) throw new Error("short frame");
    var marksOk = mz > 0 && mw > 0 && mh > 0 && mw * mh <= 65536;  // 160 x 120 cells at VGA; a size no engine sends: no marks (M4)
    return {
      header: header,
      cam: new Uint8Array(buf, at, cam),
      depth: depth ? new Uint8Array(buf, at + cam, depth) : null,
      marks: marksOk ? { w: mw, h: mh, z: new Uint8Array(buf, at + cam + depth, mz) } : null
    };
  }

  // A binary feed message's header text (a camera frame's or a map's), or null.
  function headText(buf) {
    if (buf.byteLength < 4) return null;
    var n = new DataView(buf).getUint32(0);
    if (4 + n > buf.byteLength) return null;
    try { return new TextDecoder().decode(new Uint8Array(buf, 4, n)); } catch (e) { return null; }
  }

  // A box [word, score, x, y, w, h] (0..1000 of the picture) in canvas pixels.
  function boxRect(b, cw, ch) {
    return { word: b[0], score: b[1], x: Math.round(b[2] * cw / 1000), y: Math.round(b[3] * ch / 1000),
             w: Math.round(b[4] * cw / 1000), h: Math.round(b[5] * ch / 1000) };
  }
  // "ball 82 %": the word and how sure the AI is (owner 2026-12-18: the number teaches that it can be unsure).
  function boxLabel(b) { return b[0] + " " + Math.round(b[1] * 100) + " %"; }
  // The thing the running word is after (the feed's status.word) is drawn thick.
  function isWant(b, want) { return want != null && b[0] === want; }
  // The label's baseline: above the box, or inside it when the box touches the top of the picture.
  function labelY(r) { return r.y >= 14 ? r.y - 3 : r.y + 11; }

  // cols: {thing, person, tag} - the page's colours from its CSS (R28)
  function drawBoxes(ctx, boxes, w, h, want, cols) {
    if (!boxes || !boxes.length) return;
    ctx.font = "11px monospace";
    boxes.forEach(function (b) {
      var r = boxRect(b, w, h), ink = cols[r.word === "person" ? "person" : "thing"], tag = boxLabel(b), ty = labelY(r);
      ctx.lineWidth = isWant(b, want) ? 4 : 2;
      ctx.strokeStyle = ink; ctx.strokeRect(r.x, r.y, r.w, r.h);
      ctx.fillStyle = cols.tag; ctx.fillRect(r.x, ty - 11, ctx.measureText(tag).width + 6, 14);
      ctx.fillStyle = ink; ctx.fillText(tag, r.x + 3, ty);
    });
  }

  // /logo's camera source (Tank Logo LLD §30.2): the feed once it says hello, the tank's :81 stream otherwise.
  function camSource(state, ev) {
    if (ev === "feed_open") return "feed";
    if (ev === "feed_closed" || ev === "ai_at_null" || ev === "ai_at_bad") return "tank";
    return state;
  }
  // The feed is open only while the camera can be seen (HIDE closes it) and the helper speaks this page's version.
  function feedWanted(seen, url, proto) { return seen && !!url && protoOk(proto); }
  function viewFrom(saved) { return saved === "clean" ? "clean" : "ai"; }

  // The AI feed's socket (AI engine LLD §22): on = {hello, bad, status, text, frame, close}, each optional. A hello in
  // another version shuts it and calls bad (not close: no reconnecting to it). WS: the WebSocket class and now: the
  // clock (stand-ins in the tests).
  var SILENT_MS = 3000;  // the engine sends status every 0.1 s: this long without a message is a dead link
  function open(url, on, WS, now) {
    var s = new (WS || WebSocket)(url);
    s.binaryType = "arraybuffer";
    s.cqOn = on; s.cqNow = now || Date.now; s.cqAt = s.cqNow();
    s.onmessage = function (e) {
      s.cqAt = s.cqNow();
      if (typeof e.data !== "string") { if (on.frame) on.frame(e.data); return; }
      var m; try { m = JSON.parse(e.data); } catch (x) { return; }
      if (m.t === "hello") { if (!protoOk(m.proto)) { shut(s); if (on.bad) on.bad(m); } else if (on.hello) on.hello(m); }
      else if (m.t === "status") { if (on.status) on.status(m); }
      else if (on.text) on.text(m);  // answers to the page's asks (Ask, Tank Logo LLD §32)
    };
    s.onclose = function () { if (on.close) on.close(); };
    s.onerror = function () { s.close(); };
    return s;
  }
  // A feed silent for SILENT_MS (a laptop gone from WiFi without closing) is shut and the page told it closed.
  function watch(s, t) {
    if (!s || t - s.cqAt <= SILENT_MS) return false;
    shut(s);
    if (s.cqOn.close) s.cqOn.close();
    return true;
  }
  // Closed by the page itself: its handlers go first, so the close tells nobody.
  function shut(s) {
    if (!s) return;
    s.onmessage = s.onclose = s.onerror = null;
    try { s.close(); } catch (x) { /* closing */ }
  }
  // Camera frames to pictures, one decoding at a time; a frame that comes meanwhile waits, a newer one replaces it
  // (review E-B5); map frames and broken ones are skipped. show(picture, boxes); decode(jpegBytes) -> Promise.
  function decoder(show, decode) {
    decode = decode || function (b) { return createImageBitmap(new Blob([b], { type: "image/jpeg" })); };
    var busy = false, waiting = null;
    function take(buf) {
      var hd = headText(buf), f;
      if (!hd || hd.indexOf('"kind":"map"') >= 0) return;
      if (busy) { waiting = buf; return; }
      try { f = splitFrame(buf, hd); } catch (x) { return; }
      busy = true;
      // a picture that does not decode, or whose drawing throws, is skipped - never leaves `busy` set
      decode(f.cam).then(function (pic) { show(pic, f.header.boxes || []); }).catch(function () { /* skipped */ })
        .then(function () { busy = false; var w = waiting; waiting = null; if (w) take(w); });
    }
    return take;
  }

  return {
    open: open, shut: shut, watch: watch, decoder: decoder,
    PROTO: PROTO, protoOk: protoOk, camSource: camSource, feedWanted: feedWanted, viewFrom: viewFrom, splitFrame: splitFrame, headText: headText, boxRect: boxRect, boxLabel: boxLabel,
    isWant: isWant, labelY: labelY, drawBoxes: drawBoxes
  };
})();
if (typeof module !== "undefined") module.exports = CamFeed;
