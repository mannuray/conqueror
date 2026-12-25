// The Tank Logo types the wire carries (review S-B5, design-notes §288): what a skill word or question is, how a skill
// ended, a move's end word. Dependency-free (only the generated word table), so core/ (the page protocol) reads and
// writes them without including the runner (logo/run_controller.h) - core and logo no longer include each other.
#pragma once

#include <stdint.h>

#include "logo/generated/words.h"

namespace cq {
namespace logo {

// The engine words (Tank Logo LLD §29.10): SkillKind / AskQ and one generated EngineWord each (gen::kSkills /
// gen::kAsks) - the wire name, the keys, run / look_for / asks_game. SEE? / HOWFAR first, then the engine words' questions.
using AskQ = gen::AskQ;
using SkillKind = gen::SkillKind;
constexpr const gen::EngineWord& engineWord(AskQ q) { return gen::kAsks[static_cast<uint8_t>(q)]; }
constexpr const gen::EngineWord& engineWord(SkillKind k) { return gen::kSkills[static_cast<uint8_t>(k)]; }
// The engine words' questions carry the run: a 1 s answer, a list or an ack
constexpr bool isMapAsk(AskQ q) { return engineWord(q).run; }
// FACE / ESCAPE / FOLLOW: the word table's game flag (every person word is one, Tank Logo LLD §27.10)
constexpr bool isGameWord(SkillKind k) { return gen::kWords[engineWord(k).word].game; }
// A move carries the LOOKFOR thing; the new moves (no value) end through ENDED, never the program for not getting
// there (Tank Logo LLD §29.3); LOOKSTILL / CHECK give a value.
constexpr bool carriesLookFor(SkillKind k) { return engineWord(k).look_for; }
constexpr bool givesValue(SkillKind k) { return engineWord(k).value; }
constexpr bool isNewMove(SkillKind k) { return carriesLookFor(k) && !givesValue(k); }
// SEE? / INAREA? / FREE? / OUTSIDE?: a question answered TRUE / FALSE - its name ends in ? (one rule from the word
// table, not a list kept by hand: OUTSIDE?, Plan S2, was missed by three such lists)
constexpr bool endsInQuestionMark(const char* s) {
  const char* last = s;
  for (; *s != '\0'; ++s) last = s;
  return *last == '?';
}
constexpr bool isYesNo(AskQ q) { return endsInQuestionMark(gen::kWords[engineWord(q).word].name); }
// The question gives a list (POS / WHERE / MAYBES …): a map question that gives a value, not a yes / no one
constexpr bool givesList(AskQ q) { return isMapAsk(q) && engineWord(q).value && !isYesNo(q); }
static_assert(isYesNo(AskQ::kSee) && isYesNo(AskQ::kOutside) && !isYesNo(AskQ::kHowfar) && !isYesNo(AskQ::kRuleout),
              "the yes / no questions");
static_assert(givesList(AskQ::kMaybes) && !givesList(AskQ::kFree) && !givesList(AskQ::kMissed), "the list questions");

// The word sends this key (its row's keys)
constexpr bool hasKey(const gen::EngineWord& w, gen::WireKey key) {
  return (w.n_keys > 0 && w.keys[0] == key) || (w.n_keys > 1 && w.keys[1] == key);
}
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
