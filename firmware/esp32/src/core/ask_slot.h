// The one question waiting for the skill server's answer (SEE?, HOWFAR, the engine words' questions; bridge LLD
// R26.1, R35.1). Review S-B2: split out of SkillHub. A new question replaces the waiting one; an answer counts once,
// inside its wait. Pure; link task only.
#pragma once

#include <stdint.h>

#include "logo/ask_limits.h"

namespace cq {
namespace core {

class AskSlot {
 public:
  static constexpr uint32_t kAskMs = logo::kAskMs;        // SEE? / HOWFAR / back_ok wait this long
  static constexpr uint32_t kMapAskMs = logo::kMapAskMs;  // the engine words' questions (bridge LLD R35.1)

  void ask(int32_t id, bool map_ask, uint32_t now) {
    m_id = id;
    m_at = now;
    m_wait = map_ask ? kMapAskMs : kAskMs;
  }
  bool answerFor(int32_t id, uint32_t now) const { return m_id >= 0 && id == m_id && now - m_at <= m_wait; }
  void clear() { m_id = -1; }
  void tick(uint32_t now) {  // an unanswered question lapses
    if (m_id >= 0 && now - m_at > m_wait) m_id = -1;
  }

 private:
  int32_t m_id = -1;
  uint32_t m_at = 0;
  uint32_t m_wait = kAskMs;
};

}  // namespace core
}  // namespace cq
