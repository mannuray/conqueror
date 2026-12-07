// WsJson: frames/snapshot -> the JSON the Basic Drive page reads (bridge LLD R2.9).
#include <stdio.h>
#include <string.h>
#include <unity.h>

#include "core/wifi_store.h"

#include "core/ws_json.h"
#include "core/ws_json_skill.h"

using namespace cq::core;
namespace proto = cq::proto;

namespace {
char buf[kWsJsonMax];
const OwnerView kNone{"none", ""};
}  // namespace

void setUp() { memset(buf, 0, sizeof(buf)); }
void tearDown() {}

void test_ack_reason_table_matches_generated_codes() {
  for (uint8_t i = 0; i <= static_cast<uint8_t>(proto::AckStatus::kRoleForbidden); ++i) {
    TEST_ASSERT_EQUAL(proto::kAckStatusCode[i], ackReasonCode(i));
  }
}

void test_tf_scaling_and_sentinels() {
  TankSnapshot s;
  TEST_ASSERT_EQUAL(0, jsonTf(buf, sizeof(buf), 1, s));  // nothing before the first TELEM_FAST
  s.fast_valid = true;
  s.fast.uno_ms = 1234;
  s.fast.yaw = 9050;     // 90.50 deg
  s.fast.pitch = -125;   // -1.25 deg
  s.fast.roll = 300;     // 3.00 deg
  s.fast.dist_mm = 424;  // 42 cm
  s.fast.pan = -155;     // -15.5 deg
  s.fast.tilt = 200;
  s.fast.yaw_rate = -125;  // 0.1 deg/s → -12.5 (spec 01 §6.1, Plan F)
  s.fast.spd_cmd_l = 40;
  s.fast.spd_cmd_r = -40;
  s.fast.flags = 1u << static_cast<unsigned>(proto::FastFlagBit::kCamMoving);
  jsonTf(buf, sizeof(buf), 7, s);
  TEST_ASSERT_EQUAL_STRING(
      "{\"t\":\"tf\",\"seq\":7,\"tank_ms\":1234,\"bus_us\":0,\"yaw\":90.50,\"yaw_rate\":-12.5,\"pitch\":-1.25,\"roll\":3.00,"
      "\"dist_cm\":42,\"pan\":-15.5,\"tilt\":20.0,\"spd_cmd\":[40,-40],\"cam_moving\":true}",
      buf);
  s.fast.dist_mm = 65535;  // clear
  jsonTf(buf, sizeof(buf), 8, s);
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"dist_cm\":null"));
  TEST_ASSERT_NULL(strstr(buf, "dist_fault"));  // clear is not a fault
  s.fast.dist_mm = 65534;  // sensor fault: the page must not show "CLEAR" (review I5)
  jsonTf(buf, sizeof(buf), 9, s);
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"dist_cm\":null,\"dist_fault\":true"));
}

void test_ts_flags_owner_and_battery() {
  TankSnapshot s;
  s.slow_valid = true;
  s.slow.batt_mv = 7620;
  s.slow.flags2 = (1u << static_cast<unsigned>(proto::SlowFlagBit::kBattLow)) |
                  (1u << static_cast<unsigned>(proto::SlowFlagBit::kBrakeOff));
  s.slow.env_speed_cap = 100;
  s.fast_valid = true;
  s.fast.flags = 1u << static_cast<unsigned>(proto::FastFlagBit::kBlocked);
  jsonTs(buf, sizeof(buf), s, OwnerView{"human", "phone-1"}, false);
  TEST_ASSERT_EQUAL_STRING(
      "{\"t\":\"ts\",\"batt_v\":7.62,\"owner\":\"human\",\"owner_client\":\"phone-1\","
      "\"flags\":[\"blocked\",\"batt_low\",\"brake_off\"],"
      "\"envelope\":{\"speed_cap\":100,\"accel_cap\":0,\"lock_brake\":0}}",
      buf);
  jsonTs(buf, sizeof(buf), TankSnapshot{}, kNone, true);
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"batt_v\":null"));
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"flags\":[\"body_offline\"]"));
}

void test_owner_names() {
  TEST_ASSERT_EQUAL_STRING("none", ownerName(proto::Owner::kNone));
  TEST_ASSERT_EQUAL_STRING("human", ownerName(proto::Owner::kNetwork));
  TEST_ASSERT_EQUAL_STRING("ir", ownerName(proto::Owner::kIr));
  TEST_ASSERT_EQUAL_STRING("human", ownerName(proto::Owner::kCalibration));
}

void test_events_in_the_slice() {
  jsonUnoEvent(buf, sizeof(buf), 3, 500, static_cast<uint8_t>(proto::EventKind::kBlocked), 284, 0);
  TEST_ASSERT_EQUAL_STRING(
      "{\"t\":\"ev\",\"seq\":3,\"tank_ms\":500,\"kind\":\"blocked\",\"dist_cm\":28}", buf);
  jsonUnoEvent(buf, sizeof(buf), 4, 600, static_cast<uint8_t>(proto::EventKind::kBattLow), 7150,
               0);
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"kind\":\"batt_low\",\"v\":7.15"));
  jsonUnoEvent(buf, sizeof(buf), 5, 700,
               static_cast<uint8_t>(proto::EventKind::kSafetyOverride), 0, 2);
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"on\":false,\"reason\":\"idle\""));
  TEST_ASSERT_EQUAL(0, jsonUnoEvent(buf, sizeof(buf), 6, 0,
                                    static_cast<uint8_t>(proto::EventKind::kSettingsSaved), 0, 0));
  TEST_ASSERT_EQUAL(0, jsonUnoEvent(buf, sizeof(buf), 6, 0,
                                    static_cast<uint8_t>(proto::EventKind::kControlChanged), 1, 0));
}

