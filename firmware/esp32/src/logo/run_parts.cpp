// RunController: the two parts (Tank Logo LLD §26.4) - turns, the questions' one-at-a-time rule, LAUNCH and what
// only the main program may do. The rest of the runner is run_controller.cpp.
#include <stdio.h>
#include <string.h>

#include "logo/generated/words.h"
#include "logo/list_pool.h"
#include "logo/run_controller.h"

namespace cq {
namespace logo {
// The run's time limit: 0 while there is time; a game run gets 15 minutes and its own error (bridge LLD R34).
uint16_t RunController::timeUp(uint32_t now_ms) const {
  const uint32_t limit_s = m_p->game ? gen::kGameRunTimeS : gen::kRunTimeS;
  if (now_ms - m_start < limit_s * 1000u) return 0;
  return m_p->game ? 7063 : 7041;
}

// One part's turn, then (when it had nothing for the host) the other's: at most one RunOut a tick. The parts take
// turns going first, so neither waits for the other's every step (LLD §26.3 rule 5).
RunOut RunController::tick(const RunTelem& t, uint32_t now_ms) {
  RunOut out;
  if (!active()) return out;
  if (const uint16_t code = timeUp(now_ms)) return end(code);
  m_first = static_cast<uint8_t>(1 - m_first);
  for (uint8_t k = 0; k < 2 && !(out.act || out.line || out.ended); ++k) {
    m_cur = static_cast<uint8_t>((m_first + k) % 2);
    const bool paused = m_cur == 1 && m_parts[0].state == RunState::kPaused;  // STEP pauses both (rule 7)
    if (!paused && runs(m_cur)) slice(t, now_ms, out);
  }
  m_cur = 0;
  return out;
}

bool RunController::ready() const {
  for (const Part& p : m_parts) {
    if (p.state == RunState::kRunning) return true;
  }
  return false;
}

bool RunController::runs(uint8_t i) const {
  const RunState s = m_parts[i].state;
  return s == RunState::kRunning || s == RunState::kWaiting || s == RunState::kAsking;
}

void RunController::slice(const RunTelem& t, uint32_t now_ms, RunOut& out) {
  Part& p = cur();
  if (p.ask_held) {  // a question paced to ~10 Hz (and one at a time) goes out now (its 300 ms start here)
    if (static_cast<int32_t>(now_ms - m_next_ask) < 0 || otherAsking()) return;
    sendAsk(now_ms, out);
    return;
  }
  if (!due(now_ms, out)) return;
  step(t, now_ms, out);
  out.part = m_cur;
}

bool RunController::otherAsking() const {
  const Part& o = m_parts[1 - m_cur];
  return o.state == RunState::kAsking && !o.ask_held;
}

uint32_t RunController::wakeAt() const {
  uint32_t w = 0;
  for (const Part& p : m_parts) {
    if (p.state == RunState::kWaiting && (w == 0 || static_cast<int32_t>(p.wake - w) < 0)) w = p.wake;
  }
  return w;
}

// The part whose question is out and still in time (one at a time, LLD §26.4): m_cur is set to it; null when none.
RunController::Part* RunController::asking(uint32_t now_ms) {
  for (m_cur = 0; m_cur < 2; ++m_cur) {
    Part& p = cur();
    if (p.state == RunState::kAsking && !p.ask_held && static_cast<int32_t>(now_ms - p.ask_deadline) < 0) return &p;
  }
  m_cur = 0;
  return nullptr;
}

// The answer is the asking part's.
RunOut RunController::onAskAnswer(int32_t value, uint32_t now_ms) {
  if (asking(now_ms) != nullptr) answer(value);
  m_cur = 0;
  return RunOut();
}

// A list answer (Tank Logo LLD §29.4): only for a question that gives a list, built in the pool and pushed.
RunOut RunController::answerList(const core::WireList& wl, uint32_t now_ms) {
  RunOut out;
  Part* p = asking(now_ms);
  const bool gives_list = p != nullptr && givesList(p->ask_q);
  if (gives_list) {
    Value v = kEmptyList;
    p->vm->resume(kEmptyList);  // the last answer (a root until replaced) is garbage now: free to collect
    if (!buildList(wl, v)) out = end(7035);
    else {
      p->vm->resume(v);
      p->state = RunState::kRunning;
    }
  }
  m_cur = 0;
  return out;
}

namespace {
// A list answer's number, clamped as answer() clamps one: far beyond any room, keeps n * 1000 in range (review M2).
int32_t listCm(int32_t n) {
  constexpr int32_t kMaxCm = 1000000;
  return n > kMaxCm ? kMaxCm : (n < -kMaxCm ? -kMaxCm : n);
}
}  // namespace

// The tokens into a pool list, from the back (as FPUT builds): every cell it needs is free before the first is
// taken - one collection if not (the half-built list is never a root to lose).
bool RunController::buildList(const core::WireList& wl, Value& out) {
  using K = core::WireList::K;
  uint32_t cells = 0;
  for (uint8_t i = 1; i < wl.n; ++i) cells += wl.toks[i].k != K::kClose ? 1u : 0u;  // each item, but the outer [
  if (m_pool == nullptr) return cells == 0;
  if (m_pool->freeCells() < cells) m_pool->collect(*this);
  if (m_pool->freeCells() < cells) return false;
  Value acc[core::WireList::kMaxDepth + 1];
  uint8_t d = 0;
  for (int i = wl.n - 1; i >= 0; --i) {
    const core::WireList::Tok& t = wl.toks[i];
    if (t.k == K::kClose) {
      acc[d++] = kEmptyList;
      continue;
    }
    const Value item = t.k == K::kNum ? Value{VTag::kNum, listCm(t.n) * 1000} : acc[--d];
    if (d == 0) {
      out = item;
      return true;
    }
    acc[d - 1] = poolRef(m_pool->alloc(item, acc[d - 1]));
  }
  return true;
}

// What only the main program may do: move the tank or its camera, set where it may go or what it looks for, a
// skill, mark the map (LLD §26.3, §29.6).
bool RunController::mainOnly(const Action& a) const {
  static constexpr ActKind kMain[] = {ActKind::kGo,   ActKind::kHold,  ActKind::kSpeed, ActKind::kLook,
                                      ActKind::kLookHome, ActKind::kSkill, ActKind::kArea,  ActKind::kLookFor};
  if (a.kind == ActKind::kAsk) return a.ask_q == AskQ::kRuleout || a.ask_q == AskQ::kMissed;
  if (waitsForMotion(a.kind)) return true;
  for (const ActKind k : kMain) {
    if (k == a.kind) return true;
  }
  return false;
}

// LAUNCH: the second part starts at the block's entry; one at a time (7058).
bool RunController::launch(const Action& a) {
  Part& l = m_parts[1];
  if (m_cur == 1 || (l.state != RunState::kIdle && l.state != RunState::kEnded)) return false;
  Vm* vm = l.vm;
  l = Part();
  l.vm = vm;
  vm->load(*m_p, m_cfg.seed + 1 + ++m_launches, a.entry);
  vm->inheritInputs(*m_parts[0].vm);  // inside a word of your own: its inputs as they are now
  vm->setStepping(false);  // STEP is the main part's; this part pauses while the main does
  l.state = RunState::kRunning;
  return true;
}

// A public library word starts / ends (Tank Logo LLD §31.5): the child's ENDED and LOOKFOR are as before the call;
// a LOOKFOR the word changed is sent back to the engine (skill_look).
// LIB_ENTER: the child's ENDED / LOOKFOR kept, and the library word's name for its run errors.
bool RunController::libEnter() {
  if (m_nlib < kLibDepth) {
    LibSave& s = m_lib[m_nlib];
    s.ended = m_ended;
    snprintf(s.look_for, sizeof s.look_for, "%s", m_look_for);
    s.word = m_lib_word;
  }
  ++m_nlib;
  const int8_t proc = cur().vm->currentProc();
  const int16_t word = proc >= 0 ? m_p->procs[proc].word : -1;
  if (word >= 0) m_lib_word = gen::kWords[word].name;
  cur().vm->setSpeakingWord(m_lib_word);
  return true;
}

bool RunController::libMark(const Action& a, RunOut& out) {
  out.act = false;
  if (a.kind == ActKind::kNone) return true;  // FAIL 7024 in a program that uses BLOCKED? (it is already TRUE)
  if (a.kind == ActKind::kLibEnter) return libEnter();
  if (m_nlib == 0) return true;
  if (--m_nlib >= kLibDepth) return true;
  const LibSave& s = m_lib[m_nlib];
  m_ended = s.ended;
  m_lib_word = s.word;
  cur().vm->setSpeakingWord(m_lib_word);
  if (strcmp(s.look_for, m_look_for) == 0) return true;
  snprintf(m_look_for, sizeof m_look_for, "%s", s.look_for);
  out.act = true;
  out.action.kind = ActKind::kLookFor;
  snprintf(out.action.look_for, sizeof out.action.look_for, "%s", s.look_for);
  return true;
}

}  // namespace logo
}  // namespace cq
