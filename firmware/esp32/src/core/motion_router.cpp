#include "core/motion_router.h"

#include "cq_protocol.h"

namespace cq {
namespace core {
namespace {
bool has(uint8_t caps, proto::CapBit b) { return (caps & (1u << static_cast<uint8_t>(b))) != 0; }
}  // namespace

// Route::kForward is refused by every caller today (review 2026-12-25, system F1): the game keep-out sits on DRIVE
// frames only (BodyLink::sendDrive). Before forwarding TURN / MOVE / DRIVE_RATE to a body, put it behind the game gate.
Route routeTurn(uint8_t body_caps, uint16_t radius_cm, bool pivot) {
  if (radius_cm > 0 || pivot) {  // Plan L: arcs and pivots run in the bridge for a body with encoders
    if (has(body_caps, proto::CapBit::kMove)) return Route::kForward;
    return has(body_caps, proto::CapBit::kEncoders) ? Route::kLocal : Route::kUnavailable;
  }
  return has(body_caps, proto::CapBit::kTurn) ? Route::kForward : Route::kLocal;
}

Route routeDriveRate(uint8_t body_caps) {
  return has(body_caps, proto::CapBit::kDriveRate) ? Route::kForward : Route::kLocal;
}

Route routeMove(uint8_t body_caps) {
  if (has(body_caps, proto::CapBit::kMove)) return Route::kForward;
  return has(body_caps, proto::CapBit::kEncoders) ? Route::kLocal : Route::kUnavailable;  // Plan K: bridge MOVE
}

}  // namespace core
}  // namespace cq