// Plan I (spec 01 §6.3, spec 02 §F1): the Uno's stall / encoder fault / heading runaway reach the phone.
void test_encoder_safety_events() {
  jsonUnoEvent(buf, sizeof(buf), 7, 800, static_cast<uint8_t>(proto::EventKind::kStall), 1, 0);
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"ev\",\"seq\":7,\"tank_ms\":800,\"kind\":\"stall\",\"side\":\"right\"}", buf);
  jsonUnoEvent(buf, sizeof(buf), 8, 900, static_cast<uint8_t>(proto::EventKind::kEncoderFault), 0, 0);
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"kind\":\"encoder_fault\",\"side\":\"left\"}"));
  jsonUnoEvent(buf, sizeof(buf), 9, 950, static_cast<uint8_t>(proto::EventKind::kHeadingFault), -34, 0);
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"kind\":\"heading_fault\",\"err_deg\":-34}"));
}

void test_control_changed_and_body() {
  jsonControlChanged(buf, sizeof(buf), 9, 10, OwnerView{"human", "bench"});
  TEST_ASSERT_EQUAL_STRING(
      "{\"t\":\"ev\",\"seq\":9,\"tank_ms\":10,\"kind\":\"control_changed\",\"owner\":\"human\","
      "\"client\":\"bench\"}",
      buf);
  jsonBody(buf, sizeof(buf), 1, 0, false, 1);
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"reason\":\"BODY_INCOMPATIBLE\",\"uno_proto\":1"));
  jsonBody(buf, sizeof(buf), 2, 0, true, -1);
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"kind\":\"body_online\""));
}

void test_ack_and_nacks() {
  jsonAck(buf, sizeof(buf), 7);
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"ack\",\"id\":7}", buf);
  jsonNack(buf, sizeof(buf), 7, BridgeReason::kNotOwner);
  TEST_ASSERT_EQUAL_STRING(
      "{\"t\":\"nack\",\"id\":7,\"code\":\"COMMAND_3001\",\"reason\":\"NOT_OWNER\","
      "\"message\":\"Another source has control\"}",
      buf);
  jsonNack(buf, sizeof(buf), -1, BridgeReason::kBusy);  // streaming: no id
  TEST_ASSERT_EQUAL_STRING(
      "{\"t\":\"nack\",\"code\":\"COMMAND_3005\",\"reason\":\"BUSY\",\"message\":\"Busy, try "
      "again\"}",
      buf);
  jsonNackStatus(buf, sizeof(buf), 4, static_cast<uint8_t>(proto::AckStatus::kBlocked));
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"code\":\"COMMAND_3002\",\"reason\":\"BLOCKED\""));
  jsonNackStatus(buf, sizeof(buf), 5, kStatusTimeout);
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"reason\":\"COMMAND_TIMEOUT\""));
  jsonNack(buf, sizeof(buf), 6, BridgeReason::kBodyOffline);
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"code\":\"COMMAND_3007\""));
}

void test_welcome_and_pong() {
  HelloInfo h;
  h.seen = true;
  h.fw = 0x0100;
  h.caps = 0;
  jsonWelcome(buf, sizeof(buf), WelcomeInfo{"bridge-v0.2.0", &h, "OV3660", kNone, "phone-1"});
  TEST_ASSERT_EQUAL_STRING(
      "{\"t\":\"welcome\",\"role\":\"human\",\"you\":\"phone-1\",\"tank\":{\"name\":"
      "\"conqueror-bridge\",\"fw\":{\"esp32\":\"bridge-v0.2.0\",\"uno\":\"1.0\"},\"proto\":3,"
      "\"caps\":{\"encoders\":false,\"turn\":true,\"move\":false,\"drive_rate\":true,\"calibrate\":false,"
      "\"audio_led\":false,\"sensor\":\"OV3660\"}},\"owner\":\"none\",\"owner_client\":"
      "\"\"}",
      buf);
  HelloInfo none;
  jsonWelcome(buf, sizeof(buf), WelcomeInfo{"x", &none, "none", kNone, "phone-2"});
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"uno\":null"));
  jsonPong(buf, sizeof(buf), "1728734400123.5", 99, 5000000000ULL);
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"pong\",\"t0\":1728734400123.5,\"tank_ms\":99,\"bridge_us\":5000000000}", buf);
}

void test_too_small_buffer_returns_zero() {
  char small[16];
  TEST_ASSERT_EQUAL(0, jsonNack(small, sizeof(small), 1, BridgeReason::kBusy));
}

// Review M10: strings from outside (SSID) are escaped, so /info stays valid JSON.
void test_json_escape() {
  char out[32];
  TEST_ASSERT_EQUAL(11, cq::core::jsonEscape(out, sizeof(out), "my \"wifi\\"));
  TEST_ASSERT_EQUAL_STRING("my \\\"wifi\\\\", out);
  cq::core::jsonEscape(out, sizeof(out), "a\x01" "b");
  TEST_ASSERT_EQUAL_STRING("a\\u0001b", out);
  cq::core::jsonEscape(out, 5, "abc\"def");  // never splits an escape at the end
  TEST_ASSERT_EQUAL_STRING("abc", out);
}

// Plan F: the page hides features from the tank's HELLO CapBits (Uno Lite = AUDIO_LED only).
// R3.1: the tank's audio state reaches the page (speaker chip).
void test_ts_muted_quiet_flags() {
  TankSnapshot s;
  s.slow_valid = true;
  s.slow.flags2 = 1u << static_cast<unsigned>(proto::SlowFlagBit::kMuted);
  jsonTs(buf, sizeof(buf), s, kNone, false);
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"flags\":[\"muted\"]"));
  s.slow.flags2 = 1u << static_cast<unsigned>(proto::SlowFlagBit::kQuiet);
  jsonTs(buf, sizeof(buf), s, kNone, false);
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"flags\":[\"quiet\"]"));
}

// Bridge LLD R6.5: an encoder the Uno switched off (sticky until restart) reaches the page.
void test_ts_encoder_fault_flag() {
  TankSnapshot s;
  s.fast_valid = true;
  s.fast.flags = 1u << static_cast<unsigned>(proto::FastFlagBit::kEncoderFault);
  jsonTs(buf, sizeof(buf), s, kNone, false);
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"flags\":[\"encoder_fault\"]"));
}

