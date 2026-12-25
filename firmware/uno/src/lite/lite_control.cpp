#include "domain/input/ir_controller.h"
#include "domain/lite/drive_mix_lite.h"
#include "domain/lite/drive_pipeline_lite.h"
#include "domain/lite/encoder_lite.h"
#include "domain/ui/catalogues.h"
#include "generated/cq_protocol.h"
#include "lite/lite_app.h"
#include "lite/lite_tasks.h"
#include "ports/clock.h"
#include "ports/motor.h"

namespace cq {
namespace lite {

namespace {
constexpr uint16_t kDeadmanMs = proto::kLinkTimeoutMs;  // meta.yaml link_timeout_ms = setting 15's default
constexpr uint16_t kIrHandbackMs = 3000;  // full default (setting 19)
IrController g_ir;
bool g_ir_driving = false;  // an IR drive key is held (its release frees the stall / runaway latch)

void zeroTeleop() {
  g_lite.teleop_v = 0;
  g_lite.teleop_w = 0;
}

// IR key 9 (as the full input task): battery level as an LED colour for 2 s + 3/2/1 beeps.
void batteryCheck(uint32_t now) {
  Rgb c{40, 40, 40};
  uint8_t count = 0;
  switch (g_lite_set.batt.level()) {
    case BatteryMonitor::Level::kOk: c = Rgb{0, 150, 0}; count = 3; break;
    case BatteryMonitor::Level::kLow: c = Rgb{160, 80, 0}; count = 2; break;
    case BatteryMonitor::Level::kCritical: c = Rgb{255, 0, 0}; count = 1; break;
    case BatteryMonitor::Level::kUsb: break;  // no pack: white, no beeps
  }
  g_lite_set.led.set(LedLayer::kAttention, {proto::LedMode::kSolid, c, 0, 2000}, now);
  Note n[SoundSequencer::kMaxNotes];
  uint8_t k = 0;
  for (uint8_t i = 0; i < count && k + 1 < SoundSequencer::kMaxNotes; ++i) {
    n[k++] = Note{1500, 80};
    n[k++] = Note{0, 120};
  }
  if (k > 0) g_lite.sound.play(n, k, SoundSequencer::kPrioEvent, now);
}

// Sounds and one-shot keys of an IR output (full input_task.cpp; Lite: no Override, parking beeps or TURN 180).
void irExtras(const IrOutput& o, uint32_t now) {
  if (o.cam_home) g_lite_set.cam.home();
  if (o.speed_changed) {
    const Note n{static_cast<uint16_t>(400 + g_ir.speedPct() * 10), 60};
    g_lite.sound.play(&n, 1, SoundSequencer::kPrioEvent, now);
  }
  if (o.toggle_mute) {
    const bool muted = g_lite.sound.mode() == proto::AudioModeValue::kMute;
    g_lite.sound.setMode(muted ? proto::AudioModeValue::kNormal : proto::AudioModeValue::kMute);
    if (muted) playSound(proto::SoundId::kBlip, SoundSequencer::kPrioEvent, now);
    ++g_lite.toggle_seq;  // 3 blinks: green = mute on, red = off
    g_lite.toggle_on = !muted;
  }
  if (o.battery_check) batteryCheck(now);
}

void irInput(uint32_t now) {
  IrOutput o{};
  bool have = false;
  if (g_lite.ir_pending) {
    g_lite.ir_pending = false;
    if (g_ir.onEvent(g_lite.ir_event, o)) {
      if (g_lite.arbitrator.onIrInput(now)) zeroTeleop();  // IR takeover: network command dropped first
      // Owner addition (spec 02 §D4): a click on each new key press, not on NEC repeats while held.
      if (!g_lite.ir_event.repeat) playSound(proto::SoundId::kTick, SoundSequencer::kPrioInfo, now);
      have = true;
    }
  }
  if (!have && g_ir.tick(now, o)) have = true;
  if (!have) return;
  if (o.active) {
    g_lite.teleop_v = o.v;
    g_lite.teleop_w = o.w;
    g_lite.teleop_auto = false;  // IR is a driver's input: car-style steering applies
    g_ir_driving = true;
  } else {
    zeroTeleop();
    if (g_ir_driving) g_lite_set.latch.onDriverRelease();  // drive key let go (spec 02 §F4; not a camera key)
    g_ir_driving = false;
  }
  g_lite_set.cam.jog(o.jog_pan, o.jog_tilt);  // held: applied every 20 ms in cameraTask (60 °/s); release → 0
  if (o.stop) {
    zeroTeleop();
    g_lite_set.latch.clear();  // IR OK = STOP
    g_lite.arbitrator.releaseIr();
  }
  irExtras(o, now);
}
// 1. ownership, deadman and link loss (reused Arbitrator: same rules as the full firmware)
void ownershipStep(uint32_t now) {
  g_lite.arbitrator.setSynced(g_lite_set.link.synced());
  switch (g_lite.arbitrator.tick(now, g_lite_set.link.alive(now), false, Arbitrator::Config{kDeadmanMs, kIrHandbackMs})) {
    case Arbitrator::Action::kDeadmanStop:
      zeroTeleop();
      g_lite.soft_stop = true;
      g_lite.deadman_latched = true;
      g_lite.events.push(proto::EventKind::kDeadmanStop);
      break;
    case Arbitrator::Action::kLinkLostStop:
      zeroTeleop();
      g_lite.soft_stop = true;
      break;
    case Arbitrator::Action::kIrReleased: zeroTeleop(); break;
    case Arbitrator::Action::kNone: break;
  }
  if (g_lite.arbitrator.takeOwnerChanged()) {
    const proto::Owner owner = g_lite.arbitrator.owner();
    g_lite.events.push(proto::EventKind::kControlChanged, static_cast<int16_t>(owner));
    if (owner == proto::Owner::kIr) g_lite.events.push(proto::EventKind::kIrOverride);
    if (owner == proto::Owner::kNone) zeroTeleop();
  }
}

// 2. the drive pipeline (domain/lite/drive_pipeline_lite.h, host-tested): its inputs read from the globals at use
DriveOutLite driveTargets(const LiteSettings& s) {
  struct LiteIn {
    int8_t v() const { return g_lite.teleop_v; }
    int8_t w() const { return g_lite.teleop_w; }
    bool auto_src() const { return g_lite.teleop_auto; }
    bool imu_ok() const { return imuUsable(); }
    int32_t yaw_cdeg() const { return g_lite.yaw.yawCdeg(); }
    int16_t rate_ddps() const { return g_lite.yaw.rateDdps(); }
    bool blocked() const { return g_lite.safety.blocked; }
    bool encoders() const { return g_lite.encoders_enabled; }
    bool enc_fault() const { return g_lite.stall.faulted(0) || g_lite.stall.faulted(1); }
    int32_t count_l() const { return g_lite.enc_l.count(); }
    int32_t count_r() const { return g_lite.enc_r.count(); }
    uint16_t cps_l() const { return g_lite.enc_l.cps(); }
    uint16_t cps_r() const { return g_lite.enc_r.cps(); }
    bool moving_l() const { return g_lite.encoders_enabled ? g_lite.enc_l.moving() : g_lite.moving; }
    bool moving_r() const { return g_lite.encoders_enabled ? g_lite.enc_r.moving() : g_lite.moving; }
    bool range_fault() const { return g_lite_set.range.fault(); }
    uint16_t dist_mm() const { return g_lite_set.range.distMm(); }
    uint8_t env_speed_cap() const { return g_lite_set.envelope.speedCap(); }
    uint16_t env_accel_cap() const { return g_lite_set.envelope.accelCap(); }
    bool brake_on() const { return g_lite_set.envelope.brakeOn(); }
    bool soft_stop() const { return g_lite.soft_stop; }
  } in;
  DrivePartsLite parts{g_lite_set.heading, g_lite.runaway, g_lite_set.latch, g_lite.sync, g_lite.ramp_l, g_lite.ramp_r};
  const DriveOutLite d = driveStepLite(in, s, parts);
  if (d.heading_fault) g_lite.events.push(proto::EventKind::kHeadingFault, d.heading_fault_deg);
  g_lite.soft_stop = d.soft_stop;
  return d;
}

// 3. the safety gate: only the supervisor makes PwmOutput (hard rule)
PwmOutput safetyGate(const LiteSettings& s, const DriveOutLite& d) {
  const uint8_t stall_mask = g_lite_set.latch.stallMask();  // spec 02 §F1 / §F4: both tracks while latched
  const SafetyInputs in{g_lite_set.tilt.lifted(), g_lite_set.tilt.tilted(),
                        g_lite_set.batt.level() == BatteryMonitor::Level::kCritical, g_lite_set.envelope.brakeOn(),
                        g_lite_set.range.distMm(), s.obstacle_stop, stall_mask, g_lite.self_test.locked()};
  const bool was_blocked = g_lite.safety.blocked;
  const PwmOutput out = g_lite.supervisor.apply(d.pwm_l, d.pwm_r, in, g_lite.safety);
  if (g_lite.safety.blocked && !was_blocked) g_lite.events.push(proto::EventKind::kBlocked, static_cast<int16_t>(g_lite_set.range.distMm()));
  if (!g_lite.safety.blocked && was_blocked) g_lite.events.push(proto::EventKind::kUnblocked);
  return out;
}

// 4. state + telemetry
void publish(uint32_t now, const PwmOutput& out, const DriveOutLite& d) {
  if (out.left() != 0 || out.right() != 0) g_lite.motion.mark(now);
  g_lite.moving = g_lite.motion.moving(now);
  setFast(proto::FastFlagBit::kBlocked, g_lite.safety.blocked);
  setFast(proto::FastFlagBit::kHalted, g_lite.safety.halted);
  setFast(proto::FastFlagBit::kCapped, d.capped);
  setFast(proto::FastFlagBit::kSoftStop, g_lite.soft_stop);
  setFast(proto::FastFlagBit::kLocked, g_lite_set.envelope.lockBrake());
  setFast(proto::FastFlagBit::kSynced, g_lite_set.link.synced());
  const bool stalled = g_lite_set.latch.reason() == MotionLatchLite::Reason::kStall;
  setFast(proto::FastFlagBit::kStallL, stalled && g_lite_set.latch.side() == 0);
  setFast(proto::FastFlagBit::kStallR, stalled && g_lite_set.latch.side() == 1);
  setFast(proto::FastFlagBit::kEncoderFault, g_lite.stall.faulted(0) || g_lite.stall.faulted(1));
  proto::TelemFastMsg& f = g_lite.fast;
  f.pwm_l = out.left();
  f.pwm_r = out.right();
  f.spd_cmd_l = static_cast<int8_t>(d.pm_l / 10);
  f.spd_cmd_r = static_cast<int8_t>(d.pm_r / 10);
  f.spd_act_l = speedPctLite(g_lite.enc_l.cps(), out.left(), g_lite.encoders_enabled);
  f.spd_act_r = speedPctLite(g_lite.enc_r.cps(), out.right(), g_lite.encoders_enabled);
  f.pan = g_lite_set.cam.outPan();
  f.tilt = g_lite_set.cam.outTilt();
  f.flags = g_lite.fast_flags;
  g_lite.slow.owner = static_cast<uint8_t>(g_lite.arbitrator.owner());
  g_lite.slow.driving = g_lite.moving ? 1 : 0;
}
}  // namespace

void controlTask() {
  const uint32_t now = port::clock::nowMs();
  const LiteSettings& s = g_lite.settings.values();
  ownershipStep(now);
  irInput(now);
  const DriveOutLite d = driveTargets(s);
  const PwmOutput out = safetyGate(s, d);
  port::motor::apply(out);
  publish(now, out, d);
}

}  // namespace lite
}  // namespace cq
