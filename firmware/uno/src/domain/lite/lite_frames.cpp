#include "domain/lite/lite_frames.h"

#include <string.h>

#ifdef CQ_HOST_TEST
#define CQ_READ_P(dst, src, n) memcpy((dst), (src), (n))
#else
#include <avr/pgmspace.h>
#define CQ_READ_P(dst, src, n) memcpy_P((dst), (src), (n))
#endif

namespace cq {
namespace lite_frames {

namespace {
template <typename Msg>
constexpr FrameRoute handled(Family f) {
  return FrameRoute{static_cast<uint8_t>(Msg::kType), f, Msg::kAck};
}
template <typename Msg>
constexpr FrameRoute unavailable() {
  return FrameRoute{static_cast<uint8_t>(Msg::kType), Family::kUnavailable, true};  // the sender learns why
}

using namespace proto;
const FrameRoute kRoutes[] PROGMEM = {
    handled<HeartbeatMsg>(Family::kLink),
    handled<HelloAckMsg>(Family::kLink),
    handled<HelloReqMsg>(Family::kLink),
    handled<EspAckMsg>(Family::kLink),
    handled<DriveMsg>(Family::kMotion),
    handled<StopMsg>(Family::kMotion),
    handled<BrakeMsg>(Family::kMotion),
    handled<EnvelopeMsg>(Family::kMotion),
    handled<OwnerHintMsg>(Family::kMotion),
    handled<CamJoyMsg>(Family::kCamera),
    handled<CamSetMsg>(Family::kCamera),
    handled<CamNudgeMsg>(Family::kCamera),
    handled<CamHomeMsg>(Family::kCamera),
    handled<CamLockMsg>(Family::kCamera),
    handled<SettingSetMsg>(Family::kSettings),
    handled<SettingGetMsg>(Family::kSettings),
    handled<SettingsSaveMsg>(Family::kSettings),
    handled<SoundMsg>(Family::kUi),  // spec 02 §D4
    handled<ToneMsg>(Family::kUi),
    handled<AudioModeMsg>(Family::kUi),
    handled<LedMsg>(Family::kUi),
    handled<CalibrateMsg>(Family::kCalibrate),  // Uno Lite LLD §21: only script SELF_TEST (others UNAVAILABLE)
    unavailable<DriveRateMsg>(),
    unavailable<TurnMsg>(),
    unavailable<MoveMsg>(),
    unavailable<CancelMsg>(),
    unavailable<ProfileMsg>(),
    unavailable<SafetyOverrideMsg>(),
};
constexpr uint8_t kRouteCount = sizeof kRoutes / sizeof kRoutes[0];
}  // namespace

bool findRoute(uint8_t type, FrameRoute& out) {
  for (uint8_t i = 0; i < kRouteCount; ++i) {
    CQ_READ_P(&out, &kRoutes[i], sizeof out);
    if (out.type == type) return true;
  }
  return false;
}

FrameUse frameUse(uint8_t type) {
  FrameRoute r{};
  if (!findRoute(type, r)) return FrameUse::kUnknown;
  return r.family == Family::kUnavailable ? FrameUse::kUnavailable : FrameUse::kHandled;
}

bool needsAck(uint8_t type) {
  FrameRoute r{};
  return findRoute(type, r) && r.ack;
}

uint8_t helloCaps(bool encoders_enabled) {
  const uint8_t audio = static_cast<uint8_t>(1u << static_cast<uint8_t>(proto::CapBit::kAudioLed));
  const uint8_t enc = static_cast<uint8_t>(1u << static_cast<uint8_t>(proto::CapBit::kEncoders));
  return static_cast<uint8_t>(audio | (encoders_enabled ? enc : 0u));
}

}  // namespace lite_frames
}  // namespace cq