// Plan K: caps.move is true when the bridge runs MOVE (Uno with encoders, no MOVE of its own).
void test_welcome_caps_move_with_encoders() {
  HelloInfo h;
  h.seen = true;
  h.fw = 0x0100;
  h.caps = (1u << static_cast<uint8_t>(proto::CapBit::kAudioLed)) | (1u << static_cast<uint8_t>(proto::CapBit::kEncoders));
  jsonWelcome(buf, sizeof(buf), WelcomeInfo{"x", &h, "OV3660", kNone, "phone-1"});
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"move\":true"));
  h.caps = 1u << static_cast<uint8_t>(proto::CapBit::kAudioLed);
  jsonWelcome(buf, sizeof(buf), WelcomeInfo{"x", &h, "OV3660", kNone, "phone-1"});
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"move\":false"));
}

void test_welcome_caps_bits() {
  HelloInfo h;
  h.seen = true;
  h.fw = 0x0100;
  h.caps = 1u << static_cast<uint8_t>(proto::CapBit::kAudioLed);
  jsonWelcome(buf, sizeof(buf), WelcomeInfo{"x", &h, "OV3660", kNone, "phone-1"});
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"audio_led\":true"));
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"turn\":true"));        // Plan H: the bridge's motion service runs it
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"drive_rate\":true"));
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"move\":false"));       // needs encoders
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"encoders\":false"));
  h.seen = false;  // no body yet: nothing to turn
  jsonWelcome(buf, sizeof(buf), WelcomeInfo{"x", &h, "OV3660", kNone, "phone-1"});
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"turn\":false"));
  h.seen = true;
  h.caps = 0xFF;  // full firmware with encoders: its TURN / DRIVE_RATE are not forwarded yet (Plan H review M7)
  jsonWelcome(buf, sizeof(buf), WelcomeInfo{"x", &h, "OV3660", kNone, "phone-1"});
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"turn\":false"));
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"drive_rate\":false"));
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"move\":true"));
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"encoders\":true"));
  jsonNack(buf, sizeof(buf), 4, BridgeReason::kUnavailable);
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"code\":\"COMMAND_3003\",\"reason\":\"UNAVAILABLE\""));
}

// Plan H (bridge LLD R4.5 / R4.6): primitive_done from the bridge's motion service, tf.primitive progress.
void test_primitive_done_and_tf_progress() {
  PrimitiveEnd e;
  e.kind = PrimKind::kTurn;
  e.ok = true;
  e.reason = EndReason::kDone;
  e.id = 5;
  jsonPrimitiveDone(buf, sizeof(buf), 9, 1234, e);
  TEST_ASSERT_EQUAL_STRING(
      "{\"t\":\"ev\",\"seq\":9,\"tank_ms\":1234,\"kind\":\"primitive_done\",\"prim\":\"turn\",\"ok\":true,"
      "\"reason\":\"done\",\"id\":5}",
      buf);
  e.kind = PrimKind::kRate;
  e.ok = false;
  e.reason = EndReason::kNotOwner;
  e.id = -1;
  jsonPrimitiveDone(buf, sizeof(buf), 10, 1300, e);
  TEST_ASSERT_EQUAL_STRING(
      "{\"t\":\"ev\",\"seq\":10,\"tank_ms\":1300,\"kind\":\"primitive_done\",\"prim\":\"rate\",\"ok\":false,"
      "\"reason\":\"not_owner\"}",
      buf);
  TankSnapshot s;
  s.fast_valid = true;
  jsonTf(buf, sizeof(buf), 1, s);
  TEST_ASSERT_NULL(strstr(buf, "primitive"));
  s.fast_bus_us = 7000001ULL;  // Plan Q1
  jsonTf(buf, sizeof(buf), 2, s, PrimitiveView{true, PrimKind::kTurn, 40});
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"bus_us\":7000001,"));
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"cam_moving\":false,\"primitive\":{\"kind\":\"turn\",\"pct\":40}}"));
}

// Bridge LLD R5: debug messages carry the raw TELEM_FAST / TELEM_SLOW values.
void test_td_raw_fast_values() {
  TankSnapshot s;
  TEST_ASSERT_EQUAL(0, jsonTd(buf, sizeof(buf), 1, s));  // nothing before the first TELEM_FAST
  s.fast_valid = true;
  s.fast.uno_ms = 1234;
  s.fast.enc_l = 100;
  s.fast.enc_r = -5;
  s.fast.pwm_l = 130;
  s.fast.pwm_r = -130;
  s.fast.spd_cmd_l = 25;
  s.fast.spd_cmd_r = -25;
  s.fast.spd_act_l = -128;  // unknown
  s.fast.spd_act_r = 12;
  s.fast.yaw = 9050;
  s.fast.yaw_rate = -125;
  s.fast.pitch = -125;
  s.fast.roll = 300;
  s.fast.dist_mm = 424;
  s.fast.closing_cm_s = -7;
  s.fast.pan = -155;
  s.fast.tilt = 200;
  s.fast.flags = 5;
  s.fast.prim = 1;
  s.fast.prim_pct = 40;
  s.fast_bus_us = 4294967296123ULL;  // Plan Q1: the ESP32 time it arrived (over 32 bits on purpose)
  jsonTd(buf, sizeof(buf), 3, s);
  TEST_ASSERT_EQUAL_STRING(
      "{\"t\":\"td\",\"seq\":3,\"uno_ms\":1234,\"bus_us\":4294967296123,\"enc\":[100,-5],\"pwm\":[130,-130],\"cmd\":[25,-25],"
      "\"act\":[null,12],\"yaw\":90.50,\"rate\":-12.5,\"pitch\":-1.25,\"roll\":3.00,\"dist_mm\":424,"
      "\"closing\":-7,\"pan\":-15.5,\"tilt\":20.0,\"flags\":5,\"prim\":1,\"pct\":40}",
      buf);
  s.fast.dist_mm = 65534;  // sensor fault
  jsonTd(buf, sizeof(buf), 4, s);
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"dist_mm\":null,\"dist_fault\":true"));
  s.fast.dist_mm = 65535;  // no echo
  jsonTd(buf, sizeof(buf), 5, s);
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"dist_mm\":null,\"closing"));
}

