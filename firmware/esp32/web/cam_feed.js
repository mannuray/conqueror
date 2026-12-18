/* The camera code /ai and /logo share (Tank Logo LLD §30, Plan C1): the AI feed's frames, the boxes on a picture
   and their labels. Plain functions, no DOM, so Node can test them (node --test firmware/esp32/web/test/
   cam_feed.test.js). pack_web.py puts this file into both pages in place of <!--CQ:CAMFEED-->. */
var CamFeed = (function () {
  "use strict";

  var MAX_MARKS = 65536;  // cells: 160 x 120 at VGA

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
    var marksOk = mz > 0 && mw > 0 && mh > 0 && mw * mh <= MAX_MARKS;  // a size no engine sends: no marks (M4)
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
      var r = boxRect(b, w, h), ink = r.word === "person" ? cols.person : cols.thing, tag = boxLabel(b), ty = labelY(r);
      ctx.lineWidth = isWant(b, want) ? 4 : 2;
      ctx.strokeStyle = ink; ctx.strokeRect(r.x, r.y, r.w, r.h);
      ctx.fillStyle = cols.tag; ctx.fillRect(r.x, ty - 11, ctx.measureText(tag).width + 6, 14);
      ctx.fillStyle = ink; ctx.fillText(tag, r.x + 3, ty);
    });
  }

  return {
    MAX_MARKS: MAX_MARKS, splitFrame: splitFrame, headText: headText, boxRect: boxRect, boxLabel: boxLabel,
    isWant: isWant, labelY: labelY, drawBoxes: drawBoxes
  };
})();
if (typeof module !== "undefined") module.exports = CamFeed;
