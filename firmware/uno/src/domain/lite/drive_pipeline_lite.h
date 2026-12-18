#pragma once
#include <stdint.h>

#include "domain/lite/drive_mix_lite.h"
#include "domain/lite/heading_hold_lite.h"
#include "domain/lite/motion_latch_lite.h"
#include "domain/lite/runaway_guard_lite.h"
#include "domain/lite/settings_lite.h"
#include "domain/lite/track_sync_lite.h"

namespace cq {

// One control tick's inputs (review U8, Uno Lite LLD §19 / §20) as plain values.
struct DriveValuesLite {
  int8_t v;  // teleop command, ±100
  int8_t w;
  bool auto_src;  // last DRIVE came from the bridge motion service (no car-style flip, plain mix)
  bool imu_ok;  // imuUsable()
  int32_t yaw_cdeg;
  int16_t rate_ddps;
  bool blocked;  // the safety supervisor blocked last tick (freezes the hold's integral)
  bool encoders;  // encoders enabled
  bool enc_fault;  // the stall guard faulted either track
  int32_t count_l;
  int32_t count_r;
  uint16_t cps_l;
  uint16_t cps_r;
  bool moving_l;  // for the deadband: the encoder's moving(), or "recently driven" without encoders
  bool moving_r;
  bool range_fault;
  uint16_t dist_mm;
  uint8_t env_speed_cap;  // %
  uint16_t env_accel_cap;  // %/s, 0 = none
  bool brake_on;
  bool soft_stop;
};

// driveStepLite reads its inputs through an In type with one const accessor per DriveValuesLite field, called at
// the point of use (as the code in lite/ always read them). Host tests pass DriveInLite (plain values); lite/
// passes an In that reads its globals directly - copying them into a struct first cost +350 B flash on the Uno.
struct DriveInLite {
  DriveValuesLite x;
  int8_t v() const { return x.v; }
  int8_t w() const { return x.w; }
  bool auto_src() const { return x.auto_src; }
  bool imu_ok() const { return x.imu_ok; }
  int32_t yaw_cdeg() const { return x.yaw_cdeg; }
  int16_t rate_ddps() const { return x.rate_ddps; }
  bool blocked() const { return x.blocked; }
  bool encoders() const { return x.encoders; }
  bool enc_fault() const { return x.enc_fault; }
  int32_t count_l() const { return x.count_l; }
  int32_t count_r() const { return x.count_r; }
  uint16_t cps_l() const { return x.cps_l; }
  uint16_t cps_r() const { return x.cps_r; }
  bool moving_l() const { return x.moving_l; }
  bool moving_r() const { return x.moving_r; }
  bool range_fault() const { return x.range_fault; }
  uint16_t dist_mm() const { return x.dist_mm; }
  uint8_t env_speed_cap() const { return x.env_speed_cap; }
  uint16_t env_accel_cap() const { return x.env_accel_cap; }
  bool brake_on() const { return x.brake_on; }
  bool soft_stop() const { return x.soft_stop; }
};

// The stateful parts the pipeline steps (owned by lite/'s LiteApp / LiteAppSet).
struct DrivePartsLite {
  HeadingHoldLite& heading;
  RunawayGuardLite& runaway;
  MotionLatchLite& latch;
  TrackSyncLite& sync;
  RampLite& ramp_l;
  RampLite& ramp_r;
};

struct DriveOutLite {
  int16_t pm_l;   // ramped track targets, 0.1 %
  int16_t pm_r;
  int16_t pwm_l;  // after deadband: asked of the safety supervisor
  int16_t pwm_r;
  bool capped;
  bool soft_stop;           // the input's soft_stop, cleared once both ramps are at 0
  bool heading_fault;       // the runaway guard tripped the latch this tick: EVENT HEADING_FAULT
  int16_t heading_fault_deg;  // its a: the held-heading error in whole degrees
};

namespace drive_lite {

// 1. steering and the heading hold; the runaway guard trips the latch (spec 02 §F1.3). The integral freeze reads the
// latch BEFORE the guard can trip it this tick.
template <typename In>
void holdStage(const In& in, const LiteSettings& s, DrivePartsLite& p, int8_t& w_steer, int8_t& w_ctrl,
               DriveOutLite& d) {
  const int8_t steer = steerLite(in.v(), in.w(), s.reverse_steer == 0, in.auto_src());  // car-style
  p.heading.freezeIntegral(in.blocked() || p.latch.latched());  // plan J review M2
  p.heading.teleop(in.v(), steer, in.imu_ok(), in.yaw_cdeg(), in.rate_ddps(), w_steer, w_ctrl);
  if (p.runaway.step(p.heading.holding(), p.heading.errorCdeg(), w_ctrl)) {
    d.heading_fault = true;
    d.heading_fault_deg = static_cast<int16_t>(p.heading.errorCdeg() / 100);
    p.latch.trip(MotionLatchLite::Reason::kHeading, -1);
  }
}

// Track sync only while driving straight on working encoders and not latched (§F1.1).
inline bool straightLite(bool encoders, bool enc_fault, int8_t w_steer, Tracks t, bool latched) {
  const bool same_way = t.l != 0 && t.r != 0 && ((t.l > 0) == (t.r > 0));
  return encoders && !enc_fault && w_steer == 0 && same_way && !latched;
}

// 2. mix → balance → track sync (the latch read AFTER the guard).
template <typename In>
Tracks mixStage(const In& in, const LiteSettings& s, DrivePartsLite& p, int8_t w_steer, int8_t w_ctrl) {
  Tracks t = liteMix(in.v(), w_steer, w_ctrl, in.auto_src(), s.turn_full);  // §F1.4
  if (w_steer == 0 && !in.auto_src()) t = balanceTracks(t, s.track_balance);  // §F5.1 (straight only)
  const bool straight = straightLite(in.encoders(), in.enc_fault(), w_steer, t, p.latch.latched());
  return p.sync.apply(t, straight, in.count_l(), in.count_r(), in.cps_l(), in.cps_r(), s.track_balance);
}

// 3. speed caps: degraded 30 % without the gyro, 50 % with a range fault, the envelope's if tighter; the obstacle
// slow zone.
template <typename In>
Tracks capStage(const In& in, const LiteSettings& s, Tracks t, bool& capped) {
  const uint8_t degraded_pct = !in.imu_ok() ? 30 : (in.range_fault() ? 50 : 100);
  const uint8_t cap_pct = in.env_speed_cap() < degraded_pct ? in.env_speed_cap() : degraded_pct;
  return capLite(t, cap_pct, in.dist_mm(), s.obstacle_stop, s.obstacle_slow, in.brake_on(), capped);
}

// The envelope may only tighten the global acceleration limit.
inline uint16_t accelLite(uint16_t env_accel_cap, uint16_t accel_limit) {
  return (env_accel_cap != 0 && env_accel_cap < accel_limit) ? env_accel_cap : accel_limit;
}

// 4. latch → ramp → soft stop → deadband.
template <typename In>
void outputStage(const In& in, const LiteSettings& s, DrivePartsLite& p, Tracks t, DriveOutLite& d) {
  const uint16_t accel_pct_s = accelLite(in.env_accel_cap(), s.accel_limit);
  if (p.latch.latched()) {  // floor test 2026-10-17: while both tracks are cut the ramps must not keep the old
    p.ramp_l.reset();       // targets - a STOP / release would otherwise ramp DOWN from them and re-run the
    p.ramp_r.reset();       // motors (seen: -249 / 249 for 0.3 s after a heading fault). Start from standstill.
    p.heading.reset();
    t.l = t.r = 0;
  }
  d.pm_l = p.ramp_l.step(t.l, accel_pct_s);
  d.pm_r = p.ramp_r.step(t.r, accel_pct_s);
  d.soft_stop = in.soft_stop() && !(d.pm_l == 0 && d.pm_r == 0);
  const uint8_t il = d.pm_l >= 0 ? 0 : 1, ir = d.pm_r >= 0 ? 2 : 3;
  d.pwm_l = toPwmLite(d.pm_l, in.moving_l(), s.db_start[il], s.db_keep[il]);
  d.pwm_r = toPwmLite(d.pm_r, in.moving_r(), s.db_start[ir], s.db_keep[ir]);
}

}  // namespace drive_lite

// heading hold → mix → balance → track sync → caps → latch → ramp → deadband, in that order (the safety rule):
// the integral freeze reads the latch before the runaway guard can trip it; the straight / sync check and the
// ramp reset read it after, so a trip gives 0 % output in the same tick and the ramps restart from standstill
// (floor test 2026-10-17). Never makes motor output: the result goes to the SafetySupervisor.
template <typename In>
DriveOutLite driveStepLite(const In& in, const LiteSettings& s, DrivePartsLite& p) {
  DriveOutLite d{};
  int8_t w_steer = 0, w_ctrl = 0;
  drive_lite::holdStage(in, s, p, w_steer, w_ctrl, d);
  Tracks t = drive_lite::mixStage(in, s, p, w_steer, w_ctrl);
  t = drive_lite::capStage(in, s, t, d.capped);
  drive_lite::outputStage(in, s, p, t, d);
  return d;
}

}  // namespace cq
