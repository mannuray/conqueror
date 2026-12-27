// How long a question waits for its answer (Tank Logo LLD §29.3, bridge LLD R35.1, R41 / review F8): one set for
// the runner's deadline and the hub's acceptance window, so one never gives up while the other still accepts.
#pragma once

#include <stdint.h>

namespace cq {
namespace logo {

inline constexpr uint32_t kAskMs = 300;      // SEE? / HOWFAR / back_ok
inline constexpr uint32_t kMapAskMs = 1000;  // the engine words' questions; none: 7052

}  // namespace logo
}  // namespace cq