void test_tds_raw_slow_values() {
  TankSnapshot s;
  TEST_ASSERT_EQUAL(0, jsonTds(buf, sizeof(buf), s));
  s.slow_valid = true;
  s.slow.uptime_s = 77;
  s.slow.reset_reason = 1;
  s.slow.batt_mv = 7860;
  s.slow.driving = 1;
  s.slow.temp = -3;
  s.slow.owner = 2;
  s.slow.flags2 = 512;
  s.slow.accel_var = 9;
  s.slow.loop_load = 41;
  s.slow.loop_max_us = 1800;
  s.slow.free_ram = 259;
  s.slow.err_frames = 2;
  s.slow.err_i2c = 0;
  s.slow.settings_crc = 4660;
  s.slow.env_speed_cap = 60;
  s.slow.env_accel_cap = 50;
  s.slow.env_lock_brake = 1;
  s.slow.profile_idx = 0;
  s.slow.cal_status[0] = 1;
  s.slow.cal_status[1] = 0;
  s.slow.cal_status[2] = 2;
  s.slow.hw = 3;
  jsonTds(buf, sizeof(buf), s);
  TEST_ASSERT_EQUAL_STRING(
      "{\"t\":\"tds\",\"uptime_s\":77,\"reset_reason\":1,\"batt_mv\":7860,\"driving\":1,\"temp\":-3,"
      "\"owner\":2,\"flags2\":512,\"accel_var\":9,\"loop_load\":41,\"loop_max_us\":1800,\"free_ram\":259,"
      "\"err_frames\":2,\"err_i2c\":0,\"settings_crc\":4660,\"env\":[60,50,1],\"profile\":0,\"cal\":[1,0,2],"
      "\"hw\":3}",
      buf);
}

// Worst-case values still fit kWsJsonMax (a truncated message would be dropped: fmt returns 0).
void test_td_tds_fit_worst_case() {
  TankSnapshot s;
  s.fast_valid = true;
  s.slow_valid = true;
  s.fast.uno_ms = 4294967295u;
  s.fast.enc_l = -2147483647 - 1;
  s.fast.enc_r = -2147483647 - 1;
  s.fast.pwm_l = s.fast.pwm_r = -32768;
  s.fast.spd_cmd_l = s.fast.spd_cmd_r = s.fast.spd_act_l = s.fast.spd_act_r = -127;
  s.fast.yaw = 65535;
  s.fast.yaw_rate = s.fast.pitch = s.fast.roll = s.fast.closing_cm_s = s.fast.pan = s.fast.tilt = -32768;
  s.fast.dist_mm = 65534;
  s.fast.flags = 65535;
  s.fast.prim = s.fast.prim_pct = 255;
  TEST_ASSERT_TRUE(jsonTd(buf, sizeof(buf), 4294967295u, s) > 0);
  s.slow.uptime_s = s.slow.flags2 = 4294967295u;
  s.slow.temp = -32768;
  s.slow.batt_mv = s.slow.accel_var = s.slow.loop_max_us = s.slow.free_ram = 65535;
  s.slow.err_frames = s.slow.err_i2c = s.slow.settings_crc = 65535;
  TEST_ASSERT_TRUE(jsonTds(buf, sizeof(buf), s) > 0);
}

// Plan K (bridge LLD R7.1): move ends, progress, calib reply.
void test_primitive_done_move_with_moved_cm() {
  PrimitiveEnd e;
  e.kind = PrimKind::kMove;
  e.ok = true;
  e.reason = EndReason::kDone;
  e.id = 7;
  e.has_moved = true;
  e.moved_mm = 996;
  jsonPrimitiveDone(buf, sizeof(buf), 3, 500, e);
  TEST_ASSERT_EQUAL_STRING(
      "{\"t\":\"ev\",\"seq\":3,\"tank_ms\":500,\"kind\":\"primitive_done\",\"prim\":\"move\",\"ok\":true,"
      "\"reason\":\"done\",\"moved_cm\":99.6,\"id\":7}",
      buf);
  e.ok = false;
  e.id = -1;
  e.moved_mm = -503;
  e.reason = EndReason::kBlocked;
  jsonPrimitiveDone(buf, sizeof(buf), 4, 600, e);
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"reason\":\"blocked\",\"moved_cm\":-50.3}"));
  e.reason = EndReason::kEncoderFault;
  jsonPrimitiveDone(buf, sizeof(buf), 5, 700, e);
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"reason\":\"encoder_fault\""));
}

void test_tf_move_progress_and_calib_reply() {
  TankSnapshot s;
  s.fast_valid = true;
  jsonTf(buf, sizeof(buf), 1, s, PrimitiveView{true, PrimKind::kMove, 42});
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"primitive\":{\"kind\":\"move\",\"pct\":42}"));
  jsonCalib(buf, sizeof(buf), 7480, 25, 10230);
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"calib\",\"counts_per_m\":7480,\"roll_mm\":25,\"gyro_scale\":10230}", buf);
}

void test_tf_primitive_limited() {
  TankSnapshot s;
  s.fast_valid = true;
  jsonTf(buf, sizeof(buf), 1, s, PrimitiveView{true, PrimKind::kRate, 0, true});
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"primitive\":{\"kind\":\"rate\",\"pct\":0,\"limited\":true}"));
  jsonTf(buf, sizeof(buf), 1, s, PrimitiveView{true, PrimKind::kTurn, 42, false});
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"primitive\":{\"kind\":\"turn\",\"pct\":42}"));
}

void test_nack_with_message() {
  jsonNackMessage(buf, sizeof(buf), 3, BridgeReason::kInvalidCommand, "radius 40 cm: use speed 43-64 %, or pivot");
  TEST_ASSERT_EQUAL_STRING(
      "{\"t\":\"nack\",\"id\":3,\"code\":\"COMMAND_3006\",\"reason\":\"INVALID_COMMAND\","
      "\"message\":\"radius 40 cm: use speed 43-64 %, or pivot\"}",
      buf);
  jsonNackMessage(buf, sizeof(buf), -1, BridgeReason::kInvalidCommand, "say \"hi\"");
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"message\":\"say \\\"hi\\\"\""));  // escaped
}

