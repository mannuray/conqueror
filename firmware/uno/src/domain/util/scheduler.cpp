#include "domain/util/scheduler.h"

#include <string.h>
#ifdef CQ_HOST_TEST
#define CQ_READ_P(dst, src, n) memcpy((dst), (src), (n))
#else
#include <avr/pgmspace.h>
#define CQ_READ_P(dst, src, n) memcpy_P((dst), (src), (n))
#endif

namespace cq {

TaskSpec Scheduler::spec(uint8_t i) const {
  TaskSpec t;
  CQ_READ_P(&t, &m_specs[i], sizeof t);
  return t;
}

void Scheduler::start(uint32_t now_us) {
  for (uint8_t i = 0; i < m_count; ++i) m_due[i] = now_us + spec(i).phase_q * 2500UL;
}

uint8_t Scheduler::runDue(uint32_t now_us) {
  uint8_t ran = 0;
  for (uint8_t i = 0; i < m_count; ++i) {
    if (static_cast<int32_t>(now_us - m_due[i]) < 0) continue;
    const TaskSpec t = spec(i);
    const uint32_t period_us = t.period_q * 2500UL;
    t.fn();
    ++ran;
    const uint32_t next = m_due[i] + period_us;
    if (static_cast<int32_t>(now_us - next) >= 0) {
      m_due[i] = now_us + period_us;
      ++m_overruns;
    } else {
      m_due[i] = next;
    }
  }
  return ran;
}

void LoadMeter::add(uint32_t busy_us, uint32_t now_us) {
  m_busy_us += busy_us;
  if (busy_us > m_max_us) {
    m_max_us = busy_us > 0xFFFFu ? 0xFFFFu : static_cast<uint16_t>(busy_us);
  }
  const uint32_t window = now_us - m_window_start_us;
  if (window >= 1000000u) {
    const uint32_t pct = (m_busy_us * 100u) / window;
    m_load_pct = pct > 100u ? 100u : static_cast<uint8_t>(pct);
    m_busy_us = 0;
    m_window_start_us = now_us;
  }
}

}  // namespace cq
