#include "domain/lite/encoder_lite.h"

#include "domain/lite/stall_guard_lite.h"

namespace cq {

void EncoderLite::update(int32_t count, uint32_t period_us, uint32_t last_edge_us, uint32_t now_us) {
  m_count = count;
  if (period_us == 0 || static_cast<uint32_t>(now_us - last_edge_us) > kStaleUs) {
    m_cps = 0;
    return;
  }
  const uint32_t cps = 1000000UL / period_us;
  m_cps = static_cast<uint16_t>(cps > 65535UL ? 65535UL : cps);
}

static_assert(StallGuardLite::kMaxCps == 2500, "speedPctLite divides by 25: 100 % = 2500 counts/s");

int8_t speedPctLite(uint16_t cps, int16_t pwm_sign_source, bool enabled) {
  if (!enabled) return -128;
  const uint16_t q = static_cast<uint16_t>(cps / 25u);
  const int8_t pct = static_cast<int8_t>(q > 127u ? 127u : q);
  return pwm_sign_source < 0 ? static_cast<int8_t>(-pct) : pct;
}

}  // namespace cq
