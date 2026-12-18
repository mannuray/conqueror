#include <unity.h>

#include "domain/lite/lite_frames.h"
#include "domain/lite/lite_telemetry.h"

using namespace cq;
using lite_frames::FrameUse;

void setUp() {}
void tearDown() {}

namespace {
uint8_t t(proto::FrameType f) { return static_cast<uint8_t>(f); }
}  // namespace

void test_frames_driving_is_handled() {
  TEST_ASSERT_EQUAL(FrameUse::kHandled, lite_frames::frameUse(t(proto::FrameType::kDrive)));
  TEST_ASSERT_EQUAL(FrameUse::kHandled, lite_frames::frameUse(t(proto::FrameType::kStop)));
  TEST_ASSERT_EQUAL(FrameUse::kHandled, lite_frames::frameUse(t(proto::FrameType::kEnvelope)));
  TEST_ASSERT_EQUAL(FrameUse::kHandled, lite_frames::frameUse(t(proto::FrameType::kCamSet)));
  TEST_ASSERT_TRUE(lite_frames::needsAck(t(proto::FrameType::kStop)));
  TEST_ASSERT_FALSE(lite_frames::needsAck(t(proto::FrameType::kDrive)));
}

void test_frames_unsupported_are_unavailable() {
  const proto::FrameType gone[] = {proto::FrameType::kTurn, proto::FrameType::kMove, proto::FrameType::kDriveRate,
                                   proto::FrameType::kCancel, proto::FrameType::kProfile,
                                   proto::FrameType::kSafetyOverride};
  for (const proto::FrameType f : gone) {
    TEST_ASSERT_EQUAL(FrameUse::kUnavailable, lite_frames::frameUse(t(f)));
    TEST_ASSERT_TRUE(lite_frames::needsAck(t(f)));  // the sender learns why nothing happened
  }
  TEST_ASSERT_EQUAL(FrameUse::kUnknown, lite_frames::frameUse(0x7F));
}

void test_frames_hello_caps() {
  const uint8_t audio = 1u << static_cast<uint8_t>(proto::CapBit::kAudioLed);
  TEST_ASSERT_EQUAL_UINT8(audio, lite_frames::helloCaps(false));
  TEST_ASSERT_EQUAL_UINT8(audio | 1u, lite_frames::helloCaps(true));
}

// Spec 02 §D4 (owner, option A): the phone/AI sound and LED commands of §A9 are handled.
void test_frames_sound_and_led_handled() {
  const proto::FrameType on[] = {proto::FrameType::kSound, proto::FrameType::kTone, proto::FrameType::kAudioMode,
                                 proto::FrameType::kLed};
  for (const proto::FrameType f : on) {
    TEST_ASSERT_EQUAL(FrameUse::kHandled, lite_frames::frameUse(t(f)));
    TEST_ASSERT_TRUE(lite_frames::needsAck(t(f)));
  }
}

// Final review I1: TELEM_SLOW carries the same safety-state bits as the full firmware, and the hw byte.
void test_slow_flags_safety_state() {
  const uint32_t f = lite_telemetry::slowFlags(0, false, true, false, true, proto::AudioModeValue::kNormal);
  TEST_ASSERT_TRUE(f & (1UL << static_cast<uint8_t>(proto::SlowFlagBit::kBrakeOff)));
  TEST_ASSERT_TRUE(f & (1UL << static_cast<uint8_t>(proto::SlowFlagBit::kEnvelope)));
  TEST_ASSERT_TRUE(f & (1UL << static_cast<uint8_t>(proto::SlowFlagBit::kLinkLost)));
  TEST_ASSERT_TRUE(f & (1UL << static_cast<uint8_t>(proto::SlowFlagBit::kDeadman)));
  const uint32_t battlow = 1UL << static_cast<uint8_t>(proto::SlowFlagBit::kBattLow);
  // bits 4..7 (muted, quiet, envelope, deadman) are rewritten every time; battery bits are kept
  TEST_ASSERT_EQUAL_UINT32(battlow, lite_telemetry::slowFlags(battlow | 0xF0, true, false, true, false,
                                                              proto::AudioModeValue::kNormal) & 0xFF);
}

// Second review I1: mute (IR key 7 / AUDIO_MODE) and quiet are reported, as the full firmware does.
void test_slow_flags_audio_mode() {
  const uint32_t muted = 1UL << static_cast<uint8_t>(proto::SlowFlagBit::kMuted);
  const uint32_t quiet = 1UL << static_cast<uint8_t>(proto::SlowFlagBit::kQuiet);
  TEST_ASSERT_EQUAL_UINT32(muted, lite_telemetry::slowFlags(0, true, false, true, false, proto::AudioModeValue::kMute) & (muted | quiet));
  TEST_ASSERT_EQUAL_UINT32(quiet, lite_telemetry::slowFlags(0, true, false, true, false, proto::AudioModeValue::kQuiet) & (muted | quiet));
}

void test_hw_byte() {
  TEST_ASSERT_EQUAL_UINT8(0x06, lite_telemetry::hwByte(false, true, true));
  TEST_ASSERT_EQUAL_UINT8(0x01, lite_telemetry::hwByte(true, false, false));
}


