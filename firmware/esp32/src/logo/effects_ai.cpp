// The AI words, the engine words and the game words into Actions (Tank Logo LLD §24.2, §27, §29.2): a thing, a
// person, a spot, the questions, the skills, the moves, AREA and LOOKFOR.
#include <stdio.h>
#include <string.h>

#include "logo/effects_mapper.h"
#include "logo/list_pool.h"
#include "logo/words.h"

namespace cq {
namespace logo {
namespace detail {

// A word input into m_out.thing: lower case, at most 24 bytes (longer: 7053, no thing or person is that long).
bool Mapper::word(uint8_t i, const char* type) {
  if (m_e.args[i].tag != VTag::kWord) return typeError(i, type);
  uint16_t len = 0;
  const char* s = m_p.wordText(m_e.args[i].n, len);
  if (len == 0) {  // an empty word is not a thing (an empty {value} would drop the whole message)
    const DiagArg a[] = {{"word", gen::kWords[m_word].name}, {"type", "a thing"}, {"value", "an empty word"}};
    return fail(7012, a, 3);
  }
  if (len >= sizeof m_out.thing) {
    char given[40];
    snprintf(given, sizeof given, "%.*s", static_cast<int>(len < 36 ? len : 36), s);
    const DiagArg a[] = {{"thing", given}};
    return fail(7053, a, 1);
  }
  for (uint16_t k = 0; k < len; ++k) {
    m_out.thing[k] = (s[k] >= 'A' && s[k] <= 'Z') ? static_cast<char>(s[k] + 32) : s[k];
  }
  m_out.thing[len] = '\0';
  return true;
}

// A thing (a quoted one was checked; a computed one is here). The person is never one, but SEE? / HOWFAR in a game.
bool Mapper::thing(uint8_t i, bool ask) {
  if (!word(i, "a thing")) return false;
  if (!isPersonWord(m_out.thing) || (ask && m_p.game)) return true;
  const DiagArg a[] = {{"thing", m_out.thing}};
  return fail(7053, a, 1);
}

// The game's person (FACE / ESCAPE / FOLLOW): one of words.yaml's person_words, else 7062.
bool Mapper::person(uint8_t i) {
  if (!word(i, "a person")) return false;
  return isPersonWord(m_out.thing) || fail(7062, nullptr, 0);
}

// A spot (Tank Logo LLD §29.2): a list of exactly two numbers, each -1000..1000 cm, rounded as SETXY - else 7067.
bool Mapper::spot(uint8_t i) {
  const Value v = m_e.args[i];
  int32_t xy[2] = {0, 0};
  uint32_t n = 0;
  if (v.tag == VTag::kList) {
    ListCursor cur = ListCursor::at(v);
    Value item;
    while (cur.step(m_p, m_p.pool, item) && n < 3) {
      if (n == 2 || item.tag != VTag::kNum) n = 3;  // too many / not a number
      else if (item.n <= -1000500 || item.n >= 1000500) n = 3;  // rounds beyond +-1000 cm, as SETXY (review M5)
      else xy[n++] = item.n;
    }
  }
  if (n != 2) {
    const DiagArg a[] = {{"word", gen::kWords[m_word].name}};
    return fail(7067, a, 1);
  }
  m_out.x_cm = static_cast<int16_t>(whole(xy[0]));
  m_out.y_cm = static_cast<int16_t>(whole(xy[1]));
  return true;
}

// GOTO's input: a non-empty word names a place on the map (the engine looks it up, 7068), anything else is a spot.
bool Mapper::place(uint8_t i) {
  uint16_t len = 0;
  if (m_e.args[i].tag != VTag::kWord || (m_p.wordText(m_e.args[i].n, len), len == 0)) return spot(i);
  m_out.by_place = true;
  return word(i, "a place");
}

// The question's input (Tank Logo LLD §29.2): SEE? / HOWFAR a thing (a person in a game); WHERE / REMEMBER / MAYBES /
// GLIMPSES a thing, never a person; INAREA? / FREE? / RULEOUT / MISSED a spot; POS / UNSEEN / EDGES / WANDERSPOT none.
bool Mapper::ask() {
  m_out.kind = ActKind::kAsk;
  m_out.ask_q = static_cast<AskQ>(m_e.sub);
  if (m_out.ask_q == AskQ::kSee || m_out.ask_q == AskQ::kHowfar) return thing(0, true);
  return inputs(nullptr);
}

// The inputs as words.yaml types them: a thing, a spot, a place, numbers (into milli[i]). False when one is refused.
bool Mapper::inputs(int32_t* milli) {
  const gen::WordSpec& w = gen::kWords[m_word];
  bool ok = true;
  for (uint8_t i = 0; ok && i < w.n_inputs; ++i) {
    switch (w.inputs[i].type) {  // VARIANT POINT: the engine words' input types
      case gen::InType::kSpot: ok = spot(i); break;
      case gen::InType::kPlace: ok = place(i); break;
      case gen::InType::kNumber: ok = number(i, milli[i]); break;
      default: ok = thing(i);  // kThing
    }
  }
  return ok;
}

bool Mapper::skill() {
  int32_t a = 0, b = 0;
  m_out.kind = ActKind::kSkill;
  m_out.skill = static_cast<SkillKind>(m_e.sub);
  if (isGameWord(m_out.skill)) return gameSkill();
  if (m_out.skill >= SkillKind::kGoto) return moveSkill();
  switch (m_out.skill) {  // VARIANT POINT: skills
    case SkillKind::kFind: return thing(0);
    case SkillKind::kWander:
      if (!number(0, a)) return false;
      m_out.seconds = static_cast<uint16_t>(whole(a));
      return true;
    case SkillKind::kSetxy:
      if (!number(0, a) || !number(1, b)) return false;
      m_out.x_cm = static_cast<int16_t>(whole(a));
      m_out.y_cm = static_cast<int16_t>(whole(b));
      return true;
    default: return true;  // EXPLORE
  }
}

// The person, then ESCAPE's cm or FOLLOW's seconds (Tank Logo LLD §27.1).
bool Mapper::gameSkill() {
  int32_t n = 0;
  if (!person(0) || (m_out.skill != SkillKind::kFace && !number(1, n))) return false;
  if (m_out.skill == SkillKind::kEscape) m_out.cm = static_cast<uint8_t>(whole(n));
  if (m_out.skill == SkillKind::kFollow) m_out.seconds = static_cast<uint16_t>(whole(n));
  return true;
}

// The new moves' inputs (Tank Logo LLD §29.2); the LOOKFOR thing is the runner's to add.
bool Mapper::moveSkill() {
  int32_t n[2] = {0, 0};
  if (!inputs(n)) return false;
  switch (m_out.skill) {  // VARIANT POINT: the moves' numbers
    case SkillKind::kGotoNear: case SkillKind::kApproach: m_out.cm = static_cast<uint8_t>(whole(n[1])); break;
    case SkillKind::kGotoFor: m_out.seconds = static_cast<uint16_t>(whole(n[1])); break;
    case SkillKind::kSpin: m_out.spin_deg = static_cast<int16_t>(whole(n[0])); break;
    case SkillKind::kLookStill:
      m_out.pan_deg = static_cast<int16_t>(whole(n[0]));
      m_out.ms = static_cast<uint32_t>(n[1]);  // seconds in 1/1000 = ms
      break;
    default: break;  // GOTO, CHECK: no number
  }
  return true;
}

// LOOKFOR thing (never a person, 7053); LOOKFOR " clears it.
bool Mapper::lookFor() {
  m_out.kind = ActKind::kLookFor;
  uint16_t len = 0;
  if (m_e.args[0].tag == VTag::kWord && (m_p.wordText(m_e.args[0].n, len), len == 0)) return true;
  if (!thing(0)) return false;
  memcpy(m_out.look_for, m_out.thing, sizeof m_out.look_for);
  m_out.thing[0] = '\0';
  return true;
}

bool Mapper::area() {
  int32_t m = 0;
  if (!number(0, m)) return false;
  m_out.kind = ActKind::kArea;
  m_out.area_m = static_cast<uint8_t>(m > 0 && whole(m) == 0 ? 1 : whole(m));  // never 0 by rounding
  return true;
}

}  // namespace detail
}  // namespace logo
}  // namespace cq
