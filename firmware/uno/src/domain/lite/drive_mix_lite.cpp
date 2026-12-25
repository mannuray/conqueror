#include "domain/lite/drive_mix_lite.h"

namespace cq {

namespace {
// TELEM dist_mm at or above this is no reading (0xFFFE sensor fault, 0xFFFF no echo: protocol body_frames.yaml
// sentinels) - the brake acts only on a real distance (deep review 2: named, was a bare 0xFFFE).
constexpr uint16_t kDistNoReadingMm = 0xFFFE;
// The slowest a track may slow down (%/s): twice the default accel_limit 200, 100 % to 0 in 0.25 s (spec 02: stops
// within ~0.3 s).
constexpr uint16_t kSlowMinPctS = 400;
int16_t absI(int16_t v) { return v < 0 ? static_cast<int16_t>(-v) : v; }
int16_t clampI(int16_t v, int16_t lo, int16_t hi) { return v < lo ? lo : (v > hi ? hi : v); }

// floor(sqrt(n)) for n < 2^16 (bit by bit, no floats): the stick distance |(v, w)| exactly.
uint16_t isqrt16(uint16_t n) {
  uint16_t r = 0;
  for (uint16_t bit = 1u << 14; bit != 0; bit >>= 2) {
    if (n >= r + bit) {
      n = static_cast<uint16_t>(n - (r + bit));
      r = static_cast<uint16_t>((r >> 1) + bit);
    } else {
      r >>= 1;
    }
  }
  return r;
}

// Spec 02 §A4.1: the driver's steering by stick angle. Stick distance m sets the outer track; the sideways
// share t (‰) slows the inner track: 1000‰ straight, 0 at 75° (t = 789, pivot), -1000‰ fully sideways (spin
// only within ±15° of sideways). Reversing mirrors it so both tracks run backwards. Pure axes give the old mix.
Tracks angleMixLite(int16_t v, int16_t w) {
  const int16_t a = absI(v), b = absI(w);
  const int16_t m = clampI(static_cast<int16_t>(isqrt16(static_cast<uint16_t>(a * a + b * b))), 0, 100);
  const int16_t t = static_cast<int16_t>(static_cast<int32_t>(b) * 1000 / (a + b));  // b != 0 here
  constexpr int16_t kPivotT = 789;  // tan(75°) / (1 + tan(75°))
  const int16_t r = t <= kPivotT ? static_cast<int16_t>(1000 - static_cast<int32_t>(t) * 1000 / kPivotT)
                                 : static_cast<int16_t>(-static_cast<int32_t>(t - kPivotT) * 1000 / (1000 - kPivotT));
  const int16_t inner = static_cast<int16_t>(static_cast<int32_t>(m) * r / 1000);
  if (v >= 0) return w > 0 ? Tracks{inner, m} : Tracks{m, inner};
  return w > 0 ? Tracks{static_cast<int16_t>(-m), static_cast<int16_t>(-inner)}
               : Tracks{static_cast<int16_t>(-inner), static_cast<int16_t>(-m)};
}
}  // namespace

// w_steer != 0: the driver steers (heading hold then gives w_ctrl = 0) → angle mix. w_steer == 0: straight
// driving + gyro correction → the arcade mix, unchanged (turning priority: speed given up to keep the turn).
// turn_full_pct no longer scales the stick (§A4.1); kept in the signature for the setting's compatibility.
Tracks mixLite(int8_t v8, int8_t w_steer, int8_t w_ctrl, uint8_t /*turn_full_pct*/) {
  int16_t v = v8;
  if (w_steer != 0) return angleMixLite(v, w_steer);
  const int16_t w = clampI(w_ctrl, -100, 100);
  const int16_t excess = static_cast<int16_t>(absI(v) + absI(w) - 100);
  if (excess > 0) v = static_cast<int16_t>(v > 0 ? v - excess : v + excess);
  return Tracks{static_cast<int16_t>(v - w), static_cast<int16_t>(v + w)};
}

Tracks liteMix(int8_t v, int8_t w_steer, int8_t w_ctrl, bool auto_src, uint8_t turn_full_pct) {
  if (!auto_src) return mixLite(v, w_steer, w_ctrl, turn_full_pct);
  const int16_t w = clampI(static_cast<int16_t>(w_steer + w_ctrl), -100, 100);
  return mixLite(v, 0, static_cast<int8_t>(w), turn_full_pct);
}

Tracks balanceTracks(Tracks t, int16_t balance_pm) {
  if (balance_pm == 0 || t.l == 0 || t.r == 0 || ((t.l > 0) != (t.r > 0))) return t;
  const int32_t fl = 1000 - balance_pm / 2, fr = 1000 + (balance_pm - balance_pm / 2);
  int32_t l = static_cast<int32_t>(t.l < 0 ? -t.l : t.l) * fl / 1000;
  int32_t r = static_cast<int32_t>(t.r < 0 ? -t.r : t.r) * fr / 1000;
  if (l > 100) l = 100;
  if (r > 100) r = 100;
  t.l = static_cast<int16_t>(t.l < 0 ? -l : l);
  t.r = static_cast<int16_t>(t.r < 0 ? -r : r);
  return t;
}

Tracks capLite(Tracks t, uint8_t cap_pct, uint16_t dist_mm, uint8_t stop_cm, uint8_t slow_cm, bool brake_on,
               bool& capped) {
  capped = false;
  const int16_t m = absI(t.l) > absI(t.r) ? absI(t.l) : absI(t.r);
  if (m > cap_pct && m > 0) {
    t.l = static_cast<int16_t>(static_cast<int32_t>(t.l) * cap_pct / m);
    t.r = static_cast<int16_t>(static_cast<int32_t>(t.r) * cap_pct / m);
    capped = true;
  }
  const uint16_t stop_mm = static_cast<uint16_t>(stop_cm) * 10u;
  const uint16_t slow_mm = static_cast<uint16_t>(slow_cm) * 10u;
  if (brake_on && t.l + t.r > 0 && dist_mm < kDistNoReadingMm && dist_mm < slow_mm && slow_mm > stop_mm) {
    const int32_t f = dist_mm <= stop_mm ? 0 : static_cast<int32_t>(dist_mm - stop_mm) * 1000 / (slow_mm - stop_mm);
    t.l = static_cast<int16_t>(t.l * f / 1000);
    t.r = static_cast<int16_t>(t.r * f / 1000);
  }
  return t;
}

int16_t RampLite::step(int16_t target_pct, uint16_t accel_pct_s) {
  const int16_t target = static_cast<int16_t>(target_pct * 10);
  const bool same_sign = m_pm == 0 || (target >= 0) == (m_pm > 0);
  const bool accelerating = same_sign && absI(target) > absI(m_pm);
  // Review 2026-12-25 (S1): slowing (a STOP, the deadman, link loss, a reversal) never follows a slow accel setting
  // or envelope cap - at least kSlowMinPctS; the caps only limit speeding up.
  const uint16_t slow = accel_pct_s * 2u > kSlowMinPctS ? static_cast<uint16_t>(accel_pct_s * 2u) : kSlowMinPctS;
  int16_t max_step = static_cast<int16_t>((accelerating ? accel_pct_s : slow) / 10u);
  if (max_step < 1) max_step = 1;
  const int16_t diff = static_cast<int16_t>(target - m_pm);
  m_pm = static_cast<int16_t>(m_pm + clampI(diff, static_cast<int16_t>(-max_step), max_step));
  return m_pm;
}

int16_t toPwmLite(int16_t pm, bool moving, uint8_t start_pwm, uint8_t keep_pwm) {
  const int16_t mag = absI(pm);
  if (mag < 5) return 0;
  const int16_t base = moving ? keep_pwm : start_pwm;
  int32_t pwm = base + static_cast<int32_t>(mag > 1000 ? 1000 : mag) * (255 - base) / 1000;
  if (pwm > 255) pwm = 255;
  return static_cast<int16_t>(pm < 0 ? -pwm : pwm);
}

}  // namespace cq
