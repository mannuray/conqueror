// A learned value written to flash later (bridge LLD R39.1, review P2.4): the value in RAM changes at once; the
// write is due only when it differs from what the flash holds and a whole gap has passed since the last try.
#pragma once

#include <stdint.h>

namespace cq {
namespace core {

class DeferredSave {
 public:
  explicit DeferredSave(uint32_t gap_ms) : m_gap_ms(gap_ms) {}
  void stored(uint16_t v) { m_stored = v; }  // what the flash holds now (loaded, or written by a reset)
  bool due(uint16_t value, uint32_t now) const { return value != m_stored && now - m_tried_ms >= m_gap_ms; }
  void tried(uint32_t now) { m_tried_ms = now; }  // a write was tried (a failed one waits a whole gap too)

 private:
  uint32_t m_gap_ms;
  uint16_t m_stored = 0;
  uint32_t m_tried_ms = 0;  // boot: the first write waits a gap after power-on
};

}  // namespace core
}  // namespace cq
