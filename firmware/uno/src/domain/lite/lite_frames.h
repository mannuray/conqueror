#pragma once
#include <stdint.h>

#include "generated/cq_protocol.h"

namespace cq {
namespace lite_frames {

enum class FrameUse : uint8_t { kHandled, kUnavailable, kUnknown };
// Spec 02 Part D / Uno Lite LLD §5: which ESP32 → Uno frames the Lite firmware implements.
FrameUse frameUse(uint8_t type);
// ACK rules: a handled frame as its `ack:` flag in body_frames.yaml (proto::frameAcked: DRIVE, OWNER_HINT, CAM_JOY and
// the link frames are not acked); every unavailable frame is acked UNAVAILABLE; unknown types never.
bool needsAck(uint8_t type);
uint8_t helloCaps(bool encoders_enabled);

}  // namespace lite_frames
}  // namespace cq