// Plan M: replies (no password ever).
void test_wifi_status_and_scan() {
  WifiStatusView v{"home", "MyHome", -54, "192.168.31.167", "conqueror-bridge.local", {"MyHome", "Office", ""}, 2,
                   "conqueror-bridge"};
  jsonWifiStatus(buf, sizeof(buf), v);
  TEST_ASSERT_EQUAL_STRING(
      "{\"t\":\"wifi_status\",\"mode\":\"home\",\"ssid\":\"MyHome\",\"rssi\":-54,\"ip\":\"192.168.31.167\","
      "\"host\":\"conqueror-bridge.local\",\"saved\":[\"MyHome\",\"Office\"],\"ap_ssid\":\"conqueror-bridge\"}",
      buf);
  ScanEntry nets[2] = {};
  strcpy(nets[0].ssid, "Office-5G");
  nets[0].rssi = -58;
  nets[0].secure = true;
  strcpy(nets[1].ssid, "Cafe");
  nets[1].rssi = -80;
  nets[1].secure = false;
  jsonWifiScan(buf, sizeof(buf), nets, 2);
  TEST_ASSERT_EQUAL_STRING(
      "{\"t\":\"wifi_scan\",\"nets\":[{\"ssid\":\"Office-5G\",\"rssi\":-58,\"secure\":true},"
      "{\"ssid\":\"Cafe\",\"rssi\":-80,\"secure\":false}]}",
      buf);
}

void test_wifi_status_escapes_ssid() {  // Review Focus 5
  WifiStatusView v{"home", "Bob's \"Net\"\\", -60, "1.2.3.4", "h", {"Bob's \"Net\"\\", "", ""}, 1, "ap"};
  jsonWifiStatus(buf, sizeof(buf), v);
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"ssid\":\"Bob's \\\"Net\\\"\\\\\""));
}

void test_confirm_replies_and_setting() {
  jsonConfirm(buf, sizeof(buf), "wifi_save", 30);
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"confirm\",\"what\":\"wifi_save\",\"secs\":30}", buf);
  jsonConfirmed(buf, sizeof(buf), "wifi_mode");
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"confirmed\",\"what\":\"wifi_mode\"}", buf);
  jsonConfirmExpired(buf, sizeof(buf), "ap_password");
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"confirm_expired\",\"what\":\"ap_password\"}", buf);
  jsonSetting(buf, sizeof(buf), 66, -12);
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"setting\",\"id\":66,\"value\":-12}", buf);
}


// Plan M review I4: a neighbour's SSID in Latin-1 / GBK must not make the WebSocket text frame invalid UTF-8.
void test_json_escape_replaces_invalid_utf8() {
  char out[32];
  jsonEscape(out, sizeof(out), "Caf\xE9");          // Latin-1 e-acute: invalid UTF-8
  TEST_ASSERT_EQUAL_STRING("Caf\xEF\xBF\xBD", out);  // U+FFFD
  jsonEscape(out, sizeof(out), "Caf\xC3\xA9");      // valid UTF-8 e-acute stays
  TEST_ASSERT_EQUAL_STRING("Caf\xC3\xA9", out);
  jsonEscape(out, sizeof(out), "\xFF\xC3");         // garbage + a truncated sequence
  TEST_ASSERT_EQUAL_STRING("\xEF\xBF\xBD\xEF\xBF\xBD", out);
}


// Plan O (bridge LLD R13): log entries, tank info.
void test_json_log_entries_and_gap() {
  LogEntry e[2];
  e[0].seq = 51; e[0].t_ms = 1000; e[0].kind = LogKind::kUno; e[0].a = 6; e[0].b = 1;
  e[1].seq = 52; e[1].t_ms = 5000; e[1].kind = LogKind::kStopHold; strcpy(e[1].client, "phone-3");
  char out[512];
  jsonLog(out, sizeof out, e, 2, 52, true, 9000);
  TEST_ASSERT_NOT_NULL(strstr(out, "\"kind\":\"uno\",\"ev\":\"stall\""));
  TEST_ASSERT_NOT_NULL(strstr(out, "\"age_s\":8"));
  TEST_ASSERT_NOT_NULL(strstr(out, "\"kind\":\"stop_hold\""));
  TEST_ASSERT_NOT_NULL(strstr(out, "\"client\":\"phone-3\""));
  TEST_ASSERT_NOT_NULL(strstr(out, "\"last\":52"));
  TEST_ASSERT_NOT_NULL(strstr(out, "\"gap\":true"));
}

void test_json_log_that_does_not_fit_stays_valid() {  // design-notes §97 fix 2: fewer entries, never a broken reply
  LogEntry e[25];
  for (uint8_t i = 0; i < 25; ++i) {  // mixed sizes: a skipped big entry must not let a later small one in
    e[i].seq = 100 + i; e[i].t_ms = 0; e[i].kind = i % 2 ? LogKind::kOta : LogKind::kStopHold;
    strcpy(e[i].client, i % 2 ? "" : "phone-12345");
  }
  for (size_t cap = 100; cap <= 900; ++cap) {
    char out[900];
    const size_t n = jsonLog(out, cap, e, 25, 124, false, 1000);
    TEST_ASSERT_TRUE_MESSAGE(n > 0 && n < cap, "the reply always fits");
    TEST_ASSERT_EQUAL_size_t(strlen(out), n);
    TEST_ASSERT_EQUAL_CHAR('}', out[n - 1]);
    TEST_ASSERT_NOT_NULL(strstr(out, "],\"last\":124}"));
    bool gap = false;  // the entries are a whole prefix: once one is missing, no later one appears
    for (uint8_t i = 0; i < 25; ++i) {
      char key[16];
      snprintf(key, sizeof key, "\"seq\":%u,", 100u + i);
      const bool in = strstr(out, key) != nullptr;
      TEST_ASSERT_FALSE_MESSAGE(gap && in, "no hole in the middle");
      gap = gap || !in;
    }
  }
}

