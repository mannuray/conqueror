#pragma once
#include <stdint.h>

namespace cq {

using TaskFn = void (*)();

// One task's fixed facts. On AVR the table is PROGMEM (review 2026-12-25 uno A5: ~90 B of RAM back); only the
// due times live in RAM.
struct TaskSpec {
  TaskFn fn;
  uint16_t period_q;  // the period in 2.5 ms steps (review 2026-12-14 U3: every period is one)
  uint16_t phase_q;   // first run at start + phase (2.5 ms steps): keeps heavy tasks out of one pass
};

// Fixed task table, run-to-completion, no catch-up bursts (late task: next = now + period).
class Scheduler {
 public:
  // `specs` in flash on AVR (PROGMEM), `due` one RAM slot per task.
  constexpr Scheduler(const TaskSpec* specs, uint32_t* due, uint8_t count) : m_specs(specs), m_due(due), m_count(count) {}
  void start(uint32_t now_us);
  uint8_t runDue(uint32_t now_us);
  uint16_t overruns() const { return m_overruns; }

 private:
  TaskSpec spec(uint8_t i) const;
  const TaskSpec* m_specs;
  uint32_t* m_due;
  uint8_t m_count;
  uint16_t m_overruns = 0;
};

// Busy time per 1 s window → load %; longest single busy pass.
class LoadMeter {
 public:
  void add(uint32_t busy_us, uint32_t now_us);
  uint8_t loadPct() const { return m_load_pct; }
  uint16_t maxUs() const { return m_max_us; }

 private:
  uint32_t m_window_start_us = 0;
  uint32_t m_busy_us = 0;
  uint8_t m_load_pct = 0;
  uint16_t m_max_us = 0;
};

}  // namespace cq
