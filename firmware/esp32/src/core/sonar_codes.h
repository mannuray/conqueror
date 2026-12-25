// The forward sonar's two reserved readings in TELEM_FAST dist_mm (protocol/defs/body_frames.yaml, `sentinel`).
// Every real reading is below kSonarFaultMm. Review 2: one place instead of bare 65535 / 65534.
#pragma once

#include <stdint.h>

namespace cq {
namespace core {

constexpr uint16_t kSonarClearMm = 65535;  // no echo: nothing in range ahead
constexpr uint16_t kSonarFaultMm = 65534;  // the sensor failed

inline bool sonarReal(uint16_t mm) { return mm < kSonarFaultMm; }

}  // namespace core
}  // namespace cq
