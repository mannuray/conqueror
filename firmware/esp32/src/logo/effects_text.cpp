// Actions in Logo terms (logo/spec/tests/running.yaml): what the tank was asked to do, without fd, ids or units.
#include <stdio.h>
#include <string.h>

#include "logo/effects.h"
#include "logo/generated/words.h"

namespace cq {
namespace logo {
namespace {

void deg(int32_t cdeg, char* out, size_t cap) { formatMilli((cdeg < 0 ? -cdeg : cdeg) * 10, out, cap); }
const char* side(int32_t cdeg) { return cdeg < 0 ? "RIGHT" : "LEFT"; }

void tone(const Action& a, char* out, size_t cap) {
  snprintf(out, cap, "PLAY");
  for (uint8_t i = 0; i < a.n_notes; ++i) {
    char one[16];
    snprintf(one, sizeof one, " %u/%u", static_cast<unsigned>(a.notes[i].hz), static_cast<unsigned>(a.notes[i].ms));
    strncat(out, one, cap - strlen(out) - 1);
  }
}

void motion(const Action& a, char* out, size_t cap) {
  char d[16];
  deg(a.delta_cdeg, d, sizeof d);
  if (a.kind == ActKind::kMove) {
    snprintf(out, cap, "%s %d", a.dist_cm < 0 ? "BACK" : "FORWARD", a.dist_cm < 0 ? -a.dist_cm : a.dist_cm);
  } else if (a.kind == ActKind::kTurn) {
    snprintf(out, cap, "%s %s", side(a.delta_cdeg), d);
  } else if (a.kind == ActKind::kArc) {
    snprintf(out, cap, "ARC %s %s %u", side(a.delta_cdeg), d, a.radius_cm);
  } else {
    snprintf(out, cap, "PIVOT %s %s", side(a.delta_cdeg), d);
  }
}

void plain(const char* s, char* out, size_t cap) { snprintf(out, cap, "%s", s); }
void none(const Action&, char* out, size_t cap) { plain("", out, cap); }
void home(const Action&, char* out, size_t cap) { plain("HOME", out, cap); }
void beep(const Action&, char* out, size_t cap) { plain("BEEP", out, cap); }
void lookHome(const Action&, char* out, size_t cap) { plain("LOOK HOME", out, cap); }
void untilStart(const Action&, char* out, size_t cap) { plain("WAIT-UNTIL", out, cap); }
void wait(const Action& a, char* out, size_t cap) {
  char s[16];
  formatMilli(static_cast<int32_t>(a.ms), s, sizeof s);
  snprintf(out, cap, "WAIT %s", s);
}
void speed(const Action& a, char* out, size_t cap) { snprintf(out, cap, "SPEED %u", a.speed_pct); }
void led(const Action& a, char* out, size_t cap) { snprintf(out, cap, "LED %u %u %u", a.r, a.g, a.b); }
void sound(const Action& a, char* out, size_t cap) { snprintf(out, cap, "SOUND %s", gen::kSounds[a.sound_id - 1]); }
void look(const Action& a, char* out, size_t cap) { snprintf(out, cap, "LOOK %d %d", a.pan_deg, a.tilt_deg); }
void say(const Action& a, char* out, size_t cap) { snprintf(out, cap, "SAY %s", a.text); }
void go(const Action&, char* out, size_t cap) { plain("GO", out, cap); }
void hold(const Action&, char* out, size_t cap) { plain("HOLD", out, cap); }

// SEE? ball / MAYBES ball / FREE? 30 50 / POS (Tank Logo LLD §29.2): the word, then its thing or spot
void ask(const Action& a, char* out, size_t cap) {
  const char* w = effectWord(EffectKind::kAsk, static_cast<uint8_t>(a.ask_q));
  switch (a.ask_q) {
    case AskQ::kPos: case AskQ::kUnseen: case AskQ::kEdges: case AskQ::kWanderspot:
      snprintf(out, cap, "%s", w);
      return;
    case AskQ::kInarea: case AskQ::kFree: case AskQ::kRuleout: case AskQ::kMissed:
      snprintf(out, cap, "%s %d %d", w, a.x_cm, a.y_cm);
      return;
    default:
      snprintf(out, cap, "%s %s", w, a.thing);
  }
}
void area(const Action& a, char* out, size_t cap) { snprintf(out, cap, "AREA %u", a.area_m); }
// The new moves (Tank Logo LLD §29.2): GOTO 0 100 / GOTO door / GOTO.NEAR 10 20 50 / GOTO.FOR 10 20 5 /
// APPROACH ball 30 / SPIN 90 / LOOKSTILL 45 1000 (ms) / CHECK ball 10 20, then " LOOKFOR ball" when one is on.
void move(const Action& a, char* out, size_t cap) {
  switch (a.skill) {
    case SkillKind::kGoto:
      if (a.by_place) snprintf(out, cap, "GOTO %s", a.thing);
      else snprintf(out, cap, "GOTO %d %d", a.x_cm, a.y_cm);
      break;
    case SkillKind::kGotoNear: snprintf(out, cap, "GOTO.NEAR %d %d %u", a.x_cm, a.y_cm, a.cm); break;
    case SkillKind::kGotoFor: snprintf(out, cap, "GOTO.FOR %d %d %u", a.x_cm, a.y_cm, a.seconds); break;
    case SkillKind::kApproach: snprintf(out, cap, "APPROACH %s %u", a.thing, a.cm); break;
    case SkillKind::kSpin: snprintf(out, cap, "SPIN %d", a.spin_deg); break;
    case SkillKind::kLookStill: snprintf(out, cap, "LOOKSTILL %d %lu", a.pan_deg, static_cast<unsigned long>(a.ms)); break;
    default: snprintf(out, cap, "CHECK %s %d %d", a.thing, a.x_cm, a.y_cm); break;
  }
  if (a.look_for[0] == '\0') return;
  const size_t n = strlen(out);
  snprintf(out + n, cap - n, " LOOKFOR %s", a.look_for);
}

bool isMove(SkillKind k) { return k >= SkillKind::kGoto && !isGameWord(k); }

// " AREA 2 AT x y" (cm, the run's frame) when an AREA is on.
void areaText(const Action& a, char* out, size_t cap) {
  if (!a.has_area) return;
  const size_t n = strlen(out);
  snprintf(out + n, cap - n, " AREA %u AT %ld %ld", a.area_m, static_cast<long>(a.area_at.x_mm / 10),
           static_cast<long>(a.area_at.y_mm / 10));
}

// FIND ball / WANDER 10 / EXPLORE / SETXY 20 30, then the area; the new moves as move().
void skill(const Action& a, char* out, size_t cap) {
  if (isMove(a.skill)) {
    move(a, out, cap);
    return;
  }
  switch (a.skill) {
    case SkillKind::kFind: snprintf(out, cap, "FIND %s", a.thing); break;
    case SkillKind::kWander: snprintf(out, cap, "WANDER %u", a.seconds); break;
    case SkillKind::kExplore: snprintf(out, cap, "EXPLORE"); break;
    case SkillKind::kSetxy: snprintf(out, cap, "SETXY %d %d", a.x_cm, a.y_cm); break;
    case SkillKind::kFace: snprintf(out, cap, "FACE %s", a.thing); break;
    case SkillKind::kEscape: snprintf(out, cap, "ESCAPE %s %u", a.thing, a.cm); break;
    case SkillKind::kFollow: snprintf(out, cap, "FOLLOW %s %u", a.thing, a.seconds); break;
    default: break;
  }
  areaText(a, out, cap);
}

// LOOKFOR ball / LOOKFOR (cleared)
void lookFor(const Action& a, char* out, size_t cap) {
  snprintf(out, cap, a.look_for[0] != '\0' ? "LOOKFOR %s" : "LOOKFOR", a.look_for);
}

using TextFn = void (*)(const Action&, char*, size_t);
constexpr TextFn kText[] = {none, motion, motion, motion, motion, home,  speed, wait, led, beep, sound,
                            tone, look,   lookHome, say, untilStart, none, go, hold, ask, skill, area, none, lookFor};
static_assert(sizeof kText / sizeof kText[0] == static_cast<size_t>(ActKind::kLookFor) + 1, "one per ActKind");

}  // namespace

void actionText(const Action& a, char* out, size_t cap) { kText[static_cast<uint8_t>(a.kind)](a, out, cap); }

}  // namespace logo
}  // namespace cq
