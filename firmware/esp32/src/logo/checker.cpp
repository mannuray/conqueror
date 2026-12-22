#include "logo/checker.h"

#include <stdio.h>
#include <string.h>

#include "logo/generated/words.h"
#include "logo/notes.h"
#include "logo/words.h"

namespace cq {
namespace logo {
namespace {

void fmtMilli(int32_t m, char* out, size_t cap) {
  if (m % 1000 == 0) snprintf(out, cap, "%ld", static_cast<long>(m / 1000));
  else snprintf(out, cap, "%.3g", m / 1000.0);
}

bool templateInput(gen::InType t) { return t == gen::InType::kTemplate || t == gen::InType::kTemplateBlock; }

bool is(const char* a, const char* b) { return strcmp(a, b) == 0; }

// The statements that can be last in a procedure body (grammar.md §8).
struct TailStack {
  static constexpr uint8_t kCap = 64;
  Node* n[kCap];
  uint8_t ns = 0;
  void push(Node* x) {
    if (x != nullptr && ns < kCap) n[ns++] = x;
  }
};

// The last statements of IF / IFELSE blocks, and an OUTPUT of a call to our own word, are in tail position too.
void tailsOf(const Node* call, TailStack& st) {
  const char* name = gen::kWords[call->ref].name;
  if (is(name, "IF") && call->count == 2) {
    st.push(call->last->last);
  } else if (is(name, "IFELSE") && call->count == 3) {
    st.push(call->first->next->last);
    st.push(call->last->last);
  } else if (is(name, "OUTPUT") && call->first != nullptr && call->first->kind == NodeKind::kProcCall) {
    st.push(call->first);
  }
}

}  // namespace

void Checker::error(uint16_t code, uint16_t tok, const DiagArg* a, uint8_t n) {
  m_d.add(code, m_toks.t[tok].line, m_toks.t[tok].col, a, n);
}

void Checker::visitInput(const Node* n, int16_t def) {
  const Token& t = m_toks.t[n->tok];
  if (def >= 0) {
    const ProcInfo& p = m_p.proc(static_cast<uint8_t>(def));
    for (uint8_t k = 0; k < p.n_inputs; ++k) {
      const Token& in = m_toks.t[p.first_input_tok + k];
      if (in.len == t.len && editDistance(m_src + in.start, in.len, m_src + t.start, t.len) == 0) return;
    }
  }
  char name[40], sug[40] = "";
  snprintf(name, sizeof name, "%.*s", static_cast<int>(t.len - 1), m_src + t.start + 1);
  if (def >= 0) {
    const ProcInfo& p = m_p.proc(static_cast<uint8_t>(def));
    uint8_t best = 3;
    for (uint8_t k = 0; k < p.n_inputs; ++k) {
      const Token& in = m_toks.t[p.first_input_tok + k];
      const uint8_t d = editDistance(m_src + in.start + 1, static_cast<uint16_t>(in.len - 1), name,
                                     static_cast<uint16_t>(strlen(name)));
      if (d < best) { best = d; snprintf(sug, sizeof sug, "%.*s", static_cast<int>(in.len - 1), m_src + in.start + 1); }
    }
    if (best > 2) sug[0] = '\0';
  }
  const DiagArg a[] = {{"name", name}, {"suggestion", sug}};
  error(7009, n->tok, a, 2);
}

// 7020 (AI word), 7056 (the AI helper is learning a word), 7021 (needs encoders), then 7030 (a level-3 word reserved
// in v1): the first that applies.
void Checker::needsAndLevel(const gen::WordSpec& w, uint16_t tok, const Caps& caps) {
  const DiagArg wa[] = {{"word", w.name}};
  if ((w.needs & gen::kNeedAi) != 0 && !caps.ai) {
    error(7020, tok, wa, 1);
  } else if ((w.needs & gen::kNeedAi) != 0 && caps.ai_learning) {
    error(7056, tok, wa, 1);
  } else if ((w.needs & gen::kNeedEncoders) != 0 && !caps.encoders) {
    error(7021, tok, wa, 1);
  } else if (w.level == 3 && !is(w.name, "OUTPUT") && caps.version == 1) {
    error(7030, tok, wa, 1);
  }
}

// 7069: FAIL outside the library, or in it with a code not in fail_codes; 7070: FIND? with the switch off
// (Tank Logo LLD §31.2).
void Checker::libraryWords(const gen::WordSpec& w, const Node* call, const Caps& caps) {
  const DiagArg wa[] = {{"word", w.name}};
  if (w.needs_library && !caps.library && !m_p.library()) error(7070, call->tok, wa, 1);
  if (!w.library_only) return;
  if (!m_p.library()) return error(7069, call->tok, wa, 1);
  const Node* code = call->first;
  if (!failCode(code)) error(7069, code != nullptr ? code->tok : call->tok, wa, 1);
}

// FAIL's code: a written number in words.yaml's fail_codes.
bool Checker::failCode(const Node* code) {
  if (code == nullptr || code->kind != NodeKind::kNumber) return false;
  for (uint8_t k = 0; k < gen::kFailCodeCount; ++k) {
    if (code->milli == static_cast<int32_t>(gen::kFailCodes[k]) * 1000) return true;
  }
  return false;
}

void Checker::visitCall(Node* n, int16_t def, const Caps& caps, CheckResult& r) {
  const gen::WordSpec& w = gen::kWords[n->ref];
  needsAndLevel(w, n->tok, caps);
  libraryWords(w, n, caps);
  if (is(w.name, "OUTPUT") && def < 0) error(7026, n->tok);
  if (is(w.name, "BLOCKED?")) r.handles_obstacles = true;
  if (isGameWord(w.name)) r.game = true;  // Tank Logo LLD §27.2: anywhere in the program
  if (is(w.name, "PLAY") && n->first != nullptr && n->first->kind == NodeKind::kList) checkNotes(n->first);
  checkTemplateWord(w, n);
  uint8_t i = 0;
  for (const Node* c = n->first; c != nullptr && i < w.n_inputs; c = c->next, ++i) {
    checkRange(n, w, i, c);
    checkThing(w, i, c, caps, r);
    checkPerson(w, i, c);
    checkSpot(w, i, c);
  }
}

// MAP / FILTER / REDUCE "NAME: one of your words, with 1 input (REDUCE: 2), giving a value back - else the run
// would read inputs that are not there or take its caller's (N10 final review I3). FOREACH takes [ ] steps only.
void Checker::checkTemplateWord(const gen::WordSpec& w, const Node* call) {
  const bool reduce = is(w.name, "REDUCE");
  if (!(reduce || is(w.name, "MAP") || is(w.name, "FILTER"))) return;
  const Node* t = call->first;
  if (t == nullptr || t->kind != NodeKind::kQuoted) return;
  const Token& q = m_toks.t[t->tok];
  Token name = q;
  name.kind = Tok::kName;
  name.start = static_cast<uint16_t>(q.start + 1);  // without its "
  name.len = static_cast<uint16_t>(q.len - 1);
  char nm[40];
  snprintf(nm, sizeof nm, "%.*s", static_cast<int>(name.len), m_src + name.start);
  const int16_t proc = m_p.findProc(name);
  if (proc < 0) {
    const DiagArg a[] = {{"name", nm}, {"word", w.name}};
    return error(7038, t->tok, a, 2);
  }
  const ProcInfo& pi = m_p.proc(static_cast<uint8_t>(proc));
  const uint8_t want = reduce ? 2 : 1;
  if (pi.n_inputs != want) {
    char n[4], has[4];
    snprintf(n, sizeof n, "%u", static_cast<unsigned>(want));
    snprintf(has, sizeof has, "%u", static_cast<unsigned>(pi.n_inputs));
    const DiagArg a[] = {{"word", w.name}, {"n", n}, {"name", nm}, {"has", has}};
    return error(7039, t->tok, a, 4);
  }
  if (!pi.gives_value) {
    const DiagArg a[] = {{"word", nm}};
    error(7005, t->tok, a, 1);
  }
}

// SEE? / HOWFAR of the game's person: allowed, and a game run (Tank Logo LLD §27.2).
bool Checker::personAsked(const gen::WordSpec& w, bool person, CheckResult& r) {
  if (!person || !(is(w.name, "SEE?") || is(w.name, "HOWFAR"))) return false;
  r.game = true;
  return true;
}

bool Checker::isGameWord(const char* name) {
  return is(name, "CAUGHT?") || is(name, "FACE") || is(name, "ESCAPE") || is(name, "FOLLOW");
}

// 7062: a written word at a person place (FACE / ESCAPE / FOLLOW) that is not one of the person words.
void Checker::checkPerson(const gen::WordSpec& w, uint8_t i, const Node* c) {
  if (w.inputs[i].type != gen::InType::kPerson || c->kind != NodeKind::kQuoted) return;
  const Token& t = m_toks.t[c->tok];
  if (!isPersonWord(m_src + t.start + 1, static_cast<size_t>(t.len - 1))) error(7062, c->tok);
}

// 7053: a written thing (a quoted word) the AI helper does not know. A thing computed at run time is the engine's.
// The game's person is never a thing - but SEE? / HOWFAR may ask about it, which makes the program a game (§27.2).
void Checker::checkThing(const gen::WordSpec& w, uint8_t i, const Node* c, const Caps& caps, CheckResult& r) {
  if (!thingLiteral(w, i, c)) return;
  const Token& t = m_toks.t[c->tok];
  const bool person = isPersonWord(m_src + t.start + 1, static_cast<size_t>(t.len - 1));
  if (personAsked(w, person, r)) return;
  if (!person && (!caps.ai || caps.things == nullptr)) return;
  char name[64];
  const bool cut = quotedName(t, name, sizeof name);
  // A cut word is longer than any known name (ThingNames::kMaxLen), so only a whole one is looked up.
  if (!person && !cut && caps.things->resolve(name) != nullptr) return;  // a person is never a thing: 7053
  const DiagArg a[] = {{"thing", name}};
  error(7053, c->tok, a, 1);
}

// 7067: a written spot that is not two numbers from -1000 to 1000 (Tank Logo LLD §29.2). A place (GOTO) may also be
// a quoted word - a name on the map, the engine's to know. A spot computed at run time is checked when run.
void Checker::checkSpot(const gen::WordSpec& w, uint8_t i, const Node* c) {
  const gen::InType t = w.inputs[i].type;
  if (t != gen::InType::kSpot && t != gen::InType::kPlace) return;
  if (c->kind == NodeKind::kQuoted && t == gen::InType::kPlace) return;
  if (c->kind != NodeKind::kNumber && c->kind != NodeKind::kQuoted && c->kind != NodeKind::kList) return;
  if (c->kind == NodeKind::kList && spotOk(c)) return;
  const DiagArg a[] = {{"word", w.name}};
  error(7067, c->tok, a, 1);
}

bool Checker::spotOk(const Node* list) {
  constexpr int32_t kMaxMilli = 1000 * 1000;  // 1000 cm (as SETXY)
  uint8_t n = 0;
  for (const Node* x = list->first; x != nullptr; x = x->next, ++n) {
    if (n >= 2 || x->kind != NodeKind::kNumber || x->milli < -kMaxMilli || x->milli > kMaxMilli) return false;
  }
  return n == 2;
}

// A written thing to look up: a quoted word at a thing place - but not LOOKFOR's empty word, which clears the
// setting (Tank Logo LLD §29.2).
bool Checker::thingLiteral(const gen::WordSpec& w, uint8_t i, const Node* c) const {
  if (w.inputs[i].type != gen::InType::kThing || c->kind != NodeKind::kQuoted) return false;
  return !(m_toks.t[c->tok].len == 1 && is(w.name, "LOOKFOR"));
}

// A quoted word's text for a message; true when it was too long and is cut ("...").
bool Checker::quotedName(const Token& t, char* name, size_t cap) const {
  const int len = static_cast<int>(t.len) - 1;
  const bool cut = len >= static_cast<int>(cap);
  if (!cut) {
    snprintf(name, cap, "%.*s", len, m_src + t.start + 1);
  } else {
    snprintf(name, cap, "%.*s...", static_cast<int>(cap) - 4, m_src + t.start + 1);
  }
  return cut;
}

// 7025: a written number outside the input's range; an ARC radius below it is 7022.
void Checker::checkRange(const Node* call, const gen::WordSpec& w, uint8_t i, const Node* c) {
  const gen::InputSpec& in = w.inputs[i];
  if (!in.has_range || c->kind != NodeKind::kNumber) return;
  if (c->milli >= in.min_milli && c->milli <= in.max_milli) return;
  if (is(w.name, "ARC") && is(in.name, "radius") && c->milli < in.min_milli) {
    arcTooTight(call, c);
    return;
  }
  char mn[16], mx[16];
  fmtMilli(in.min_milli, mn, sizeof mn);
  fmtMilli(in.max_milli, mx, sizeof mx);
  const DiagArg a[] = {{"word", w.name}, {"what", in.what}, {"min", mn}, {"max", mx}, {"unit", in.unit}};
  error(7025, c->tok, a, 5);
}

void Checker::arcTooTight(const Node* call, const Node* radius) {
  char word[24], ang[16], v[16];
  fmtMilli(radius->milli, v, sizeof v);
  tokenText(m_src, m_toks.t[call->first->tok], ang, sizeof ang);
  snprintf(word, sizeof word, "ARC %s", ang);
  fmtMilli(call->first->next->milli, ang, sizeof ang);
  const DiagArg a[] = {{"word", word}, {"angle", ang}, {"radius", v}};
  error(7022, radius->tok, a, 3);
}

// A PLAY list (words.yaml presets.notes): every item a note or the length of the note before it, 1 to 64 notes.
void Checker::checkNotes(const Node* list) {
  NoteReader rd;
  for (const Node* c = list->first; c != nullptr; c = c->next) {
    const Token& t = m_toks.t[c->tok];
    NoteReader::Err e = NoteReader::Err::kNotANote;
    if (c->kind == NodeKind::kWord) e = rd.word(m_src + t.start, t.len);
    if (c->kind == NodeKind::kNumber) e = rd.number(c->milli);
    if (e != NoteReader::Err::kNone) {
      notesError(static_cast<uint8_t>(e), c);
      return;
    }
  }
  if (rd.count() == 0) notesError(static_cast<uint8_t>(NoteReader::Err::kTooMany), list);
}

// 7029 for an item that is not a note; 7025 for a length or a note count out of range.
void Checker::notesError(uint8_t err, const Node* at) {
  if (static_cast<NoteReader::Err>(err) == NoteReader::Err::kNotANote) {
    char given[40];
    tokenText(m_src, m_toks.t[at->tok], given, sizeof given);
    const DiagArg a[] = {{"word", "PLAY"}, {"choices", "the notes C4 to B6 (C#4 for a sharp) and R"}, {"given", given}};
    error(7029, at->tok, a, 3);
    return;
  }
  const bool len = static_cast<NoteReader::Err>(err) == NoteReader::Err::kLength;
  const DiagArg a[] = {{"word", "PLAY"}, {"what", len ? "a length" : "a tune"}, {"min", len ? "0.25" : "1"},
                       {"max", len ? "16" : "64"}, {"unit", len ? "beats" : "notes"}};
  error(7025, at->tok, a, 5);
}

// 7019 (a warning): a :name inside a list is only a word there.
void Checker::listWarning(const Node* list) {
  for (const Node* c = list->first; c != nullptr; c = c->next) {
    if (c->kind == NodeKind::kWord && m_src[m_toks.t[c->tok].start] == ':') {
      m_d.add(7019, m_toks.t[c->tok].line, m_toks.t[c->tok].col, nullptr, 0, true);
      return;
    }
  }
}

// A call in tail position reuses the frame only when both words are the same kind (grammar.md §8): in a word that
// gives back a value that is OUTPUT's call; a command word called last there must return, then 7031 follows.
void Checker::markTails(int16_t def, Node* body, CheckResult& r) {
  if (m_p.proc(static_cast<uint8_t>(def)).word >= 0) return;  // a public library word: its kLibLeave must run
  const bool gives = m_p.proc(static_cast<uint8_t>(def)).gives_value;
  TailStack st;
  st.push(body->last);
  while (st.ns > 0) {
    Node* n = st.n[--st.ns];
    if (n->kind == NodeKind::kProcCall && m_p.proc(static_cast<uint8_t>(n->ref)).gives_value == gives) {
      n->tail = true;
      if (n->ref < 64) r.tail_callees |= (1ULL << n->ref);
    } else if (n->kind == NodeKind::kCall) {
      tailsOf(n, st);
    }
  }
}

// Checks one node; returns the definition its children are inside, or kSkipChildren.
int16_t Checker::visit(Node* n, int16_t def, bool in_template, const Caps& caps, CheckResult& r) {
  switch (n->kind) {  // VARIANT POINT: checked node kinds
    case NodeKind::kDef: markTails(n->ref, n->last, r); return n->ref;
    case NodeKind::kCall: visitCall(n, def, caps, r); return def;
    case NodeKind::kInput:
      if (def != kParamList) visitInput(n, def);
      return def;
    case NodeKind::kPlaceholder:
      if (!in_template) error(7006, n->tok);
      return def;
    case NodeKind::kList: listWarning(n); return kSkipChildren;  // data: nothing inside is looked up
    default: return def;
  }
}

// Checks the next child of the top entry and steps into it. False when the tree is too deep (7010).
bool Checker::descend(Item* st, uint16_t& ns, const Caps& caps, CheckResult& r) {
  Item& top = st[ns - 1];
  Node* c = top.next;
  const uint8_t i = top.i++;
  top.next = c->next;
  const Node* p = top.n;
  const bool call = p->kind == NodeKind::kCall;
  const bool tpl = top.in_template ||
                   (call && i < gen::kWords[p->ref].n_inputs && templateInput(gen::kWords[p->ref].inputs[i].type));
  const int16_t def = (p->kind == NodeKind::kDef && c->kind == NodeKind::kParams) ? kParamList : top.cdef;
  const int16_t cdef = visit(c, def, tpl, caps, r);
  if (cdef == kSkipChildren || c->first == nullptr) return true;
  if (ns >= kMaxWalk) {
    const DiagArg a[] = {{"what", "too deeply nested"}};
    error(7010, c->tok, a, 1);
    return false;
  }
  st[ns++] = {c, c->first, cdef, tpl, 0};
  return true;
}

CheckResult Checker::check(Node* program, const Caps& caps) {
  CheckResult r;
  if (program == nullptr) return r;
  Item st[kMaxWalk];
  uint16_t ns = 0;
  st[ns++] = {program, program->first, visit(program, -1, false, caps, r), false, 0};
  while (ns > 0) {
    if (st[ns - 1].next == nullptr) {
      --ns;
    } else if (!descend(st, ns, caps, r)) {
      break;
    }
  }
  if (m_d.errorCount() == 0) checkLaunch(program);  // the rest first: a word misspelt is not also a move
  r.ok = m_d.errorCount() == 0;
  return r;
}

}  // namespace logo
}  // namespace cq
