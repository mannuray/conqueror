// Ask the tank on /logo (Tank Logo LLD §32, Spec 13): a request goes to the AI engine on its feed, the answer
// becomes the AI draft, the tank checks it and it runs - only when the clean check is of the draft's own text.
// Pure states (Node tests them, node --test firmware/esp32/web/test/ask.test.js) and a small wiring for the page.
var Ask = (function () {
  var NOT_CONNECTED = "The AI helper is not connected - start it on the laptop.";
  var MISTAKE = "I wrote this but it has a mistake - can you fix it?";
  var CHANGED = "You changed it - press RUN when it is ready.";
  var CHECK_MS = 8000, THINK_MS = 20000;  // the page's own deadlines (final review I2): never a stuck ask

  function start() { return { st: "idle", id: 0, draft: null, fixed: false, msg: "", since: 0, used: false }; }
  function copy(s) { return { st: s.st, id: s.id, draft: s.draft, fixed: s.fixed, msg: s.msg, since: s.since, used: s.used }; }
  function busy(s) { return s.st === "thinking" || s.st === "checking" || s.st === "fixing" || s.st === "running"; }

  // ev: {e: ask|checked|ended|start_over|feed_closed} from the page, or the feed's {t: answer|cannot|ask_failed}.
  // -> {s, out: [{send: msg} | {draft: text} | {run: true} | {clear: true}]}
  function step(s0, ev) {
    var s = copy(s0), out = [], k = ev.e || ev.t, was = s0.st;
    if (k === "ask") {
      var text = String(ev.text || "").trim();
      if (!text || busy(s) || ev.running) return { s: s, out: out };
      if (!ev.feed) { s.msg = NOT_CONNECTED; return { s: s, out: out }; }
      s.id += 1; s.st = "thinking"; s.fixed = false; s.msg = "thinking…"; s.used = true;
      out.push({ send: { t: "ask", id: s.id, text: text, base: ev.base || null, lib: !!ev.lib } });
    } else if (k === "answer" || k === "cannot" || k === "ask_failed") {
      if (ev.id !== s.id || (s.st !== "thinking" && s.st !== "fixing")) return { s: s0, out: out };  // late or not ours
      if (k === "answer") { s.st = "checking"; s.draft = String(ev.program).replace(/\r\n?/g, "\n"); s.msg = ev.say || ""; out.push({ draft: s.draft }); }
      else if (k === "cannot") { s.st = "idle"; s.msg = ev.say || ""; }
      else { s.st = "idle"; s.msg = "I couldn't think of a program: " + (ev.why || "try again") + "."; }
    } else if (k === "checked") {
      if (s.st !== "checking") return { s: s0, out: out };
      if (ev.text !== s.draft) { s.st = "idle"; s.msg = CHANGED; }  // another text was checked: this ask is over, no run
      else if (ev.ok) { s.st = "running"; out.push({ run: true }); }
      else if (!s.fixed) { s.st = "fixing"; s.fixed = true; s.msg = "fixing a mistake…"; out.push({ send: { t: "fix", id: s.id, diags: (ev.diags || []).slice(0, 20) } }); }
      else { s.st = "idle"; s.msg = MISTAKE; }
    } else if (k === "ended") {
      if (s.st === "running") s.st = "idle";
    } else if (k === "start_over") {
      s.id += 1; s.st = "idle"; s.draft = null; s.fixed = false; s.msg = ""; s.used = false;  // the next id: late answers are not ours
      out.push({ send: { t: "start_over" } }); out.push({ clear: true });
    } else if (k === "tick") {  // the page's deadlines
      var limit = s.st === "checking" ? CHECK_MS : s.st === "thinking" || s.st === "fixing" ? THINK_MS : 0;
      if (limit && ev.now - s.since > limit) { s.st = "idle"; s.msg = s0.st === "checking" ? "The tank did not check it - press RUN to try." : "I couldn't think of a program: no answer."; }
    } else if (k === "busy") {  // the page could not take the answer (a program runs or loads)
      if (s.st === "checking") { s.st = "idle"; s.msg = "The tank was busy - ask again when it is free."; }
    } else if (k === "feed_closed") {
      if (s.st === "thinking" || s.st === "fixing") { s.st = "idle"; s.msg = NOT_CONNECTED; }
    }
    if (s.st !== was && ev.now != null) s.since = ev.now;
    return { s: s, out: out };
  }
  // The feed stays open once someone asked on this page (its follow-ups keep their history) until start over,
  // even with the camera hidden (Tank Logo LLD §32.3, final review I1).
  function wantsFeed(s) { return busy(s) || s.used; }

  // h: {send(msg) -> bool, draft(text), run(), clear(), show(state)} - the page's hands.
  function wire(h) {
    var s = start();
    function ev(e) {
      if (e.now == null) e = Object.assign({ now: Date.now() }, e);
      var before = s, r = step(s, e);
      s = r.s;
      r.out.forEach(function (o) {
        if (o.send && !h.send(o.send)) s = step(s, { e: "feed_closed", now: e.now }).s;
        if (o.draft != null && h.draft(o.draft) === false) s = step(s, { e: "busy", now: e.now }).s;
        if (o.run) h.run();
        if (o.clear) h.clear();
      });
      if (s.st !== before.st || s.msg !== before.msg) h.show(s);
    }
    return { ev: ev, state: function () { return s; }, wantsFeed: function () { return wantsFeed(s); } };
  }

  return { start: start, step: step, wantsFeed: wantsFeed, wire: wire, CHECK_MS: CHECK_MS, THINK_MS: THINK_MS };
})();
if (typeof module !== "undefined") module.exports = Ask;