void test_json_tank_info() {
  TankView v{};
  v.st.seen = true; v.st.mask = 2; v.st.locked = false; v.hw = 0x03;
  v.cam_size = 1; v.cam_quality = 12; v.cam_vflip = true; v.viewers = 1; v.fps_x10 = 125; v.kbps = 840;
  char out[512];
  jsonTank(out, sizeof out, v);
  TEST_ASSERT_NOT_NULL(strstr(out, "\"t\":\"tank\""));
  TEST_ASSERT_NOT_NULL(strstr(out, "\"mask\":2"));
  TEST_ASSERT_NOT_NULL(strstr(out, "\"size\":\"VGA\""));
  TEST_ASSERT_NOT_NULL(strstr(out, "\"fps\":12.5"));
  TEST_ASSERT_NOT_NULL(strstr(out, "\"kbps\":840"));
  TEST_ASSERT_NULL(strstr(out, "ai_url"));  // design-notes §200: the AI address is retired
}

void test_uno_event_names_cover_lite_events() {
  TEST_ASSERT_EQUAL_STRING("selftest", unoEventName(17));
  TEST_ASSERT_EQUAL_STRING("imu_fault", unoEventName(20));
  TEST_ASSERT_EQUAL_STRING("stall", unoEventName(6));
  TEST_ASSERT_EQUAL_STRING("unknown", unoEventName(250));
}

// Plan N3: the logo_* events and the two new refusals (Tank Logo LLD §20.4).
void test_logo_events() {
  jsonLogoStarted(buf, sizeof buf, 1, 2, "square", "phone-1");
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"ev\",\"seq\":1,\"tank_ms\":2,\"kind\":\"logo_started\",\"name\":\"square\",\"by\":\"phone-1\"}", buf);
  jsonLogoLine(buf, sizeof buf, 3, 4, 7, 2, 0);
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"kind\":\"logo_line\",\"line\":7,\"round\":2,\"part\":0}"));
  jsonLogoLine(buf, sizeof buf, 3, 4, 9, 0, 1);  // LAUNCH's part (Tank Logo LLD §26.4)
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"line\":9,\"round\":0,\"part\":1}"));
  jsonLogoPose(buf, sizeof buf, 5, 6, 1234, -56, -90);
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"kind\":\"logo_pose\",\"x_cm\":123.4,\"y_cm\":-5.6,\"heading\":-90}"));
  jsonLogoSay(buf, sizeof buf, 7, 8, "say \"hi\"");
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"text\":\"say \\\"hi\\\"\"}"));
  jsonLogoNote(buf, sizeof buf, 9, 10, 3, "ARC RIGHT 90 40: speed set to 43 %");
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"kind\":\"logo_note\",\"line\":3,\"msg\":\"ARC RIGHT 90 40: speed set to 43 %\"}"));
  jsonLogoEnded(buf, sizeof buf, 11, 12, 0, 4, "");
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"kind\":\"logo_ended\",\"reason\":\"finished\",\"line\":4,\"msg\":\"\"}"));
  jsonLogoEnded(buf, sizeof buf, 13, 14, 7024, 2, "Something is in the way on line 2.");
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"reason\":7024,\"line\":2,\"msg\":\"Something is in the way on line 2.\"}"));
}

void test_logo_refusals() {
  jsonNack(buf, sizeof buf, 5, BridgeReason::kCheckAgain);
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"code\":\"COMMAND_3016\",\"reason\":\"CHECK_AGAIN\""));
  jsonNack(buf, sizeof buf, 6, BridgeReason::kNotRunning);
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"code\":\"COMMAND_3017\",\"reason\":\"NOT_RUNNING\""));
}

// Bridge LLD R22: the out-of-range refusal says the limits.
void test_out_of_range_nack_says_the_limits() {
  jsonNack(buf, sizeof(buf), 7, BridgeReason::kOutOfRange);
  TEST_ASSERT_EQUAL_STRING(
      "{\"t\":\"nack\",\"id\":7,\"code\":\"COMMAND_3018\",\"reason\":\"OUT_OF_RANGE\","
      "\"message\":\"Out of range - pan -90..90, tilt -20..60 degrees\"}",
      buf);
}

// Plan Z2a (bridge LLD R26.2): the skill server's messages.
void test_skill_nacks() {
  jsonNack(buf, sizeof(buf), 3, BridgeReason::kBadField);
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"code\":\"COMMAND_3019\",\"reason\":\"BAD_FIELD\""));
  jsonNack(buf, sizeof(buf), -1, BridgeReason::kTooBig);
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"code\":\"COMMAND_3020\",\"reason\":\"TOO_BIG\""));
}

void test_skill_ask_and_end() {
  TEST_ASSERT_GREATER_THAN(0, jsonSkillAsk(buf, sizeof(buf), 5, cq::logo::AskQ::kSee, "toy"));
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"skill_ask\",\"id\":5,\"q\":\"see?\",\"thing\":\"toy\"}", buf);
  jsonSkillAsk(buf, sizeof(buf), 6, cq::logo::AskQ::kHowfar, "red \"ball\"");
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"skill_ask\",\"id\":6,\"q\":\"howfar\",\"thing\":\"red \\\"ball\\\"\"}", buf);
  const char* const why[] = {"stop", "deadman", "page", "owner", "ended"};
  for (int i = 0; i < 5; ++i) {
    jsonSkillEnd(buf, sizeof(buf), 7, static_cast<LeaseEnd>(i));
    char want[64];
    snprintf(want, sizeof want, "{\"t\":\"skill_end\",\"id\":7,\"why\":\"%s\"}", why[i]);
    TEST_ASSERT_EQUAL_STRING(want, buf);
  }
}

