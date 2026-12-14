#pragma once
#include <stdint.h>

#include "generated/cq_protocol.h"

namespace cq {
namespace lite_frames {

// Spec 02 Part D / Uno Lite LLD §5: the ESP32 → Uno frames the Lite firmware knows, as one PROGMEM table (review U7c).
// The family picks the handler in lite_routes.cpp; kUnavailable frames are answered UNAVAILABLE.
enum class Family : uint8_t { kUnavailable, kLink, kMotion, kCamera, kSettings, kUi, kCalibrate };
struct FrameRoute {
  uint8_t type;
  Family family;
  bool ack;  // a handled frame: its `ack:` flag in body_frames.yaml; every unavailable frame is acked
};
// false for a type the Lite does not know (counted as unknown, never acked).
bool findRoute(uint8_t type, FrameRoute& out);

enum class FrameUse : uint8_t { kHandled, kUnavailable, kUnknown };
FrameUse frameUse(uint8_t type);
bool needsAck(uint8_t type);
uint8_t helloCaps(bool encoders_enabled);

}  // namespace lite_frames
}  // namespace cq
