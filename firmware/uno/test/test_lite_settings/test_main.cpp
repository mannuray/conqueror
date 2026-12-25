#include <stddef.h>
#include <stdio.h>
#include <string.h>
#include <unity.h>

#include "domain/lite/settings_lite.h"

using namespace cq;

void setUp() {}
void tearDown() {}

namespace {
uint8_t g_mem[64];
uint8_t rd(uint16_t a) { return g_mem[a]; }
uint8_t id(proto::SettingId s) { return static_cast<uint8_t>(s); }
}  // namespace

void test_settings_defaults() {
  SettingsLite s;
  s.defaults();
  TEST_ASSERT_EQUAL_UINT8(110, s.values().db_start[0]);
  TEST_ASSERT_EQUAL_UINT8(90, s.values().db_keep[3]);
  TEST_ASSERT_EQUAL_UINT16(3500, s.values().heading_kp_milli);
  TEST_ASSERT_EQUAL_UINT16(1200, s.values().rate_kp_milli);
  TEST_ASSERT_EQUAL_UINT16(200, s.values().accel_limit);
  TEST_ASSERT_EQUAL_UINT8(40, s.values().turn_full);
  TEST_ASSERT_EQUAL_UINT8(15, s.values().obstacle_stop);
  TEST_ASSERT_EQUAL_UINT8(50, s.values().obstacle_slow);
}

void test_settings_set_get_and_range() {
  SettingsLite s;
  s.defaults();
  TEST_ASSERT_EQUAL(proto::AckStatus::kOk, s.set(id(proto::SettingId::kGyroBiasZ), -17));
  int32_t v = 0;
  TEST_ASSERT_TRUE(s.get(id(proto::SettingId::kGyroBiasZ), v));
  TEST_ASSERT_EQUAL_INT32(-17, v);
  TEST_ASSERT_EQUAL(proto::AckStatus::kSettingOutOfRange, s.set(id(proto::SettingId::kObstacleStop), 4));
  TEST_ASSERT_EQUAL(proto::AckStatus::kOk, s.set(id(proto::SettingId::kDeadbandStartRRev), 120));
  TEST_ASSERT_EQUAL_UINT8(120, s.values().db_start[3]);
}

// Review 2026-12-25 (A2): every setting the Lite keeps matches protocol/defs/settings.yaml (min, max, default) -
// the Lite's own copy of the ranges cannot drift unseen. Obstacle stop / slow are set apart first (their order).
void test_lite_ranges_match_the_protocol_descriptors() {
  const size_t n = sizeof proto::kSettingDescriptors / sizeof proto::kSettingDescriptors[0];
  for (size_t i = 0; i < n; ++i) {
    const proto::SettingDescriptor& d = proto::kSettingDescriptors[i];
    SettingsLite s;
    s.defaults();
    int32_t v = 0;
    if (!s.get(d.id, v)) continue;  // not kept on the Lite
    char msg[24];
    snprintf(msg, sizeof msg, "setting %u", static_cast<unsigned>(d.id));
    TEST_ASSERT_EQUAL_INT32_MESSAGE(d.def, v, msg);
    s.set(id(proto::SettingId::kObstacleStop), 5);
    s.set(id(proto::SettingId::kObstacleSlow), 200);
    TEST_ASSERT_EQUAL_MESSAGE(proto::AckStatus::kOk, s.set(d.id, d.min), msg);
    TEST_ASSERT_EQUAL_MESSAGE(proto::AckStatus::kOk, s.set(d.id, d.max), msg);
    TEST_ASSERT_EQUAL_MESSAGE(proto::AckStatus::kSettingOutOfRange, s.set(d.id, d.min - 1), msg);
    TEST_ASSERT_EQUAL_MESSAGE(proto::AckStatus::kSettingOutOfRange, s.set(d.id, d.max + 1), msg);
  }
}

// Review 2026-12-25 (A2): the obstacle stop distance stays below the slow-down distance, as on the Full profile -
// slow <= stop would silently switch the slow zone off.
void test_lite_obstacle_stop_stays_below_slow() {
  SettingsLite s;
  s.defaults();  // stop 15, slow 50
  TEST_ASSERT_EQUAL(proto::AckStatus::kSettingOutOfRange, s.set(id(proto::SettingId::kObstacleStop), 50));
  TEST_ASSERT_EQUAL(proto::AckStatus::kSettingOutOfRange, s.set(id(proto::SettingId::kObstacleSlow), 15));
  TEST_ASSERT_EQUAL(proto::AckStatus::kOk, s.set(id(proto::SettingId::kObstacleStop), 49));
  TEST_ASSERT_EQUAL(proto::AckStatus::kOk, s.set(id(proto::SettingId::kObstacleSlow), 50));
}

