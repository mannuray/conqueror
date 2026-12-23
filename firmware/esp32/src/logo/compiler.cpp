#include "logo/compiler.h"

#include <string.h>

#include "logo/generated/words.h"
#include "logo/library_image.h"

namespace cq {
namespace logo {
namespace {

struct WordUse {
  const char* name;
  WordRole role;
  uint8_t arg;  // EffectKind / Sensor / Builtin
};
constexpr WordUse fx(const char* n, EffectKind k) { return {n, WordRole::kEffect, static_cast<uint8_t>(k)}; }
constexpr WordUse sensor(const char* n, Sensor s) { return {n, WordRole::kSensor, static_cast<uint8_t>(s)}; }
constexpr WordUse builtin(const char* n, Builtin b) { return {n, WordRole::kBuiltin, static_cast<uint8_t>(b)}; }
constexpr WordUse kUses[] = {
    fx("FORWARD", EffectKind::kForward), fx("BACK", EffectKind::kBack), fx("RIGHT", EffectKind::kRight),
    fx("LEFT", EffectKind::kLeft), fx("SPEED", EffectKind::kSpeed), fx("WAIT", EffectKind::kWait),
    fx("LED", EffectKind::kLed), fx("BEEP", EffectKind::kBeep), fx("SOUND", EffectKind::kSound),
    fx("LOOK", EffectKind::kLook), fx("HOME", EffectKind::kHome), fx("ARC", EffectKind::kArc),
    fx("PIVOT", EffectKind::kPivot), fx("PLAY", EffectKind::kPlay), fx("SAY", EffectKind::kSay),
    fx("GO", EffectKind::kGo), fx("HOLD", EffectKind::kHold), fx("AREA", EffectKind::kArea),
    fx("LOOKFOR", EffectKind::kLookFor), fx("FAIL", EffectKind::kFail),
    {"REPEAT", WordRole::kRepeat, 0}, {"FOREVER", WordRole::kForever, 0}, {"IF", WordRole::kIf, 0},
    {"IFELSE", WordRole::kIfElse, 0}, {"WHILE", WordRole::kWhile, 0}, {"WAIT UNTIL", WordRole::kWaitUntil, 0},
    {"MAP", WordRole::kIter, static_cast<uint8_t>(IterKind::kMap)},
    {"FILTER", WordRole::kIter, static_cast<uint8_t>(IterKind::kFilter)},
    {"REDUCE", WordRole::kIter, static_cast<uint8_t>(IterKind::kReduce)},
    {"FOREACH", WordRole::kIter, static_cast<uint8_t>(IterKind::kForeach)},
    {"STOP", WordRole::kStop, 0}, {"OUTPUT", WordRole::kOutput, 0}, {"LAUNCH", WordRole::kLaunch, 0},
    sensor("DISTANCE", Sensor::kDistance), sensor("OBSTACLE?", Sensor::kObstacle),
    sensor("BLOCKED?", Sensor::kBlocked), sensor("CAUGHT?", Sensor::kCaught), sensor("ENDED", Sensor::kEnded), sensor("HEADING", Sensor::kHeading), sensor("TILTED?", Sensor::kTilted),
    sensor("BATTERY", Sensor::kBattery), sensor("TIMER", Sensor::kTimer), builtin("RANDOM", Builtin::kRandom),
    builtin("REMAINDER", Builtin::kRemainder), builtin("ABS", Builtin::kAbs), builtin("ROUND", Builtin::kRound),
    builtin("REPCOUNT", Builtin::kRepcount), builtin("FIRST", Builtin::kFirst), builtin("LAST", Builtin::kLast),
    builtin("BUTFIRST", Builtin::kButFirst), builtin("BUTLAST", Builtin::kButLast), builtin("ITEM", Builtin::kItem),
    builtin("COUNT", Builtin::kCount), builtin("EMPTY?", Builtin::kEmptyP), builtin("MEMBER?", Builtin::kMemberP),
    builtin("LIST", Builtin::kList), builtin("FPUT", Builtin::kFput), builtin("LPUT", Builtin::kLput),
    builtin("SENTENCE", Builtin::kSentence), builtin("WORD?", Builtin::kWordP), builtin("NUMBER?", Builtin::kNumberP),
    builtin("LIST?", Builtin::kListP),
};

}  // namespace

void Compiler::copyImage(Program& out) {
  const LibraryImage& l = *m_lib;
  memcpy(out.code, l.code, sizeof(Instr) * l.n_code);
  memcpy(out.consts, l.consts, sizeof(Const) * l.n_consts);
  memcpy(out.items, l.items, sizeof(Value) * l.n_items);
  memcpy(out.text, l.text, l.n_text);
  memcpy(out.procs, l.procs, sizeof(ProcEntry) * l.n_procs);
  out.n_code = out.lib_code = out.main_entry = l.n_code;
  out.n_consts = out.lib_consts = l.n_consts;
  out.n_items = out.lib_items = l.n_items;
  out.n_text = out.lib_text = l.n_text;
  out.n_procs = out.lib_procs = l.n_procs;
}

bool Compiler::compile(const Node* program, bool handles_obstacles, Program& out, bool game, const LibraryImage* lib,
                       bool use_library) {
  m_out = &out;
  out.clear();
  m_lib = use_library && lib != nullptr && lib->ok ? lib : nullptr;
  if (m_lib != nullptr) copyImage(out);
  m_base = out.lib_procs;
  out.handles_obstacles = handles_obstacles;
  out.game = game;
  m_failed = false;
  m_ns = 0;
  for (uint8_t i = 0; i < m_parser.procCount(); ++i) {
    const ProcInfo& pi = m_parser.proc(i);
    const int16_t name = wordConst(m_toks.t[pi.name_tok], 0);
    out.procs[m_base + i] = ProcEntry{0, pi.n_inputs, pi.gives_value, static_cast<uint16_t>(name < 0 ? 0 : name),
                                      pi.word};
  }
  out.n_procs = static_cast<uint8_t>(m_base + m_parser.procCount());
  pushWork(program, -1);
  while (m_ns > 0 && !m_failed) {
    if (stepNode(m_st[m_ns - 1])) --m_ns;
  }
  out.ok = !m_failed;
  return out.ok;
}

bool Compiler::stepNode(Work& w) {
  switch (w.n->kind) {  // VARIANT POINT: node kinds the compiler knows
    case NodeKind::kProgram: return stepProgram(w);
    case NodeKind::kDef: return stepDef(w);
    case NodeKind::kBlock: return stepBlock(w);
    case NodeKind::kCall: return libraryCall(w.n) ? stepLibCall(w) : stepCall(w);
    case NodeKind::kProcCall: return stepProcCall(w);
    case NodeKind::kUnary:
    case NodeKind::kBinary: return stepOperator(w);
    case NodeKind::kTemplate: return !child(w);  // its one value (LLD §28.4)
    default: return leaf(w);
  }
}

// The statements (definitions skipped), HALT, then each definition.
bool Compiler::stepProgram(Work& w) {
  if (w.step == 0) {
    while (w.next != nullptr && w.next->kind == NodeKind::kDef) w.next = w.next->next;
    if (child(w)) return false;
    emit(OpCode::kHalt);
    w.step = 1;
    w.next = w.n->first;
  }
  while (w.next != nullptr && w.next->kind != NodeKind::kDef) w.next = w.next->next;
  return !child(w);
}

// A word's body; then RET (a command) or FAIL 7031 (a word that should have given back a value). A public library
// word starts with LIB_ENTER and leaves with LIB_LEAVE (Tank Logo LLD §31.5; it has no tail calls, so this runs).
bool Compiler::stepDef(Work& w) {
  ProcEntry& pe = m_out->procs[m_base + w.n->ref];
  if (w.step == 0) {
    pe.entry = m_out->n_code;
    if (publicLibraryWord(w.n->ref)) emit(OpCode::kEffect, static_cast<uint8_t>(EffectKind::kLibEnter), 0);
    w.step = 1;
    pushWork(w.n->last, w.n->ref);
    return false;
  }
  if (publicLibraryWord(w.n->ref)) emit(OpCode::kEffect, static_cast<uint8_t>(EffectKind::kLibLeave), 0);
  if (pe.gives_value) emit(OpCode::kFail, 0, 7031);
  else emit(OpCode::kRet);
  return true;
}

// A word's index goes to LibraryImage::procOf as a uint8_t (Plan S2 final review).
static_assert(sizeof gen::kWords / sizeof gen::kWords[0] < 256, "the word table outgrew procOf's uint8_t");

// FIND / FIND? / WANDER / EXPLORE with the switch on (the image has its procedure).
bool Compiler::libraryCall(const Node* n) const {
  return m_lib != nullptr && gen::kWords[n->ref].library && m_lib->procOf(static_cast<uint8_t>(n->ref)) >= 0;
}

bool Compiler::publicLibraryWord(int16_t proc) const {
  return m_parser.library() && proc >= 0 && m_parser.proc(static_cast<uint8_t>(proc)).word >= 0;
}

bool Compiler::stepBlock(Work& w) { return !child(w); }

bool Compiler::child(Work& w) {
  if (w.next == nullptr) return false;
  const Node* c = w.next;
  w.next = c->next;
  pushWork(c, w.n->kind == NodeKind::kDef ? w.n->ref : w.proc);
  if (!m_failed) m_st[m_ns - 1].stmt = w.n->kind == NodeKind::kBlock || w.n->kind == NodeKind::kProgram;
  return true;
}

void Compiler::pushWork(const Node* n, int16_t proc) {
  if (m_ns >= kMaxWork) return full(n, "too deeply nested");
  m_st[m_ns++] = Work{n, n->first, proc, 0, false, 0, 0};
}

uint16_t Compiler::emit(OpCode op, uint8_t a, int32_t n) {
  if (m_out->n_code - m_out->lib_code >= Program::kMaxCode) {
    full(nullptr, "too many steps");
    return 0;
  }
  m_out->code[m_out->n_code] = Instr{op, a, n};
  return m_out->n_code++;
}

void Compiler::patch(uint16_t at) { m_out->code[at].n = m_out->n_code; }

// The library has no line markers (Tank Logo LLD §31.3): the child's calling line stays for the whole word.
void Compiler::line(const Node* n) {
  if (!m_parser.library()) emit(OpCode::kLine, 0, m_toks.t[n->tok].line);
}

// 7010: the program does not fit (at the node, or at the start when there is none).
void Compiler::full(const Node* n, const char* what) {
  if (m_failed) return;
  m_failed = true;
  const Token& t = m_toks.t[n != nullptr ? n->tok : 0];
  const DiagArg a[] = {{"what", what}};
  m_d.add(7010, t.line, t.col, a, 1);
}

WordRole Compiler::role(int16_t word, uint8_t& arg) const {
  for (arg = 0; arg < gen::kSkillsCount; ++arg) {  // the engine words by their generated rows (Tank Logo LLD §29.10)
    if (gen::kSkills[arg].word == word) return WordRole::kSkill;
  }
  for (arg = 0; arg < gen::kAsksCount; ++arg) {
    if (gen::kAsks[arg].word == word) return WordRole::kAsk;
  }
  const char* name = gen::kWords[word].name;
  for (const WordUse& u : kUses) {
    if (strcmp(u.name, name) != 0) continue;
    arg = u.arg;
    return u.role;
  }
  return WordRole::kNone;
}

}  // namespace logo
}  // namespace cq
