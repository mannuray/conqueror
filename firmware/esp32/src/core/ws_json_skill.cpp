// The skill server's messages (bridge LLD R26.2).
#include "core/ws_json_skill.h"

#include <stdio.h>

#include "core/ws_json.h"
#include "core/ws_json_util.h"

namespace cq {
namespace core {
using namespace detail;
namespace gen = logo::gen;

namespace {

const char* const kEndWhy[] = {"stop", "deadman", "page", "owner", "ended", "caught"};

// An engine word's arguments as `,"key":value…` from its generated row (Tank Logo LLD §29.10): a thing (escaped), a
// spot `[x,y]` (GOTO by name: `"place":"door"`), a number; then a move's `"look_for"` when one is on.
int wireKey(char* out, size_t cap, gen::WireKey k, const logo::Action& a) {
  char esc[56];
  const char* key = gen::kWireKeys[static_cast<uint8_t>(k)];
  if (k == gen::WireKey::kThing || (k == gen::WireKey::kTo && a.by_place)) {
    jsonEscape(esc, sizeof esc, a.thing);
    return snprintf(out, cap, ",\"%s\":\"%s\"", k == gen::WireKey::kThing ? key : "place", esc);
  }
  if (k == gen::WireKey::kTo || k == gen::WireKey::kAt) return snprintf(out, cap, ",\"%s\":[%d,%d]", key, a.x_cm, a.y_cm);
  return snprintf(out, cap, ",\"%s\":%ld", key, logo::wireNumber(a, k));
}

size_t wireArgs(char* out, size_t cap, const gen::EngineWord& w, const logo::Action& a) {
  size_t n = 0;
  out[0] = '\0';
  for (uint8_t i = 0; i < w.n_keys && n < cap; ++i) {
    const int m = wireKey(out + n, cap - n, w.keys[i], a);
    n += m > 0 ? static_cast<size_t>(m) : 0;
  }
  if (w.look_for && a.look_for[0] != '\0' && n < cap) {
    char esc[56];
    jsonEscape(esc, sizeof esc, a.look_for);
    snprintf(out + n, cap - n, ",\"look_for\":\"%s\"", esc);
  }
  return n;
}

// `,"run":n` for a word that carries the run frame, else nothing.
void runArg(char* out, size_t cap, const gen::EngineWord& w, uint16_t run) {
  if (w.run) snprintf(out, cap, ",\"run\":%u", static_cast<unsigned>(run));
  else out[0] = '\0';
}

}  // namespace

size_t jsonSkillAsk(char* out, size_t cap, int32_t id, logo::AskQ q, const char* thing, bool game) {
  logo::Action a;
  a.ask_q = q;
  snprintf(a.thing, sizeof a.thing, "%s", thing);
  return jsonSkillAsk(out, cap, id, a, 0, game);
}

// {"t":"skill_ask","id":n[,"run":n],"q":…, its arguments[,"game":true]} (bridge LLD R35.2, R36.1)
size_t jsonSkillAsk(char* out, size_t cap, int32_t id, const logo::Action& a, uint16_t run, bool game) {
  const gen::EngineWord& w = logo::engineWord(a.ask_q);
  char arg[128], r[16];
  wireArgs(arg, sizeof arg, w, a);
  runArg(r, sizeof r, w, run);
  return fmt(out, cap, "{\"t\":\"skill_ask\",\"id\":%ld%s,\"q\":\"%s\"%s%s}", static_cast<long>(id), r, w.wire, arg,
             w.asks_game && game ? ",\"game\":true" : "");
}

// {"t":"skill_start","id":n[,"run":n],"skill":…, its arguments[,"look_for":…]} (bridge LLD R26.2, R35.2, R36.1)
size_t jsonSkillStart(char* out, size_t cap, int32_t id, const logo::Action& a, uint16_t run) {
  const gen::EngineWord& w = logo::engineWord(a.skill);
  char arg[160], r[16];
  wireArgs(arg, sizeof arg, w, a);
  runArg(r, sizeof r, w, run);
  return fmt(out, cap, "{\"t\":\"skill_start\",\"id\":%ld%s,\"skill\":\"%s\"%s}", static_cast<long>(id), r, w.wire,
             arg);
}

size_t jsonSkillRun(char* out, size_t cap, uint16_t run) {
  return fmt(out, cap, "{\"t\":\"skill_run\",\"run\":%u}", static_cast<unsigned>(run));
}

size_t jsonSkillLook(char* out, size_t cap, uint16_t run, const char* thing) {
  char t[64];
  jsonEscape(t, sizeof t, thing);
  return fmt(out, cap, "{\"t\":\"skill_look\",\"run\":%u,\"thing\":\"%s\"}", static_cast<unsigned>(run), t);
}

size_t jsonSkillArea(char* out, size_t cap, uint16_t run, uint8_t r_m) {
  return fmt(out, cap, "{\"t\":\"skill_area\",\"run\":%u,\"r_m\":%u}", static_cast<unsigned>(run),
             static_cast<unsigned>(r_m));
}

size_t jsonSkillAskBackOk(char* out, size_t cap, int32_t id, int16_t cm) {
  return fmt(out, cap, "{\"t\":\"skill_ask\",\"id\":%ld,\"q\":\"back_ok\",\"cm\":%d}", static_cast<long>(id),
             static_cast<int>(cm));
}

size_t jsonGame(char* out, size_t cap, bool on) {
  return fmt(out, cap, "{\"t\":\"game\",\"on\":%s}", on ? "true" : "false");
}

size_t jsonGameEvent(char* out, size_t cap, uint32_t seq, uint32_t tank_ms, GameState s, uint16_t caught) {
  static const char* const kStates[] = {"off", "arming", "playing", "caught", "held"};
  return fmt(out, cap, "{\"t\":\"ev\",\"seq\":%lu,\"tank_ms\":%lu,\"kind\":\"game\",\"state\":\"%s\",\"caught\":%u}",
             static_cast<unsigned long>(seq), static_cast<unsigned long>(tank_ms), kStates[static_cast<uint8_t>(s)],
             static_cast<unsigned>(caught));
}

size_t jsonSkillEnd(char* out, size_t cap, int32_t id, LeaseEnd why) {
  return fmt(out, cap, "{\"t\":\"skill_end\",\"id\":%ld,\"why\":\"%s\"}", static_cast<long>(id),
             kEndWhy[static_cast<uint8_t>(why)]);
}

}  // namespace core
}  // namespace cq
