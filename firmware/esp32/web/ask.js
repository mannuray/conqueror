// Ask the tank on /logo (Tank Logo LLD §32, Spec 13): a request goes to the AI engine on its feed, the answer
// becomes the AI draft, the tank checks it and it runs - only when the clean check is of the draft's own text.
// Pure states (Node tests them, node --test firmware/esp32/web/test/ask.test.js) and a small wiring for the page.
var Ask = (function () {
  var NOT_CONNECTED = "The AI helper is not connected - start it on the laptop.";
  var MISTAKE = "I wrote this but it has a mistake - can you fix it?";

  function start() { return { st: "idle", id: 0, draft: null, fixed: false, msg: "" }; }
  function copy(s) { return { st: s.st, id: s.id, draft: s.draft, fixed: s.fixed, msg: s.msg }; }
  function busy(s) { return s.st === "thinking" || s.st === "checking" || s.st === "fixing" || s.st === "running"; }

  // ev: {e: ask|checked|ended|start_over|feed_closed} from the page, or the feed's {t: answer|cannot|ask_failed}.
  // -> {s, out: [{send: msg} | {draft: text} | {run: true} | {clear: true}]}
  function step(s0, ev) {
    var s = copy(s0), out = [], k = ev.e || ev.t;
    if (k === "ask") {
      var text = String(ev.text || "").trim();
      if (!text || busy(s) || ev.running) return { s: s, out: out };
      if (!ev.feed) { s.msg = NOT_CONNECTED; return { s: s, out: out }; }
      s.id += 1; s.st = "thinking"; s.fixed = false; s.msg = "thinking…";
      out.push({ send: { t: "ask", id: s.id, text: text, base: ev.base || null, lib: !!ev.lib } });
    } else if (k === "answer" || k === "cannot" || k === "ask_failed") {
      if (ev.id !== s.id || (s.st !== "thinking" && s.st !== "fixing")) return { s: s0, out: out };  // late or not ours
      if (k === "answer") { s.st = "checking"; s.draft = String(ev.program); s.msg = ev.say || ""; out.push({ draft: s.draft }); }
      else if (k === "cannot") { s.st = "idle"; s.msg = ev.say || ""; }
      else { s.st = "idle"; s.msg = "I couldn't think of a program: " + (ev.why || "try again") + "."; }
    } else if (k === "checked") {
      if (s.st !== "checking" || ev.text !== s.draft) return { s: s0, out: out };  // another program's check: never run
      if (ev.ok) { s.st = "running"; out.push({ run: true }); }
      else if (!s.fixed) { s.st = "fixing"; s.fixed = true; s.msg = "fixing a mistake…"; out.push({ send: { t: "fix", id: s.id, diags: (ev.diags || []).slice(0, 20) } }); }
      else { s.st = "idle"; s.msg = MISTAKE; }
    } else if (k === "ended") {
      if (s.st === "running") s.st = "idle";
    } else if (k === "start_over") {
      s.id += 1; s.st = "idle"; s.draft = null; s.fixed = false; s.msg = "";  // the next id: late answers are not ours
      out.push({ send: { t: "start_over" } }); out.push({ clear: true });
    } else if (k === "feed_closed") {
      if (s.st === "thinking" || s.st === "fixing") { s.st = "idle"; s.msg = NOT_CONNECTED; }
    }
    return { s: s, out: out };
  }
  // The feed stays open while an ask is under way, even with the camera hidden (Tank Logo LLD §32.3).
  function wantsFeed(s) { return busy(s); }

  // h: {send(msg) -> bool, draft(text), run(), clear(), show(state)} - the page's hands.
  function wire(h) {
    var s = start();
    function ev(e) {
      var r = step(s, e);
      s = r.s;
      r.out.forEach(function (o) {
        if (o.send && !h.send(o.send)) s = step(s, { e: "feed_closed" }).s;
        if (o.draft != null) h.draft(o.draft);
        if (o.run) h.run();
        if (o.clear) h.clear();
      });
      h.show(s);
    }
    return { ev: ev, state: function () { return s; }, wantsFeed: function () { return wantsFeed(s); } };
  }

  return { start: start, step: step, wantsFeed: wantsFeed, wire: wire };
})();
if (typeof module !== "undefined") module.exports = Ask;
