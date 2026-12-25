// The bridge's measured motion: turn (spin / arc / pivot), move by distance, drive_rate, cancel, roll-on learning,
// counts per metre (bridge LLD R4, R7, R8, R15.4). Runs MotionLink and sends its DRIVE / STOP frames.
#pragma once

#include <stdint.h>

#include "app/replies.h"
#include "app/telemetry_publisher.h"
#include "core/body_link.h"
#include "core/deferred_save.h"
#include "core/event_log.h"
#include "core/link_owner.h"
#include "core/motion_link.h"
#include "core/roll_learner.h"
#include "core/ws_codec.h"
#include "logo/effects.h"

namespace cq {
namespace app {

class MotionController {
 public:
  static constexpr int32_t kLogoPrimitive = -2;  // Plan N3: the id of a running Logo program's primitives
  // R39.1 (review P2.4): the learned coast / roll-on are in use at once, and written to flash at most once per this
  // gap each, only while the tank is idle (no primitive, no program, no roll-on watch, the tracks still).
  static constexpr uint32_t kLearnedSaveGapMs = 30000;
  struct Hooks {  // until DriveController owns these (Plan P Task 11)
    // take / keep ownership (applies the owner's actions); moving: a stream frame that moves (drive_rate) - held
    // after another device's STOP like the stick (design-notes §72, §157); false for a deliberate new primitive
    core::Decision (*claim)(int fd, uint32_t now, bool moving);
    bool (*ota)();
    // Plan N3 (Tank Logo LLD §20.5): the running program's fd (-1 none), the end of its primitive, and every event
    // that ends a drive (STOP, release, page closed, OTA, body offline, stall, the owner's own command).
    int (*logo_fd)() = nullptr;
    void (*logo_end)(const core::PrimitiveEnd& e, uint32_t now) = nullptr;
    void (*logo_event)(core::MotionEvent e, uint32_t now) = nullptr;
    // Plan Z2a (bridge LLD R26.1): SkillHub::leaseOk - the skill server holds the live lease with this id (and it
    // refreshes the lease's deadman). Without this hook no skill_drive is accepted.
    bool (*lease_ok)(int fd, int32_t id, uint32_t now) = nullptr;
  };

  MotionController(Replies& out, core::EventLog& log, core::BodyLink& link, core::LinkOwner& owner,
                   TelemetryPublisher& tel)
      : m_out(out), m_log(log), m_link(link), m_tel(tel), m_motion(owner) {}
  void begin();  // counts per metre and roll-on from flash
  void setHooks(const Hooks& h) { m_h = h; }
  const Hooks& hooks() const { return m_h; }  // R39.2: the wiring pin test
  void onTurn(int fd, int32_t id, const core::WsCommand& c, uint32_t now);
  void onDriveRate(int fd, const core::WsCommand& c, uint32_t now);
  void onMove(int fd, int32_t id, const core::WsCommand& c, uint32_t now);
  // R26.1: a skill_drive from the skill server (fd) for lease `id`. Refused (nack NOT_OWNER, once per stream) unless the
  // lease is that server's with that id AND a skill is running: a late frame never starts or revives one.
  void onSkillDrive(int fd, int32_t id, int8_t v, int16_t rate_ddps, uint32_t now);
  void onCancel(int fd, int32_t id, uint32_t now);
  void onTelemetry(uint32_t now);  // a new TELEM_FAST: roll-on observation + the service step (50 Hz)
  void tick(uint32_t now);         // telemetry gap / drive_rate deadman
  void end(core::MotionEvent e, uint32_t now);
  // Plan N3: a Logo program's move / turn / arc / pivot / HOME (ownership is the program's; no reply). False with
  // why (kUnavailable: no encoders or an encoder fault; kBodyOffline; kBusy: OTA) when it cannot start.
  bool startLogo(int fd, const logo::Action& a, uint32_t now, core::BridgeReason& why);
  // R26.1: a running Logo program's skill word starts its drive primitive (fd = the program's phone, id = the lease).
  // False with why as startLogo for a counted motion (needs the encoders). endSkill: the server's skill_done /
  // skill_failed - ends a running skill with a STOP (nothing else is ended).
  bool startSkill(int fd, int32_t id, uint32_t now, core::BridgeReason& why);
  void endSkill(core::EndReason why, uint32_t now);
  void keepAway(uint32_t now) { run(m_motion.keepAway(now), now); }  // R34: the keep-out ends it, done
  bool ownedBy(int fd) const;
  void keepLogoGo(uint32_t now) { m_motion.service().keepGo(now); }  // Tank Logo LLD §22: each tick while going
  bool active() const { return m_motion.service().active(); }
  void cancelRollOn() { m_roll.cancel(); }  // driving again / a new primitive
  uint16_t cpm() const { return m_cpm; }
  uint16_t rollMm() const { return m_roll_mm; }
  uint16_t coastMs() const { return m_coast_ms; }  // R18.2
  // Review S-B3: the calibration is this controller's - each change saved here (false: not saved, nothing changed).
  bool setCpm(uint16_t cpm);
  void resetCpm();   // the default, saved (in use even when the flash write fails - logged)
  void resetRoll();  // the roll-on and the turn coast (R18.2) back to their defaults, saved (logged if not)
  bool setGyroScale(uint16_t scale_e4);  // R19: saved, then the heading correction from the next frame
  void sendCalib(int fd);
  void setLogoLibSource(bool (*on)()) { m_logo_lib = on; }  // R37.1: calib's "logo_lib" (the developer switch)
  core::PrimitiveView view() const;

 private:
  void run(const core::LinkOut& o, uint32_t now);
  bool turnAllowed(int fd, int32_t id, const core::WsCommand& c, uint32_t now);
  bool arcAllowed(int fd, int32_t id, const core::WsCommand& c);
  bool moveAllowed(int fd, int32_t id, uint32_t now);
  bool moveRefused(core::BridgeReason& why) const;
  bool rateRefused(int fd, uint32_t now, bool moving, core::BridgeReason& why);
  bool claimed(int fd, int32_t id, uint32_t now);
  void observeRoll(uint32_t now);
  void learnFrom(const core::PrimitiveEnd& e, uint32_t now);
  bool encoderFault() const;
  bool idle() const;
  void saveLearned(uint32_t now);
  bool logoRefused(const logo::Action& a, core::BridgeReason& why) const;
  bool bodyRefused(bool counted, core::BridgeReason& why) const;

  Replies& m_out;
  core::EventLog& m_log;
  core::BodyLink& m_link;
  TelemetryPublisher& m_tel;
  core::MotionLink m_motion;
  core::RollLearner m_roll;
  Hooks m_h{nullptr, nullptr, nullptr, nullptr, nullptr};
  uint16_t m_cpm = 0;
  uint16_t m_roll_mm = 0;
  uint16_t m_coast_ms = core::motion::kCoastDefaultMs;
  core::DeferredSave m_roll_store{kLearnedSaveGapMs};   // R39.1
  core::DeferredSave m_coast_store{kLearnedSaveGapMs};
  int32_t m_roll_last = -1;  // diagnostics in the calib reply: last reading (mm, -1 none) ...
  uint16_t m_roll_begun = 0;  // ... moves watched
  uint16_t m_roll_read = 0;   // ... readings taken
  bool (*m_logo_lib)() = nullptr;
};

}  // namespace app
}  // namespace cq
