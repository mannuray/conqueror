#include <unity.h>

#include "domain/lite/drive_pipeline_lite.h"

// Review U8: the Lite's drive pipeline (latch -> ramp reset -> degraded cap -> soft stop) on plain values.
using namespace cq;

void setUp() {}
void tearDown() {}

namespace {
struct Rig {
  HeadingHoldLite heading;
  RunawayGuardLite runaway;
  MotionLatchLite latch;
  TrackSyncLite sync;
  RampLite ramp_l;
  RampLite ramp_r;
  SettingsLite settings;
  DriveInLite in{};
  Rig() {
    settings.defaults();  // accel 200 %/s: 20 per mille per tick up, 40 down
    in.x.imu_ok = true;
    in.x.env_speed_cap = 100;
    in.x.dist_mm = 0;  // no valid range: no obstacle slow zone
  }
  DriveOutLite tick() {
    DrivePartsLite p{heading, runaway, latch, sync, ramp_l, ramp_r};
    const DriveOutLite d = driveStepLite(in, settings.values(), p);
    in.x.soft_stop = d.soft_stop;  // as lite/ writes it back
    return d;
  }
  void ticks(int n) {
    for (int i = 0; i < n; ++i) tick();
  }
};
}  // namespace

void test_straight_ramps_up_to_the_command() {
  Rig r;
  r.in.x.v = 80;
  DriveOutLite d = r.tick();
  TEST_ASSERT_EQUAL_INT16(20, d.pm_l);  // 200 %/s → 2 % per 10 ms tick
  TEST_ASSERT_EQUAL_INT16(20, d.pm_r);
  r.ticks(60);
  d = r.tick();
  TEST_ASSERT_EQUAL_INT16(800, d.pm_l);
  TEST_ASSERT_EQUAL_INT16(800, d.pm_r);
  TEST_ASSERT_TRUE(d.pwm_l > 0 && d.pwm_r > 0);
  TEST_ASSERT_FALSE(d.heading_fault);
}

// A trip of the latch cuts both tracks the same tick and the ramps forget their targets.
void test_latched_gives_zero_the_same_tick() {
  Rig r;
  r.in.x.v = 80;
  r.ticks(60);
  r.latch.trip(MotionLatchLite::Reason::kStall, 0);
  const DriveOutLite d = r.tick();
  TEST_ASSERT_EQUAL_INT16(0, d.pm_l);
  TEST_ASSERT_EQUAL_INT16(0, d.pm_r);
  TEST_ASSERT_EQUAL_INT16(0, d.pwm_l);
  TEST_ASSERT_EQUAL_INT16(0, d.pwm_r);
  TEST_ASSERT_FALSE(r.heading.holding());
}

// Floor test 2026-10-17: after the latch is freed the ramps start from standstill - they never ramp DOWN from the
// old target (that re-ran the motors at -249 / 249 for 0.3 s after a heading fault).
void test_after_the_latch_the_ramps_start_from_standstill() {
  Rig r;
  r.in.x.v = 80;
  r.ticks(60);  // 80 % on both tracks
  r.latch.trip(MotionLatchLite::Reason::kStall, 1);
  r.ticks(5);
  r.latch.clear();  // STOP: command 0
  r.in.x.v = 0;
  DriveOutLite d = r.tick();
  TEST_ASSERT_EQUAL_INT16(0, d.pm_l);
  TEST_ASSERT_EQUAL_INT16(0, d.pm_r);
  TEST_ASSERT_EQUAL_INT16(0, d.pwm_l);
  r.in.x.v = 80;  // driving again: from 0, one step at a time
  d = r.tick();
  TEST_ASSERT_EQUAL_INT16(20, d.pm_l);
  TEST_ASSERT_EQUAL_INT16(20, d.pm_r);
}

// Spec 02 §F1.3: the hold running away trips the latch, and that same tick's output is already 0 (the runaway
// check comes before the ramp reset), with the HEADING_FAULT event's error in whole degrees.
void test_heading_runaway_trips_and_cuts_the_same_tick() {
  Rig r;
  r.in.x.v = 80;
  r.in.x.yaw_cdeg = 0;
  r.tick();  // capture 0.00°
  TEST_ASSERT_TRUE(r.heading.holding());
  int32_t yaw = -3100;  // 31° off and growing, correction saturated
  bool tripped = false;
  DriveOutLite d{};
  for (int i = 0; i < 60 && !tripped; ++i) {
    r.in.x.yaw_cdeg = yaw + 36000;
    yaw -= 20;
    d = r.tick();
    if (d.heading_fault) tripped = true;
    else TEST_ASSERT_TRUE(d.pm_l != 0 || d.pm_r != 0);
  }
  TEST_ASSERT_TRUE(tripped);
  TEST_ASSERT_TRUE(r.latch.latched());
  TEST_ASSERT_EQUAL(MotionLatchLite::Reason::kHeading, r.latch.reason());
  TEST_ASSERT_EQUAL_INT16(0, d.pm_l);
  TEST_ASSERT_EQUAL_INT16(0, d.pm_r);
  TEST_ASSERT_TRUE(d.heading_fault_deg >= 31 && d.heading_fault_deg <= 45);
  d = r.tick();  // held off while latched, no second event
  TEST_ASSERT_FALSE(d.heading_fault);
  TEST_ASSERT_EQUAL_INT16(0, d.pm_l);
}