namespace {
// The Lite's frame rules as they were hand-written before review U7 (three switches): the reference for every type.
FrameUse oldUse(uint8_t type) {
  using F = proto::FrameType;
  switch (static_cast<F>(type)) {
    case F::kHeartbeat: case F::kHelloAck: case F::kHelloReq: case F::kEspAck:
    case F::kDrive: case F::kStop: case F::kBrake: case F::kEnvelope: case F::kOwnerHint:
    case F::kCamJoy: case F::kCamSet: case F::kCamNudge: case F::kCamHome: case F::kCamLock:
    case F::kSettingSet: case F::kSettingGet: case F::kSettingsSave:
    case F::kSound: case F::kTone: case F::kAudioMode: case F::kLed:
    case F::kCalibrate:
      return FrameUse::kHandled;
    case F::kDriveRate: case F::kTurn: case F::kMove: case F::kCancel: case F::kProfile:
    case F::kSafetyOverride:
      return FrameUse::kUnavailable;
    default:
      return FrameUse::kUnknown;
  }
}
bool oldAck(uint8_t type) {
  using F = proto::FrameType;
  switch (static_cast<F>(type)) {
    case F::kHeartbeat: case F::kHelloAck: case F::kHelloReq: case F::kEspAck:
    case F::kDrive: case F::kOwnerHint: case F::kCamJoy:
      return false;
    default:
      return oldUse(type) != FrameUse::kUnknown;
  }
}
}  // namespace

// Review U7: the ACK rule now comes from the YAML (proto::frameAcked) - the same answer as before for all 256 types.
void test_frames_same_rules_for_every_type() {
  for (uint16_t i = 0; i < 256; ++i) {
    const uint8_t type = static_cast<uint8_t>(i);
    TEST_ASSERT_EQUAL_MESSAGE(oldUse(type), lite_frames::frameUse(type), "frameUse");
    TEST_ASSERT_EQUAL_MESSAGE(oldAck(type), lite_frames::needsAck(type), "needsAck");
  }
}

namespace {
// The old family dispatch (lite_routes.cpp handle(), before review U7c).
lite_frames::Family oldFamily(uint8_t type) {
  using F = proto::FrameType;
  using lite_frames::Family;
  switch (static_cast<F>(type)) {
    case F::kHeartbeat: case F::kHelloAck: case F::kHelloReq: case F::kEspAck: return Family::kLink;
    case F::kDrive: case F::kStop: case F::kBrake: case F::kEnvelope: case F::kOwnerHint: return Family::kMotion;
    case F::kCamJoy: case F::kCamSet: case F::kCamNudge: case F::kCamHome: case F::kCamLock: return Family::kCamera;
    case F::kSettingSet: case F::kSettingGet: case F::kSettingsSave: return Family::kSettings;
    case F::kLed: case F::kSound: case F::kTone: case F::kAudioMode: return Family::kUi;
    case F::kCalibrate: return Family::kCalibrate;
    default: return Family::kUnavailable;
  }
}
}  // namespace

// Review U7c: the route table sends every type to the handler family the old switch did (STOP to motion, ...).
void test_route_table_families_as_before() {
  for (uint16_t i = 0; i < 256; ++i) {
    const uint8_t type = static_cast<uint8_t>(i);
    lite_frames::FrameRoute r{};
    const bool found = lite_frames::findRoute(type, r);
    TEST_ASSERT_EQUAL_MESSAGE(oldUse(type) != FrameUse::kUnknown, found, "known");
    if (!found) continue;
    TEST_ASSERT_EQUAL_UINT8(type, r.type);
    if (oldUse(type) == FrameUse::kHandled) {
      TEST_ASSERT_EQUAL_MESSAGE(oldFamily(type), r.family, "family");
    } else {
      TEST_ASSERT_EQUAL_MESSAGE(lite_frames::Family::kUnavailable, r.family, "unavailable");
    }
  }
}

// Uno Lite LLD §21: CALIBRATE is handled now (SELF_TEST re-runs the boot self-test; other scripts UNAVAILABLE).
void test_calibrate_is_handled_for_self_test() {
  TEST_ASSERT_EQUAL(static_cast<int>(cq::lite_frames::FrameUse::kHandled),
                    static_cast<int>(cq::lite_frames::frameUse(static_cast<uint8_t>(cq::proto::FrameType::kCalibrate))));
}

int main() {
  UNITY_BEGIN();
  RUN_TEST(test_frames_driving_is_handled);
  RUN_TEST(test_frames_same_rules_for_every_type);
  RUN_TEST(test_route_table_families_as_before);
  RUN_TEST(test_frames_unsupported_are_unavailable);
  RUN_TEST(test_frames_hello_caps);
  RUN_TEST(test_frames_sound_and_led_handled);
  RUN_TEST(test_slow_flags_safety_state);
  RUN_TEST(test_slow_flags_audio_mode);
  RUN_TEST(test_hw_byte);
  RUN_TEST(test_calibrate_is_handled_for_self_test);
  return UNITY_END();
}