void test_settings_unknown_id_is_unavailable() {
  SettingsLite s;
  s.defaults();
  TEST_ASSERT_EQUAL(proto::AckStatus::kUnavailable, s.set(id(proto::SettingId::kServoSpeed), 100));
  int32_t v = 0;
  TEST_ASSERT_FALSE(s.get(id(proto::SettingId::kServoSpeed), v));
}

void test_settings_round_trip_through_eeprom_block() {
  SettingsLite a;
  a.defaults();
  a.set(id(proto::SettingId::kPidHeadingKp), 4000);
  memset(g_mem, 0xFF, sizeof g_mem);
  const uint8_t n = a.encode(g_mem + SettingsLite::kAddr);
  TEST_ASSERT_EQUAL_UINT8(SettingsLite::kBlockSize, n);
  SettingsLite b;
  TEST_ASSERT_TRUE(b.load(rd));
  TEST_ASSERT_EQUAL_UINT16(4000, b.values().heading_kp_milli);
}

// Deep review 2026-12-25: a saved stop / slow pair beyond the defaults (stop 60, slow 100) loads - the order is
// checked on the loaded pair, not the stored stop against the default slow (that wiped every setting at boot).
void test_a_saved_stop_above_the_default_slow_loads() {
  SettingsLite a;
  a.defaults();
  TEST_ASSERT_EQUAL(proto::AckStatus::kOk, a.set(id(proto::SettingId::kObstacleSlow), 100));
  TEST_ASSERT_EQUAL(proto::AckStatus::kOk, a.set(id(proto::SettingId::kObstacleStop), 60));
  a.set(id(proto::SettingId::kPanTrim), -50);
  memset(g_mem, 0xFF, sizeof g_mem);
  a.encode(g_mem + SettingsLite::kAddr);
  SettingsLite b;
  TEST_ASSERT_TRUE(b.load(rd));
  TEST_ASSERT_EQUAL_UINT8(60, b.values().obstacle_stop);
  TEST_ASSERT_EQUAL_UINT8(100, b.values().obstacle_slow);
  TEST_ASSERT_EQUAL_INT16(-50, b.values().pan_trim);
}

void test_settings_garbage_eeprom_gives_defaults() {
  SettingsLite s;
  memset(g_mem, 0xA5, sizeof g_mem);  // someone else's bytes (ELEGOO / full firmware layout)
  TEST_ASSERT_FALSE(s.load(rd));
  TEST_ASSERT_EQUAL_UINT16(3500, s.values().heading_kp_milli);
  SettingsLite good;
  good.defaults();
  good.encode(g_mem);
  g_mem[6] ^= 0x01;  // one flipped bit in the data → CRC fails → defaults
  TEST_ASSERT_FALSE(s.load(rd));
}

// Plan E deferred minor: a CRC-valid block with an out-of-range value (e.g. a stop distance of 0 that
// would switch off the obstacle brake) is not trusted: defaults are used, as for a bad CRC.
void test_settings_out_of_range_block_gives_defaults() {
  SettingsLite s;
  s.defaults();
  TEST_ASSERT_EQUAL_UINT8(SettingsLite::kBlockSize, s.encode(g_mem));
  g_mem[3 + offsetof(LiteSettings, obstacle_stop)] = 0;  // below the 5 cm minimum
  g_mem[3 + sizeof(LiteSettings)] = proto::crc8(g_mem + 2, static_cast<uint8_t>(sizeof(LiteSettings) + 1));
  SettingsLite r;
  TEST_ASSERT_FALSE(r.load(rd));
  TEST_ASSERT_EQUAL_UINT8(15, r.values().obstacle_stop);
  g_mem[3 + offsetof(LiteSettings, obstacle_stop)] = 20;  // in range: loaded
  g_mem[3 + sizeof(LiteSettings)] = proto::crc8(g_mem + 2, static_cast<uint8_t>(sizeof(LiteSettings) + 1));
  TEST_ASSERT_TRUE(r.load(rd));
  TEST_ASSERT_EQUAL_UINT8(20, r.values().obstacle_stop);
}

void test_settings_track_balance_range() {
  SettingsLite s;
  s.defaults();
  TEST_ASSERT_EQUAL(proto::AckStatus::kOk, s.set(id(proto::SettingId::kTrackBalance), 19));
  int32_t v = 0;
  TEST_ASSERT_TRUE(s.get(id(proto::SettingId::kTrackBalance), v));
  TEST_ASSERT_EQUAL_INT32(19, v);
  TEST_ASSERT_EQUAL(proto::AckStatus::kSettingOutOfRange, s.set(id(proto::SettingId::kTrackBalance), 101));
}

