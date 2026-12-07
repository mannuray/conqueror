// The skill server's messages (bridge LLD R26.2).
#include "core/ws_json_skill.h"

#include <stdio.h>

#include "core/ws_json.h"
#include "core/ws_json_util.h"

namespace cq {
namespace core {
using namespace detail;

namespace {

const char* const kSkillNames[] = {"find",     "wander", "explore",   "setxy", "goto", "goto_near", "goto_for",
                                   "approach", "spin",   "lookstill", "check", "face", "escape",    "follow"};
static_assert(sizeof kSkillNames / sizeof kSkillNames[0] == static_cast<size_t>(logo::SkillKind::kFollow) + 1,
              "one name per SkillKind; the game words are last (isGameWord)");
// The questions' names on the wire (bridge LLD R35.2), one per AskQ
const char* const kAskNames[] = {"see?",   "howfar", "pos",   "where", "inarea?",    "remember", "maybes",
                                 "glimpses", "unseen", "edges", "free?", "wanderspot", "ruleout",  "missed"};
static_assert(sizeof kAskNames / sizeof kAskNames[0] == static_cast<size_t>(logo::AskQ::kMissed) + 1, "one per AskQ");

// What a question carries: a thing, a spot ("at"), or nothing.
enum class AskArg : uint8_t { kNone, kThing, kAt };
constexpr AskArg kAskArgs[] = {AskArg::kThing, AskArg::kThing, AskArg::kNone,  AskArg::kThing, AskArg::kAt,
                               AskArg::kThing, AskArg::kThing, AskArg::kThing, AskArg::kNone,  AskArg::kNone,
                               AskArg::kAt,    AskArg::kNone,  AskArg::kAt,    AskArg::kAt};  // one per AskQ
static_assert(sizeof kAskArgs / sizeof kAskArgs[0] == static_cast<size_t>(logo::AskQ::kMissed) + 1, "one per AskQ");
AskArg askArg(logo::AskQ q) { return kAskArgs[static_cast<uint8_t>(q)]; }

// A new move's own arguments as `,"key":value…` (Tank Logo LLD §29.2, bridge LLD R35.2).
int moveArg(char* out, size_t cap, const logo::Action& a) {
  char thing[64];
  jsonEscape(thing, sizeof thing, a.thing);
  switch (a.skill) {
    case logo::SkillKind::kGoto:
      if (a.by_place) return snprintf(out, cap, ",\"place\":\"%s\"", thing);
      return snprintf(out, cap, ",\"to\":[%d,%d]", a.x_cm, a.y_cm);
    case logo::SkillKind::kGotoNear:
      return snprintf(out, cap, ",\"to\":[%d,%d],\"cm\":%u", a.x_cm, a.y_cm, a.cm);
    case logo::SkillKind::kGotoFor:
      return snprintf(out, cap, ",\"to\":[%d,%d],\"s\":%u", a.x_cm, a.y_cm, static_cast<unsigned>(a.seconds));
    case logo::SkillKind::kApproach:
      return snprintf(out, cap, ",\"thing\":\"%s\",\"cm\":%u", thing, a.cm);
    case logo::SkillKind::kSpin:
      return snprintf(out, cap, ",\"deg\":%d", a.spin_deg);
    case logo::SkillKind::kLookStill:
      return snprintf(out, cap, ",\"pan\":%d,\"ms\":%lu", a.pan_deg, static_cast<unsigned long>(a.ms));
    case logo::SkillKind::kCheck:
      return snprintf(out, cap, ",\"thing\":\"%s\",\"at\":[%d,%d]", thing, a.x_cm, a.y_cm);
    case logo::SkillKind::kSetxy:
      return snprintf(out, cap, ",\"to\":[%d,%d]", a.x_cm, a.y_cm);
    default:
      out[0] = '\0';
      return 0;
  }
}
const char* const kEndWhy[] = {"stop", "deadman", "page", "owner", "ended", "caught"};

// The game words: the person, then ESCAPE's cm or FOLLOW's seconds (bridge LLD R34.3).
int gameArg(char* out, size_t cap, const logo::Action& a) {
  char who[64];
  jsonEscape(who, sizeof who, a.thing);
  if (a.skill == logo::SkillKind::kEscape) return snprintf(out, cap, ",\"thing\":\"%s\",\"cm\":%u", who, a.cm);
  if (a.skill == logo::SkillKind::kFollow) {
    return snprintf(out, cap, ",\"thing\":\"%s\",\"s\":%u", who, static_cast<unsigned>(a.seconds));
  }
  return snprintf(out, cap, ",\"thing\":\"%s\"", who);
}

// The skill's own argument as `,"key":value` (nothing for explore).
int skillArg(char* out, size_t cap, const logo::Action& a, FwdLeft to) {
  char thing[64];
  if (logo::isGameWord(a.skill)) return gameArg(out, cap, a);
  switch (a.skill) {
    case logo::SkillKind::kFind:
      jsonEscape(thing, sizeof thing, a.thing);
      return snprintf(out, cap, ",\"thing\":\"%s\"", thing);
    case logo::SkillKind::kWander:
      return snprintf(out, cap, ",\"s\":%u", static_cast<unsigned>(a.seconds));
    case logo::SkillKind::kSetxy:
      return snprintf(out, cap, ",\"to\":{\"fwd_cm\":%d,\"left_cm\":%d}", to.fwd_cm, to.left_cm);
    default:
      out[0] = '\0';
      return 0;
  }
}

}  // namespace

size_t jsonSkillAsk(char* out, size_t cap, int32_t id, logo::AskQ q, const char* thing, bool game) {
  char t[64];
  jsonEscape(t, sizeof t, thing);
  return fmt(out, cap, "{\"t\":\"skill_ask\",\"id\":%ld,\"q\":\"%s\",\"thing\":\"%s\"%s}", static_cast<long>(id),
             q == logo::AskQ::kSee ? "see?" : "howfar", t, game ? ",\"game\":true" : "");
}

size_t jsonSkillStart(char* out, size_t cap, int32_t id, const logo::Action& a, FwdLeft to, FwdLeft area) {
  char arg[96], ar[80] = "";
  skillArg(arg, sizeof arg, a, to);
  if (a.has_area) {
    snprintf(ar, sizeof ar, ",\"area\":{\"r_m\":%u,\"fwd_cm\":%d,\"left_cm\":%d}", static_cast<unsigned>(a.area_m),
             area.fwd_cm, area.left_cm);
  }
  return fmt(out, cap, "{\"t\":\"skill_start\",\"id\":%ld,\"skill\":\"%s\"%s%s}", static_cast<long>(id),
             kSkillNames[static_cast<uint8_t>(a.skill)], arg, ar);
}

size_t jsonSkillAsk(char* out, size_t cap, int32_t id, const logo::Action& a, uint16_t run, bool game) {
  if (!logo::isMapAsk(a.ask_q)) return jsonSkillAsk(out, cap, id, a.ask_q, a.thing, game);
  char arg[64] = "";
  const AskArg k = askArg(a.ask_q);
  if (k == AskArg::kThing) {
    char t[56];
    jsonEscape(t, sizeof t, a.thing);
    snprintf(arg, sizeof arg, ",\"thing\":\"%s\"", t);
  } else if (k == AskArg::kAt) {
    snprintf(arg, sizeof arg, ",\"at\":[%d,%d]", a.x_cm, a.y_cm);
  }
  return fmt(out, cap, "{\"t\":\"skill_ask\",\"id\":%ld,\"run\":%u,\"q\":\"%s\"%s}", static_cast<long>(id),
             static_cast<unsigned>(run), kAskNames[static_cast<uint8_t>(a.ask_q)], arg);
}

size_t jsonSkillStart(char* out, size_t cap, int32_t id, const logo::Action& a, uint16_t run) {
  char arg[128], look[64] = "";
  const bool ours = a.skill >= logo::SkillKind::kGoto && !logo::isGameWord(a.skill);
  if (!ours && a.skill != logo::SkillKind::kSetxy) {
    skillArg(arg, sizeof arg, a, FwdLeft());
    return fmt(out, cap, "{\"t\":\"skill_start\",\"id\":%ld,\"skill\":\"%s\"%s}", static_cast<long>(id),
               kSkillNames[static_cast<uint8_t>(a.skill)], arg);
  }
  moveArg(arg, sizeof arg, a);
  if (ours && a.look_for[0] != '\0') {
    char t[56];
    jsonEscape(t, sizeof t, a.look_for);
    snprintf(look, sizeof look, ",\"look_for\":\"%s\"", t);
  }
  return fmt(out, cap, "{\"t\":\"skill_start\",\"id\":%ld,\"run\":%u,\"skill\":\"%s\"%s%s}", static_cast<long>(id),
             static_cast<unsigned>(run), kSkillNames[static_cast<uint8_t>(a.skill)], arg, look);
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
