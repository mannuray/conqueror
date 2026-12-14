#include <avr/pgmspace.h>

#include "app/app.h"
#include "app/comms.h"
#include "app/tasks.h"
#include "ports/clock.h"
#include "app/motion_api.h"
#include "app/camera_api.h"
#include "app/ui_api.h"

namespace cq {
namespace app {
namespace {

proto::AckStatus onHeartbeat(const uint8_t* p, uint8_t len) {
  proto::HeartbeatMsg m{};
  return proto::decode(p, len, m) ? proto::AckStatus::kOk : proto::AckStatus::kInvalidCommand;
}

proto::AckStatus onHelloAck(const uint8_t* p, uint8_t len) {
  proto::HelloAckMsg m{};
  if (!proto::decode(p, len, m)) return proto::AckStatus::kInvalidCommand;
  g_app.link.onHelloAck();
  return proto::AckStatus::kOk;
}

proto::AckStatus onHelloReq(const uint8_t* p, uint8_t len) {
  proto::HelloReqMsg m{};
  if (!proto::decode(p, len, m)) return proto::AckStatus::kInvalidCommand;
  g_app.link.onHelloReq();
  return proto::AckStatus::kOk;
}

proto::AckStatus onEspAck(const uint8_t* p, uint8_t len) {
  proto::EspAckMsg m{};
  if (!proto::decode(p, len, m)) return proto::AckStatus::kInvalidCommand;
  g_app.link.onEspAck(m.ack_seq);
  return proto::AckStatus::kOk;
}

proto::AckStatus onSettingSet(const uint8_t* p, uint8_t len) {
  proto::SettingSetMsg m{};
  if (!proto::decode(p, len, m)) return proto::AckStatus::kInvalidCommand;
  const proto::AckStatus st = g_app.settings.set(m.id, m.value);
  if (st == proto::AckStatus::kOk) applySettings();
  return st;
}

proto::AckStatus onSettingGet(const uint8_t* p, uint8_t len) {
  proto::SettingGetMsg m{};
  if (!proto::decode(p, len, m)) return proto::AckStatus::kInvalidCommand;
  int32_t v = 0;
  if (!g_app.settings.get(m.id, v)) return proto::AckStatus::kSettingUnknown;
  g_app.setting_value.id = m.id;
  g_app.setting_value.value = v;
  g_app.setting_value_pending = true;
  return proto::AckStatus::kOk;
}

proto::AckStatus onSettingsSave(const uint8_t* p, uint8_t len) {
  proto::SettingsSaveMsg m{};
  if (!proto::decode(p, len, m)) return proto::AckStatus::kInvalidCommand;
  if (g_app.saver.busy()) return proto::AckStatus::kSettingsSaveBusy;
  g_app.saver.request();
  return proto::AckStatus::kOk;
}

}  // namespace

// One route: the frame type and its ACK rule come from the generated message (`ack:` in body_frames.yaml).
template <typename Msg>
constexpr Route row(proto::AckStatus (*handler)(const uint8_t*, uint8_t)) {
  return Route{static_cast<uint8_t>(Msg::kType), handler, Msg::kAck};
}

// ROUTES-BEGIN (later tasks add rows before ROUTES-END)
const Route kRoutes[] PROGMEM = {
    row<proto::HeartbeatMsg>(onHeartbeat),
    row<proto::HelloAckMsg>(onHelloAck),
    row<proto::HelloReqMsg>(onHelloReq),
    row<proto::EspAckMsg>(onEspAck),
    row<proto::SettingSetMsg>(onSettingSet),
    row<proto::SettingGetMsg>(onSettingGet),
    row<proto::SettingsSaveMsg>(onSettingsSave),
    row<proto::DriveMsg>(onDrive),
    row<proto::StopMsg>(onStop),
    row<proto::BrakeMsg>(onBrake),
    row<proto::EnvelopeMsg>(onEnvelope),
    row<proto::OwnerHintMsg>(onOwnerHint),
    row<proto::SafetyOverrideMsg>(onSafetyOverride),
    row<proto::CalibrateMsg>(onCalibrate),
    row<proto::DriveRateMsg>(onDriveRate),
    row<proto::TurnMsg>(onTurn),
    row<proto::MoveMsg>(onMove),
    row<proto::CancelMsg>(onCancel),
    row<proto::ProfileMsg>(onProfile),
    row<proto::CamJoyMsg>(onCamJoy),
    row<proto::CamSetMsg>(onCamSet),
    row<proto::CamNudgeMsg>(onCamNudge),
    row<proto::CamHomeMsg>(onCamHome),
    row<proto::CamLockMsg>(onCamLock),
    row<proto::LedMsg>(onLed),
    row<proto::SoundMsg>(onSound),
    row<proto::ToneMsg>(onTone),
    row<proto::AudioModeMsg>(onAudioMode),
    // ROUTES-END
};
const uint8_t kRouteCount = sizeof kRoutes / sizeof kRoutes[0];

}  // namespace app
}  // namespace cq