// Plan J review focus 1: a block saved before plan J (no track_balance) still loads; the new field takes its default.
void test_settings_previous_block_still_loads() {
  SettingsLite s;
  s.defaults();
  s.set(id(proto::SettingId::kEncodersEnabled), 1);
  const uint8_t old_size = static_cast<uint8_t>(offsetof(LiteSettings, track_balance));
  uint8_t full[SettingsLite::kBlockSize];
  s.encode(full);
  g_mem[0] = SettingsLite::kMagic0;
  g_mem[1] = SettingsLite::kMagic1;
  g_mem[2] = old_size;
  memcpy(g_mem + 3, full + 3, old_size);
  g_mem[3 + old_size] = proto::crc8(g_mem + 2, static_cast<uint8_t>(old_size + 1));
  SettingsLite r;
  TEST_ASSERT_TRUE(r.load(rd));
  TEST_ASSERT_EQUAL_UINT8(1, r.values().encoders_enabled);
  TEST_ASSERT_EQUAL_INT16(0, r.values().track_balance);
}

// Uno Lite LLD §22: the camera centre trims (ids 27 / 28), ±30.0° in 0.1° steps, default 0.
void test_settings_camera_trims() {
  SettingsLite s;
  s.defaults();
  int32_t v = 1;
  TEST_ASSERT_TRUE(s.get(id(proto::SettingId::kPanTrim), v));
  TEST_ASSERT_EQUAL_INT32(0, v);
  TEST_ASSERT_EQUAL(proto::AckStatus::kOk, s.set(id(proto::SettingId::kPanTrim), -50));
  TEST_ASSERT_EQUAL(proto::AckStatus::kOk, s.set(id(proto::SettingId::kTiltTrim), 300));
  TEST_ASSERT_TRUE(s.get(id(proto::SettingId::kPanTrim), v));
  TEST_ASSERT_EQUAL_INT32(-50, v);
  TEST_ASSERT_EQUAL_INT16(300, s.values().tilt_trim);
  TEST_ASSERT_EQUAL(proto::AckStatus::kSettingOutOfRange, s.set(id(proto::SettingId::kPanTrim), -301));
  TEST_ASSERT_EQUAL(proto::AckStatus::kSettingOutOfRange, s.set(id(proto::SettingId::kTiltTrim), 301));
  uint8_t n = s.encode(g_mem);
  TEST_ASSERT_EQUAL_UINT8(SettingsLite::kBlockSize, n);
  SettingsLite r;
  TEST_ASSERT_TRUE(r.load(rd));
  TEST_ASSERT_EQUAL_INT16(-50, r.values().pan_trim);
  TEST_ASSERT_EQUAL_INT16(300, r.values().tilt_trim);
}

// A block saved before the trims (plan J's size) still loads; the trims take their default 0.
void test_settings_block_before_the_trims_still_loads() {
  SettingsLite s;
  s.defaults();
  s.set(id(proto::SettingId::kTrackBalance), 19);
  const uint8_t old_size = static_cast<uint8_t>(offsetof(LiteSettings, pan_trim));
  uint8_t full[SettingsLite::kBlockSize];
  s.encode(full);
  g_mem[0] = SettingsLite::kMagic0;
  g_mem[1] = SettingsLite::kMagic1;
  g_mem[2] = old_size;
  memcpy(g_mem + 3, full + 3, old_size);
  g_mem[3 + old_size] = proto::crc8(g_mem + 2, static_cast<uint8_t>(old_size + 1));
  SettingsLite r;
  TEST_ASSERT_TRUE(r.load(rd));
  TEST_ASSERT_EQUAL_INT16(19, r.values().track_balance);
  TEST_ASSERT_EQUAL_INT16(0, r.values().pan_trim);
  TEST_ASSERT_EQUAL_INT16(0, r.values().tilt_trim);
}

int main() {
  UNITY_BEGIN();
  RUN_TEST(test_settings_defaults);
  RUN_TEST(test_settings_set_get_and_range);
  RUN_TEST(test_lite_ranges_match_the_protocol_descriptors);
  RUN_TEST(test_lite_obstacle_stop_stays_below_slow);
  RUN_TEST(test_settings_unknown_id_is_unavailable);
  RUN_TEST(test_settings_round_trip_through_eeprom_block);
  RUN_TEST(test_a_saved_stop_above_the_default_slow_loads);
  RUN_TEST(test_settings_garbage_eeprom_gives_defaults);
  RUN_TEST(test_settings_out_of_range_block_gives_defaults);
  RUN_TEST(test_settings_track_balance_range);
  RUN_TEST(test_settings_previous_block_still_loads);
  RUN_TEST(test_settings_camera_trims);
  RUN_TEST(test_settings_block_before_the_trims_still_loads);
  return UNITY_END();
}
