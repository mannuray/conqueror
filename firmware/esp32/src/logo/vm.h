// Tank Logo runner (LLD §8): runs a compiled Program in slices. It stops at every effect (the host does it and
// calls run() again), at the end of a slice's budget, at a new line in step mode, at the end, at STOP, or at a
// run-time error. It never knows who its host is: the RunController (on the tank) and the Simulator (planned path)
// both drive it. Fixed stacks; no recursion; no heap.
#pragma once

#include <stdint.h>

#include "logo/diag.h"
#include "logo/generated/words.h"
#include "logo/list_pool.h"
#include "logo/program.h"

namespace cq {
namespace logo {

// What the program can read, in Logo units (filled by the host before each run()).
struct Sensors {
  int32_t distance_milli = 999000;  // cm; 999 when nothing is seen
  bool obstacle = false;
  bool blocked = false;             // the last move was cut short by the obstacle brake
  int32_t heading_milli = 0;        // degrees since the start, -180..180, right = +
  bool tilted = false;
  int32_t battery_milli = 100000;   // %
  int32_t timer_milli = 0;          // seconds since the start
  bool caught = false;              // game mode: the person has caught the tank (CAUGHT?, bridge LLD R34)
  gen::EndWord ended = gen::EndWord::kNone;  // how the last new move ended (ENDED, Tank Logo LLD §29.3)
};

enum class VmStatus : uint8_t { kYield, kLine, kEffect, kHalt, kStop, kError };

struct Effect {
  EffectKind kind = EffectKind::kBeep;
  uint8_t n = 0;
  Value args[gen::kMaxEffectArgs];  // logogen refuses a command or reporter with more inputs
  uint16_t line = 0;
  uint8_t sub = 0;  // kAsk: AskQ; kSkill: SkillKind
  uint16_t entry = 0;  // kLaunch: where the launched block's code starts (Tank Logo LLD §26.4)
};

struct RunError {
  uint16_t code = 0;
  uint16_t line = 0;
  char msg[192] = "";
};

class Vm {
 public:
  static constexpr uint8_t kMaxFrames = gen::kNesting + 1;  // the program's own frame + 100 calls (7011)
  static constexpr uint16_t kMaxValues = 1024;  // 100 calls of an 8-input word reach 7011 first (N3)
  static constexpr uint8_t kMaxLoops = 128;

  // From the program's start, or (a launched part, Tank Logo LLD §26.4) from `entry`: its block ends with HALT.
  void load(const Program& p, uint32_t seed, uint16_t entry = 0);
  // A launched part started inside a word of your own sees that word's inputs as they are now (copies; LLD §26.3).
  void inheritInputs(const Vm& from);
  void setStepping(bool on) { m_stepping = on; }
  // The /logo preview (Tank Logo LLD §31.4): a call of a public library word is today's skill (an effect), FIND?
  // gives FALSE - the preview never steps into the library.
  void setOpaqueLibrary(bool on) { m_opaque_lib = on; }
  uint8_t maxDepth() const { return m_max_nf; }
  // While a library word runs (Plan S2 follow-up): its name, for run errors raised inside it; nullptr: none.
  void setSpeakingWord(const char* word) { m_word = word; }
  int8_t currentProc() const { return m_frames[m_nf - 1].proc; }  // the most frames at once since load (the library's tests)
  VmStatus run(uint16_t budget, const Sensors& s);
  // The list pool and who knows every running part's roots (Tank Logo LLD §28.3): an allocation that finds no cell
  // asks roots to mark, collects once and tries again; none left: 7035. Without a pool a list word ends 7035.
  void setPool(ListPool* pool, RootVisitor* roots) {
    m_pool = pool;
    m_roots = roots;
  }
  // Marks every value this part still holds: its stack (inputs and temporaries), the effect's inputs, the last
  // answer and a list word's half-built result.
  void markRoots(ListPool& pool) const;
  const Effect& effect() const { return m_effect; }
  const RunError& error() const { return m_error; }
  uint16_t line() const { return m_line; }
  int32_t round() const;      // REPCOUNT of the innermost running REPEAT / FOREVER, 0 outside any
  bool sensorRead() const { return m_sensor_read; }  // a sensor or RANDOM was read (planned path uncertain)
  uint32_t executed() const { return m_executed; }
  // Review 2026-12-25: list cells walked by list words since load (they walk their list to count it); the slice
  // budget charges one instruction per kWalkPerStep of them.
  static constexpr uint32_t kWalkPerStep = 32;
  uint32_t walked() const { return m_walked; }
  // Run-time errors from the host (an effect refused at run time: ranges, types, arc too tight).
  void fail(uint16_t code, const DiagArg* a, uint8_t n);
  // The result of the last effect (kAsk), which the next kResume pushes. A question is a read of the world: the
  // planned path is uncertain after it.
  void resume(Value v) {
    m_result = v;
    m_sensor_read = true;
  }

 private:
  friend struct VmOps;
  struct Frame {
    uint16_t ret_pc;
    uint16_t args_base;
    int8_t proc;  // -1: the program itself
    uint8_t loop_base;
    uint8_t iter_base = 0;
  };
  struct Loop {
    int32_t count;  // -1: FOREVER
    int32_t round;
  };
  // A running MAP / FILTER / REDUCE / FOREACH (LLD §28.4): its list and where it is, the item, the result so far.
  struct Iter {
    IterKind kind;
    ListCursor cur;  // the list and where it is
    Value item;
    Value acc;      // MAP / FILTER: the kept items in order; REDUCE: the value so far (?1)
    uint32_t tail;  // MAP / FILTER: acc's last cell (kNoCell while empty) - built forward (review M4)
  };
  static constexpr uint8_t kMaxIters = 32;

  bool push(Value v);
  Value pop();  // 7014 on an empty stack (never reads past it)
  void signal(VmStatus s) {
    if (m_done != VmStatus::kError) m_signal = s;  // an error in the same step wins
  }
  void error(uint16_t code, const DiagArg* a = nullptr, uint8_t n = 0);
  void typeError(const char* word, const char* type, Value got);
  void leaveFrame();

  const Program* m_p = nullptr;
  const Sensors* m_sensors = nullptr;
  uint16_t m_pc = 0;
  uint16_t m_line = 0;
  bool m_stepping = false;
  bool m_opaque_lib = false;
  uint8_t m_max_nf = 1;
  const char* m_word = nullptr;
  bool m_sensor_read = false;
  uint32_t m_rng = 1;
  uint32_t m_executed = 0;
  uint32_t m_walked = 0;
  uint32_t m_slice_walk = 0;  // cells walked this slice, not yet charged
  VmStatus m_signal = VmStatus::kYield;
  VmStatus m_done = VmStatus::kYield;  // kHalt / kStop / kError once finished
  Value m_stack[kMaxValues];
  uint16_t m_sp = 0;
  Frame m_frames[kMaxFrames];
  uint8_t m_nf = 0;
  Loop m_loops[kMaxLoops];
  uint8_t m_nl = 0;
  Iter m_iters[kMaxIters];
  uint8_t m_ni = 0;
  Effect m_effect;
  Value m_result;
  RunError m_error;
  ListPool* m_pool = nullptr;
  RootVisitor* m_roots = nullptr;
  Value m_hold = kEmptyList;  // a list word's result while it is being built (a root)
  Value m_part = kEmptyList;  // ... and a copy it is making (a root)
  bool m_effect_live = false;  // m_effect's inputs are roots only until the host has taken them (review M3)
};

}  // namespace logo
}  // namespace cq
