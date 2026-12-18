// The one drive lease and its deadman (bridge LLD R26.1): the skill server may drive only with the live lease's id,
// and only while its skill_drive frames keep coming (kDeadmanMs). Review S-B2: split out of SkillHub, which checks
// that the frame is the server's and hands out the ids. Pure; link task only.
#pragma once

#include <stdint.h>

#include "core/motion_config.h"

namespace cq {
namespace core {

class DriveLease {
 public:
  static constexpr uint32_t kDeadmanMs = motion::kRateDeadmanMs;  // no skill_drive for 300 ms ends the lease

  // Granted for `id` (replacing any older lease, whose id then never matches); the older id or -1.
  int32_t start(int32_t id, uint32_t now) {
    const int32_t old = m_id;
    m_id = id;
    m_last_ms = now;
    return old;
  }
  bool holds(int32_t id) const { return m_id >= 0 && id == m_id; }
  // A skill_drive for `id`: true and the deadman refreshed, unless the lease is another's or ran out (300 ms gap).
  bool drive(int32_t id, uint32_t now) {
    if (!holds(id) || now - m_last_ms > kDeadmanMs) return false;
    m_last_ms = now;
    return true;
  }
  // The deadman: the id that ran out (the lease ends), else -1.
  int32_t tick(uint32_t now) {
    if (m_id < 0 || now - m_last_ms <= kDeadmanMs) return -1;
    const int32_t lapsed = m_id;
    m_id = -1;
    return lapsed;
  }
  int32_t end() {  // the id that was live, or -1
    const int32_t was = m_id;
    m_id = -1;
    return was;
  }
  int32_t id() const { return m_id; }  // -1 = none

 private:
  int32_t m_id = -1;
  uint32_t m_last_ms = 0;
};

}  // namespace core
}  // namespace cq