// Degraded speed: 30 % without the gyro, 50 % with a range fault; a tighter envelope cap wins.
void test_degraded_caps() {
  {
    Rig r;
    r.in.x.v = 100;
    r.in.x.imu_ok = false;
    r.ticks(80);
    TEST_ASSERT_EQUAL_INT16(300, r.tick().pm_l);
  }
  {
    Rig r;
    r.in.x.v = 100;
    r.in.x.range_fault = true;
    r.ticks(80);
    const DriveOutLite d = r.tick();
    TEST_ASSERT_EQUAL_INT16(500, d.pm_l);
    TEST_ASSERT_TRUE(d.capped);
  }
  {
    Rig r;
    r.in.x.v = 100;
    r.in.x.imu_ok = false;
    r.in.x.env_speed_cap = 20;
    r.ticks(80);
    TEST_ASSERT_EQUAL_INT16(200, r.tick().pm_l);
  }
}

// The envelope's accel cap may only tighten the global limit (200 %/s by default).
void test_envelope_accel_only_tightens() {
  {
    Rig r;
    r.in.x.v = 80;
    r.in.x.env_accel_cap = 50;  // tighter: 0.5 % per tick
    TEST_ASSERT_EQUAL_INT16(5, r.tick().pm_l);
  }
  {
    Rig r;
    r.in.x.v = 80;
    r.in.x.env_accel_cap = 900;  // looser than the global: the global stays
    TEST_ASSERT_EQUAL_INT16(20, r.tick().pm_l);
  }
  {
    Rig r;
    r.in.x.v = 80;
    r.in.x.env_accel_cap = 0;  // none
    TEST_ASSERT_EQUAL_INT16(20, r.tick().pm_l);
  }
}

// A deadman / link-loss soft stop stays on while the ramps come down and clears at standstill.
void test_soft_stop_clears_only_at_standstill() {
  Rig r;
  r.in.x.v = 50;
  r.ticks(40);  // 500 per mille
  r.in.x.v = 0;
  r.in.x.soft_stop = true;
  DriveOutLite d = r.tick();
  TEST_ASSERT_TRUE(d.soft_stop);
  TEST_ASSERT_EQUAL_INT16(460, d.pm_l);  // decel twice as fast
  int n = 0;
  while (d.soft_stop && n < 50) {
    d = r.tick();
    ++n;
    if (d.soft_stop) TEST_ASSERT_TRUE(d.pm_l != 0 || d.pm_r != 0);
  }
  TEST_ASSERT_FALSE(d.soft_stop);
  TEST_ASSERT_EQUAL_INT16(0, d.pm_l);
  TEST_ASSERT_EQUAL_INT16(0, d.pm_r);
}

// The obstacle brake's slow zone (capLite) is applied inside the pipeline: forward slowed near a wall.
void test_obstacle_slow_zone_applies() {
  Rig r;
  r.in.x.v = 100;
  r.in.x.brake_on = true;
  r.in.x.dist_mm = 300;  // between stop 15 cm and slow 50 cm
  r.ticks(80);
  const DriveOutLite d = r.tick();
  TEST_ASSERT_EQUAL_INT16(420, d.pm_l);  // 100 % × (300 − 150) / (500 − 150) = 42 %
  TEST_ASSERT_EQUAL_INT16(420, d.pm_r);
}

int main(int, char**) {
  UNITY_BEGIN();
  RUN_TEST(test_straight_ramps_up_to_the_command);
  RUN_TEST(test_latched_gives_zero_the_same_tick);
  RUN_TEST(test_after_the_latch_the_ramps_start_from_standstill);
  RUN_TEST(test_heading_runaway_trips_and_cuts_the_same_tick);
  RUN_TEST(test_degraded_caps);
  RUN_TEST(test_envelope_accel_only_tightens);
  RUN_TEST(test_soft_stop_clears_only_at_standstill);
  RUN_TEST(test_obstacle_slow_zone_applies);
  return UNITY_END();
}
