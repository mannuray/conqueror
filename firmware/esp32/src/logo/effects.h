// Tank Logo effects → what the tank does (LLD §10): units and signs of the bridge's motion service (cm, 0.01°,
// + = left like the tank's yaw), run-time ranges and types (7012 / 7025 / 7029, ARC too tight 7022), colours,
// sounds, LOOK angles and notes from the generated tables. Pure; the RunController carries the Action out.
#pragma once

#include <stddef.h>
#include <stdint.h>

#include "logo/notes.h"
#include "logo/odometry.h"
#include "logo/program.h"
#include "logo/vm.h"

namespace cq {
namespace logo {

enum class ActKind : uint8_t {
  kNone, kMove, kTurn, kArc, kPivot, kHome, kSpeed, kWait, kLed, kBeep, kSound, kTone, kLook, kLookHome, kSay,
  kUntilStart, kTick, kGo, kHold,  // kGo: drive on at speed_pct; kHold: stop it (Tank Logo LLD §22)
  kAsk,    // SEE? / HOWFAR / POS … / RULEOUT / MISSED: the host asks the laptop (ask_q + thing or spot); the answer
           // comes back to the runner
  kSkill,  // FIND / WANDER / EXPLORE / SETXY / the moves GOTO … CHECK / FACE / ESCAPE / FOLLOW: the laptop drives
  kArea,   // AREA n: a setting kept by the runner (area_m); nothing for the host to do
  kLaunch,  // LAUNCH: the runner starts the second part at `entry` (Tank Logo LLD §26.4)
  kLookFor,  // LOOKFOR: a setting kept by the runner (look_for, "" = none; Tank Logo LLD §29.6)
  kLibEnter, kLibLeave  // a public library word starts / ends: the runner keeps the child's ENDED and LOOKFOR (§31.5)
};

// LIB_ENTER / LIB_LEAVE, and kNone (a FAIL 7024 that goes on with BLOCKED?): the runner's own (Tank Logo LLD §31.5).
inline bool isLibraryMark(ActKind k) {
  return k == ActKind::kLibEnter || k == ActKind::kLibLeave || k == ActKind::kNone;
}

// What each action is (bridge LLD R41, review F7): one row per kind, read everywhere the bridge asks. The sets
// differ on purpose - HOLD is carried by the motion layer but the sim does not refuse it (a skill sends a HOLD
// first); TURN and HOME need no encoders; ASK RULEOUT / MISSED are main-only by their question, in mainOnly().
struct ActTraits {
  bool body;       // the motion service carries it out and the program waits for its end
  bool carried;    // the motion layer carries it out (body + GO / HOLD)
  bool counted;    // needs the encoders (a counted drive)
  bool main_only;  // only the main program (a LAUNCH part may not)
  bool sim_body;   // moves the body itself: the sim refuses it (body + GO)
  bool timed;      // the runner waits it out by its clock (WAIT, PLAY's tune, a WAIT UNTIL tick)
};
inline constexpr ActTraits kActTraits[] = {
    // body carried counted main sim timed
    {false, false, false, false, false, false},  // kNone
    {true, true, true, true, true, false},       // kMove
    {true, true, false, true, true, false},      // kTurn
    {true, true, true, true, true, false},       // kArc
    {true, true, true, true, true, false},       // kPivot
    {true, true, false, true, true, false},      // kHome
    {false, false, false, true, false, false},   // kSpeed
    {false, false, false, false, false, true},   // kWait
    {false, false, false, false, false, false},  // kLed
    {false, false, false, false, false, false},  // kBeep
    {false, false, false, false, false, false},  // kSound
    {false, false, false, false, false, true},   // kTone
    {false, false, false, true, false, false},   // kLook
    {false, false, false, true, false, false},   // kLookHome
    {false, false, false, false, false, false},  // kSay
    {false, false, false, false, false, false},  // kUntilStart
    {false, false, false, false, false, true},   // kTick
    {false, true, true, true, true, false},      // kGo
    {false, true, false, true, false, false},    // kHold
    {false, false, false, false, false, false},  // kAsk (RULEOUT / MISSED: mainOnly)
    {false, false, false, true, false, false},   // kSkill
    {false, false, false, true, false, false},   // kArea
    {false, false, false, false, false, false},  // kLaunch
    {false, false, false, true, false, false},   // kLookFor
    {false, false, false, false, false, false},  // kLibEnter
    {false, false, false, false, false, false},  // kLibLeave
};
static_assert(sizeof(kActTraits) / sizeof(kActTraits[0]) == static_cast<size_t>(ActKind::kLibLeave) + 1,
              "a row for every ActKind");
constexpr const ActTraits& traits(ActKind k) { return kActTraits[static_cast<uint8_t>(k)]; }

// The actions the motion service carries out (the program waits for their end).
inline bool waitsForMotion(ActKind k) { return traits(k).body; }

struct Action {
  ActKind kind = ActKind::kNone;
  uint16_t line = 0;
  int16_t dist_cm = 0;       // kMove: + forward
  int32_t delta_cdeg = 0;    // kTurn / kArc / kPivot: + = left (the tank's yaw convention); Logo's RIGHT is -
  uint16_t radius_cm = 0;    // kArc
  uint8_t speed_pct = 40;    // the motion's speed; kSpeed: the new SPEED
  bool speed_moved = false;  // kArc: SPEED was moved into the radius's band (a note for the page)
  uint32_t ms = 0;           // kWait; kTone: the whole tune; kSkill LOOKSTILL: how long to look
  uint8_t r = 0, g = 0, b = 0;         // kLed
  uint8_t sound_id = 0;                // kSound: protocol SoundId (presets.sound order + 1)
  int16_t pan_deg = 0, tilt_deg = 0;   // kLook: from the centre, right / up = +; kSkill LOOKSTILL: pan
  uint8_t n_notes = 0;                 // kTone
  Note notes[NoteReader::kMaxNotes];
  char text[128] = "";                 // kSay
  // The AI words (Tank Logo LLD §24.2, §29). Spots are in the run's frame (x right, y ahead of where it started),
  // the engine's (Tank Logo LLD §29.5).
  AskQ ask_q = AskQ::kSee;             // kAsk
  SkillKind skill = SkillKind::kFind;  // kSkill
  char thing[25] = "";                 // kAsk / kSkill FIND, FACE, ESCAPE, FOLLOW: the thing's / person's word, lower case
  uint16_t seconds = 0;                // kSkill WANDER, FOLLOW, GOTO.FOR
  uint8_t cm = 0;                      // kSkill ESCAPE (20-100), GOTO.NEAR (20-150), APPROACH (28-100)
  uint16_t entry = 0;                  // kLaunch
  int16_t x_cm = 0, y_cm = 0;          // kSkill SETXY; a spot (Tank Logo LLD §29.2): GOTO*, CHECK, INAREA?, FREE?, RULEOUT, MISSED
  bool by_place = false;               // kSkill GOTO: to the place named in `thing`, not to x / y
  char look_for[25] = "";              // kSkill (a move) / kLookFor: the LOOKFOR thing, "" = none
  int16_t spin_deg = 0;                // kSkill SPIN: right +
  uint8_t area_m = 0;                  // kArea: the new radius (0 = none); the engine keeps it (skill_area)
};

// An engine word's number key as sent and written (Tank Logo LLD §29.10): s / cm / deg / pan / ms; 0 for the others.
inline long wireNumber(const Action& a, gen::WireKey k) {
  switch (k) {
    case gen::WireKey::kS: return a.seconds;
    case gen::WireKey::kCm: return a.cm;
    case gen::WireKey::kDeg: return a.spin_deg;
    case gen::WireKey::kPan: return a.pan_deg;
    case gen::WireKey::kMs: return static_cast<long>(a.ms);
    default: return 0;
  }
}

struct MapState {
  uint8_t speed_pct = 40;  // SPEED (words.yaml default)
  const char* word = nullptr;  // while a library word runs: its name, for the messages (Plan S2 follow-up)
};

// One effect → one Action. False: refused at run time, `err` says why (with the effect's line).
bool mapEffect(const Effect& e, const Program& p, const MapState& st, Action& out, RunError& err);

// The Action in Logo terms, as logo/spec/tests/running.yaml writes it ("FORWARD 50", "RIGHT 90", "LED 0 255 0" …);
// "" for an internal tick.
void actionText(const Action& a, char* out, size_t cap);

}  // namespace logo
}  // namespace cq
