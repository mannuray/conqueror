// The Tank Logo types the wire carries (review S-B5, design-notes §288): what a skill word or question is, how a skill
// ended, a move's end word. Dependency-free (only the generated word table), so core/ (the page protocol) reads and
// writes them without including the runner (logo/run_controller.h) - core and logo no longer include each other.
#pragma once

#include <stdint.h>

#include "logo/generated/words.h"

namespace cq {
namespace logo {

// SEE? / HOWFAR, then the engine words' questions (Tank Logo LLD §29.2); kMapFirst on: a 1 s answer, a list or an ack
enum class AskQ : uint8_t {
  kSee, kHowfar,
  kPos, kWhere, kInarea, kRemember, kMaybes, kGlimpses, kUnseen, kEdges, kFree, kWanderspot, kRuleout, kMissed
};
constexpr bool isMapAsk(AskQ q) { return q >= AskQ::kPos; }
// The game words come last (isGameWord), kFollow the last; the engine words' moves (Tank Logo LLD §29.2) before them.
enum class SkillKind : uint8_t {
  kFind, kWander, kExplore, kSetxy,
  kGoto, kGotoNear, kGotoFor, kApproach, kSpin, kLookStill, kCheck,
  kFace, kEscape, kFollow
};
constexpr bool isGameWord(SkillKind k) { return k >= SkillKind::kFace; }
// The new moves end through ENDED, never the program for not getting there (Tank Logo LLD §29.3)
constexpr bool isNewMove(SkillKind k) { return k >= SkillKind::kGoto && k <= SkillKind::kSpin; }
// How a skill ended on the laptop (Tank Logo LLD §24.2); tank-side endings come through onMotionEvent.
enum class SkillEnd : uint8_t { kDone, kNotFound, kLost, kOutsideArea, kNoWay, kBlocked, kUnknownThing, kStale, kLearning, kRefused, kCaught, kNoFrame, kNoPlace };
// skill_done's extras (Tank Logo LLD §29.3): a new move's end word, LOOKSTILL / CHECK's value.
struct MoveEnd {
  gen::EndWord ended = gen::EndWord::kNone;  // kNone: none sent (a done move is "done")
  bool has_value = false;
  bool value = false;
};

}  // namespace logo
}  // namespace cq