// Plan G3 (bridge LLD R34.3, AI engine LLD §28.9): the game words, and a person question in a game.
void test_skill_start_the_game_words() {
  cq::logo::Action a;
  a.kind = cq::logo::ActKind::kSkill;
  snprintf(a.thing, sizeof a.thing, "baby");
  a.skill = cq::logo::SkillKind::kFace;
  jsonSkillStart(buf, sizeof(buf), 12, a, FwdLeft(), FwdLeft());
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"skill_start\",\"id\":12,\"skill\":\"face\",\"thing\":\"baby\"}", buf);
  a.skill = cq::logo::SkillKind::kEscape;
  a.cm = 40;
  jsonSkillStart(buf, sizeof(buf), 13, a, FwdLeft(), FwdLeft());
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"skill_start\",\"id\":13,\"skill\":\"escape\",\"thing\":\"baby\",\"cm\":40}", buf);
  a.skill = cq::logo::SkillKind::kFollow;
  a.seconds = 60;
  snprintf(a.thing, sizeof a.thing, "person");
  const size_t n = jsonSkillStart(buf, sizeof(buf), 2147483647, a, FwdLeft(), FwdLeft());
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"skill_start\",\"id\":2147483647,\"skill\":\"follow\",\"thing\":\"person\",\"s\":60}",
                           buf);
  TEST_ASSERT_TRUE(n < 200);  // the WS path's 200-byte messages (R26.2)
}

void test_skill_ask_about_the_person_in_a_game() {
  jsonSkillAsk(buf, sizeof(buf), 5, cq::logo::AskQ::kHowfar, "baby", true);
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"skill_ask\",\"id\":5,\"q\":\"howfar\",\"thing\":\"baby\",\"game\":true}", buf);
  jsonSkillAsk(buf, sizeof(buf), 6, cq::logo::AskQ::kSee, "toy", false);
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"skill_ask\",\"id\":6,\"q\":\"see?\",\"thing\":\"toy\"}", buf);
}

void test_skill_start_each_skill() {
  cq::logo::Action a;
  a.kind = cq::logo::ActKind::kSkill;
  a.skill = cq::logo::SkillKind::kFind;
  snprintf(a.thing, sizeof a.thing, "toy");
  jsonSkillStart(buf, sizeof(buf), 7, a, FwdLeft(), FwdLeft());
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"skill_start\",\"id\":7,\"skill\":\"find\",\"thing\":\"toy\"}", buf);
  a.skill = cq::logo::SkillKind::kWander;
  a.seconds = 30;
  jsonSkillStart(buf, sizeof(buf), 8, a, FwdLeft(), FwdLeft());
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"skill_start\",\"id\":8,\"skill\":\"wander\",\"s\":30}", buf);
  a.skill = cq::logo::SkillKind::kExplore;
  jsonSkillStart(buf, sizeof(buf), 9, a, FwdLeft(), FwdLeft());
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"skill_start\",\"id\":9,\"skill\":\"explore\"}", buf);
  a.skill = cq::logo::SkillKind::kSetxy;
  jsonSkillStart(buf, sizeof(buf), 10, a, FwdLeft{-50, 0}, FwdLeft());
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"skill_start\",\"id\":10,\"skill\":\"setxy\",\"to\":{\"fwd_cm\":-50,\"left_cm\":0}}", buf);
  a.has_area = true;
  a.area_m = 2;
  jsonSkillStart(buf, sizeof(buf), 11, a, FwdLeft{-50, 20}, FwdLeft{-30, 0});
  TEST_ASSERT_EQUAL_STRING(
      "{\"t\":\"skill_start\",\"id\":11,\"skill\":\"setxy\",\"to\":{\"fwd_cm\":-50,\"left_cm\":20},"
      "\"area\":{\"r_m\":2,\"fwd_cm\":-30,\"left_cm\":0}}",
      buf);
  a.skill = cq::logo::SkillKind::kExplore;
  jsonSkillStart(buf, sizeof(buf), 12, a, FwdLeft(), FwdLeft{0, 5});
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"skill_start\",\"id\":12,\"skill\":\"explore\",\"area\":{\"r_m\":2,\"fwd_cm\":0,\"left_cm\":5}}", buf);
}


