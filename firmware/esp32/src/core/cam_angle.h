// The camera's angle convention (bridge LLD R22, R41 / review F11): an angle from the centre in 0.1 deg (right and
// up are +) to the Uno's servo value (900 at the centre, right / up the smaller). Only the conversion is shared:
// the page refuses an angle beyond the servos' range, Logo clamps it.
#pragma once

#include <stdint.h>

namespace cq {
namespace core {

constexpr int32_t camServoDd(int32_t tenths_from_centre) { return 900 - tenths_from_centre; }

}  // namespace core
}  // namespace cq
