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

bool Mapper::ask() {
  m_out.kind = ActKind::kAsk;
  m_out.ask_q = static_cast<AskQ>(m_e.sub);
  return engineInputs(engineWord(m_out.ask_q));
}

bool Mapper::skill() {
  m_out.kind = ActKind::kSkill;
  m_out.skill = static_cast<SkillKind>(m_e.sub);
  return engineInputs(engineWord(m_out.skill));
}

// An engine word's inputs into the Action, one wire key at a time (Tank Logo LLD §29.10): a thing (the person for
// the game words; SEE? / HOWFAR may ask about the person in a game), a spot, GOTO's place, SETXY's two numbers, a
// number into its slot (LOOKSTILL's seconds as ms). False when one is refused.
bool Mapper::engineInputs(const gen::EngineWord& w) {
  const gen::WordSpec& spec = gen::kWords[m_word];
  uint8_t in = 0;
  for (uint8_t i = 0; i < w.n_keys; ++i) {
    const gen::WireKey k = w.keys[i];
    const gen::InType type = spec.inputs[in].type;
    int32_t a = 0, b = 0;
    bool ok = true;
    if (k == gen::WireKey::kThing) ok = type == gen::InType::kPerson ? person(in) : thing(in, w.game);
    else if (type == gen::InType::kSpot) ok = spot(in);
    else if (type == gen::InType::kPlace) ok = place(in);
    else if (k == gen::WireKey::kTo) {  // SETXY: x then y
      ok = number(in, a) && number(static_cast<uint8_t>(in + 1), b);
      m_out.x_cm = static_cast<int16_t>(whole(a));
      m_out.y_cm = static_cast<int16_t>(whole(b));
      ++in;
    } else {
      ok = number(in, a);
      setNumber(k, a);
    }
    if (!ok) return false;
    ++in;
  }
  return true;
}

// A number key's slot (s / cm / deg / pan: whole; ms: the seconds in 1/1000).
void Mapper::setNumber(gen::WireKey k, int32_t milli) {
  switch (k) {  // VARIANT POINT: the number keys (words.yaml wire: send)
    case gen::WireKey::kS: m_out.seconds = static_cast<uint16_t>(whole(milli)); break;
    case gen::WireKey::kCm: m_out.cm = static_cast<uint8_t>(whole(milli)); break;
    case gen::WireKey::kDeg: m_out.spin_deg = static_cast<int16_t>(whole(milli)); break;
    case gen::WireKey::kPan: m_out.pan_deg = static_cast<int16_t>(whole(milli)); break;
    default: m_out.ms = static_cast<uint32_t>(milli); break;  // kMs
  }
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

// FAIL code thing (the built-in library only, Tank Logo LLD §31.5): the run ends with the code, the thing and the
// calling line in its message (the library has no line markers: the line is the child's).
bool Mapper::libFail() {
  char thing[40] = "", line[8];
  if (m_e.args[1].tag == VTag::kWord) {
    uint16_t len = 0;
    const char* s = m_p.wordText(m_e.args[1].n, len);
    snprintf(thing, sizeof thing, "%.*s", static_cast<int>(len), s);
  }
  snprintf(line, sizeof line, "%u", static_cast<unsigned>(m_e.line));
  const uint16_t code = static_cast<uint16_t>(whole(m_e.args[0].n));
  if (code == 7024 && m_p.handles_obstacles) {  // the child's BLOCKED? rule (owner §279.3): BLOCKED? is TRUE, on
    m_out.kind = ActKind::kNone;
    return true;
  }
  const DiagArg a[] = {{"thing", thing}, {"line", line}};
  return fail(code, a, 2);
}

bool Mapper::libMark() {
  m_out.kind = m_e.kind == EffectKind::kLibEnter ? ActKind::kLibEnter : ActKind::kLibLeave;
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