// ---- Plan N11 (bridge LLD R35.2): the engine words' messages
void test_json_skill_run_look_area() {
  jsonSkillRun(buf, sizeof(buf), 7);
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"skill_run\",\"run\":7}", buf);
  jsonSkillLook(buf, sizeof(buf), 7, "ball");
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"skill_look\",\"run\":7,\"thing\":\"ball\"}", buf);
  jsonSkillLook(buf, sizeof(buf), 7, "");
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"skill_look\",\"run\":7,\"thing\":\"\"}", buf);
  jsonSkillArea(buf, sizeof(buf), 7, 2);
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"skill_area\",\"run\":7,\"r_m\":2}", buf);
  jsonSkillArea(buf, sizeof(buf), 7, 0);
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"skill_area\",\"run\":7,\"r_m\":0}", buf);
}
void test_json_ask_new_questions() {
  cq::logo::Action a;
  a.kind = cq::logo::ActKind::kAsk;
  a.ask_q = cq::logo::AskQ::kMaybes;
  snprintf(a.thing, sizeof a.thing, "ball");
  jsonSkillAsk(buf, sizeof(buf), 4, a, 9);
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"skill_ask\",\"id\":4,\"run\":9,\"q\":\"maybes\",\"thing\":\"ball\"}", buf);
  a.ask_q = cq::logo::AskQ::kFree;
  a.x_cm = -30;
  a.y_cm = 200;
  jsonSkillAsk(buf, sizeof(buf), 5, a, 9);
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"skill_ask\",\"id\":5,\"run\":9,\"q\":\"free?\",\"at\":[-30,200]}", buf);
  a.ask_q = cq::logo::AskQ::kEdges;
  jsonSkillAsk(buf, sizeof(buf), 6, a, 9);
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"skill_ask\",\"id\":6,\"run\":9,\"q\":\"edges\"}", buf);
  a.ask_q = cq::logo::AskQ::kSee;  // the old questions as before: no run
  jsonSkillAsk(buf, sizeof(buf), 7, a, 9);
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"skill_ask\",\"id\":7,\"q\":\"see?\",\"thing\":\"ball\"}", buf);
}
void test_json_start_goto_fields() {
  cq::logo::Action a;
  a.kind = cq::logo::ActKind::kSkill;
  a.skill = cq::logo::SkillKind::kGoto;
  a.x_cm = 120;
  a.y_cm = -40;
  snprintf(a.look_for, sizeof a.look_for, "ball");
  jsonSkillStart(buf, sizeof(buf), 3, a, 9);
  TEST_ASSERT_EQUAL_STRING(
      "{\"t\":\"skill_start\",\"id\":3,\"run\":9,\"skill\":\"goto\",\"to\":[120,-40],\"look_for\":\"ball\"}", buf);
  a.by_place = true;
  snprintf(a.thing, sizeof a.thing, "door");
  a.look_for[0] = '\0';
  jsonSkillStart(buf, sizeof(buf), 4, a, 9);
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"skill_start\",\"id\":4,\"run\":9,\"skill\":\"goto\",\"place\":\"door\"}", buf);
  a.by_place = false;
  a.skill = cq::logo::SkillKind::kGotoNear;
  a.cm = 50;
  jsonSkillStart(buf, sizeof(buf), 5, a, 9);
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"skill_start\",\"id\":5,\"run\":9,\"skill\":\"goto_near\",\"to\":[120,-40],\"cm\":50}", buf);
  a.skill = cq::logo::SkillKind::kGotoFor;
  a.seconds = 10;
  jsonSkillStart(buf, sizeof(buf), 6, a, 9);
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"skill_start\",\"id\":6,\"run\":9,\"skill\":\"goto_for\",\"to\":[120,-40],\"s\":10}", buf);
  a.skill = cq::logo::SkillKind::kSpin;
  a.spin_deg = -90;
  jsonSkillStart(buf, sizeof(buf), 7, a, 9);
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"skill_start\",\"id\":7,\"run\":9,\"skill\":\"spin\",\"deg\":-90}", buf);
  a.skill = cq::logo::SkillKind::kLookStill;
  a.pan_deg = 45;
  a.ms = 1500;
  jsonSkillStart(buf, sizeof(buf), 8, a, 9);
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"skill_start\",\"id\":8,\"run\":9,\"skill\":\"lookstill\",\"pan\":45,\"ms\":1500}", buf);
  a.skill = cq::logo::SkillKind::kApproach;
  snprintf(a.thing, sizeof a.thing, "ball");
  a.cm = 30;
  jsonSkillStart(buf, sizeof(buf), 9, a, 9);
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"skill_start\",\"id\":9,\"run\":9,\"skill\":\"approach\",\"thing\":\"ball\",\"cm\":30}", buf);
  a.skill = cq::logo::SkillKind::kSetxy;
  jsonSkillStart(buf, sizeof(buf), 10, a, 9);
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"skill_start\",\"id\":10,\"run\":9,\"skill\":\"setxy\",\"to\":[120,-40]}", buf);
}
void test_json_start_check_largest_fits_out_max() {
  cq::logo::Action a;
  a.kind = cq::logo::ActKind::kSkill;
  a.skill = cq::logo::SkillKind::kCheck;
  memset(a.thing, 'w', 24);
  a.thing[24] = '\0';
  memset(a.look_for, 'w', 24);
  a.look_for[24] = '\0';
  a.x_cm = -1000;
  a.y_cm = -1000;
  const size_t n = jsonSkillStart(buf, sizeof(buf), 2147483647, a, 65535);
  TEST_ASSERT_TRUE(n > 0);
  TEST_ASSERT_TRUE(n < 384);  // kWsJsonMax: outbound frames
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"skill\":\"check\""));
  TEST_ASSERT_NOT_NULL(strstr(buf, "\"at\":[-1000,-1000]"));
}

int main() {
  UNITY_BEGIN();
  RUN_TEST(test_out_of_range_nack_says_the_limits);
  RUN_TEST(test_skill_nacks);
  RUN_TEST(test_skill_ask_and_end);
  RUN_TEST(test_skill_start_each_skill);
  RUN_TEST(test_skill_start_the_game_words);
  RUN_TEST(test_skill_ask_about_the_person_in_a_game);
  RUN_TEST(test_ack_reason_table_matches_generated_codes);
  RUN_TEST(test_tf_scaling_and_sentinels);
  RUN_TEST(test_ts_flags_owner_and_battery);
  RUN_TEST(test_owner_names);
  RUN_TEST(test_events_in_the_slice);
  RUN_TEST(test_encoder_safety_events);
  RUN_TEST(test_control_changed_and_body);
  RUN_TEST(test_ack_and_nacks);
  RUN_TEST(test_welcome_and_pong);
  RUN_TEST(test_welcome_caps_bits);
  RUN_TEST(test_welcome_caps_move_with_encoders);
  RUN_TEST(test_ts_muted_quiet_flags);
  RUN_TEST(test_td_raw_fast_values);
  RUN_TEST(test_tds_raw_slow_values);
  RUN_TEST(test_td_tds_fit_worst_case);
  RUN_TEST(test_primitive_done_and_tf_progress);
  RUN_TEST(test_too_small_buffer_returns_zero);
  RUN_TEST(test_json_escape);
  RUN_TEST(test_ts_encoder_fault_flag);
  RUN_TEST(test_primitive_done_move_with_moved_cm);
  RUN_TEST(test_tf_move_progress_and_calib_reply);
  RUN_TEST(test_tf_primitive_limited);
  RUN_TEST(test_nack_with_message);
  RUN_TEST(test_wifi_status_and_scan);
  RUN_TEST(test_wifi_status_escapes_ssid);
  RUN_TEST(test_confirm_replies_and_setting);
  RUN_TEST(test_json_escape_replaces_invalid_utf8);
  RUN_TEST(test_json_log_entries_and_gap);
  RUN_TEST(test_json_log_that_does_not_fit_stays_valid);
  RUN_TEST(test_json_tank_info);
  RUN_TEST(test_uno_event_names_cover_lite_events);
  RUN_TEST(test_logo_events);
  RUN_TEST(test_logo_refusals);
    RUN_TEST(test_json_skill_run_look_area);
  RUN_TEST(test_json_ask_new_questions);
  RUN_TEST(test_json_start_goto_fields);
  RUN_TEST(test_json_start_check_largest_fits_out_max);
return UNITY_END();
}
