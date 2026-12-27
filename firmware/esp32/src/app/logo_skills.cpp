// LogoController: the AI words (Plan Z2a, bridge LLD R26.4, Tank Logo LLD §24.2, §29) - questions and skills through
// the SkillHub, AREA / LOOKFOR to the engine, and every end of the drive lease. Every end of a live lease goes through
// the lease session's end() once (R41): the hub forgets it, skill_end tells the server why (unless it ended the skill itself or is gone),
// the skill's drive stops and the holder loses the camera. Stale answers / ends are the hub's to spot (by id + fd).
#include "app/logo_controller.h"
#include "logo/words.h"

namespace cq {
namespace app {
namespace {

// skill_end's why for an event that ends the program (bridge LLD R26.1).
core::LeaseEnd leaseEndOf(core::MotionEvent e) {
  switch (e) {
    case core::MotionEvent::kStop: case core::MotionEvent::kCancel: return core::LeaseEnd::kStop;
    case core::MotionEvent::kOwnerClosed: return core::LeaseEnd::kPage;
    case core::MotionEvent::kRelease: case core::MotionEvent::kOwnerCommand: return core::LeaseEnd::kOwner;
    default: return core::LeaseEnd::kEnded;
  }
}

// A skill's drive ended on the tank's side (the motion layer): skill_end's why and how the program ends - as a move
// would (kByEndReason's codes), except blocked (BLOCKED? may go on) and the deadman: no skill_drive for 300 ms is the
// helper not answering (7052, Review Focus 3: a WiFi drop is only ever seen by the deadman).
struct SkillDriveEnd {
  core::LeaseEnd why;
  bool by_skill_end;  // true: RunController::onSkillEnd(skill); false: onMotionEvent(event)
  logo::SkillEnd skill;
  core::MotionEvent event;
};
constexpr SkillDriveEnd kBySkillDrive[] = {
    {core::LeaseEnd::kEnded, true, logo::SkillEnd::kDone, core::MotionEvent::kStop},      // kDone (not seen)
    {core::LeaseEnd::kStop, false, logo::SkillEnd::kDone, core::MotionEvent::kCancel},    // kCancelled (waits)
    {core::LeaseEnd::kStop, false, logo::SkillEnd::kDone, core::MotionEvent::kStop},      // kStop (waits)
    {core::LeaseEnd::kOwner, false, logo::SkillEnd::kDone, core::MotionEvent::kRelease},  // kNotOwner 7045
    {core::LeaseEnd::kEnded, false, logo::SkillEnd::kDone, core::MotionEvent::kBodyStall},     // kStalled 7044
    {core::LeaseEnd::kEnded, false, logo::SkillEnd::kDone, core::MotionEvent::kBodyStall},     // kTimeout 7044
    {core::LeaseEnd::kEnded, false, logo::SkillEnd::kDone, core::MotionEvent::kBodyOffline},   // kLink 7034
    {core::LeaseEnd::kDeadman, true, logo::SkillEnd::kStale, core::MotionEvent::kStop},        // kDeadman 7052
    {core::LeaseEnd::kEnded, false, logo::SkillEnd::kDone, core::MotionEvent::kBodyStall},     // kDiverged 7044
    {core::LeaseEnd::kEnded, true, logo::SkillEnd::kBlocked, core::MotionEvent::kStop},        // kBlocked 7024
    {core::LeaseEnd::kEnded, false, logo::SkillEnd::kDone, core::MotionEvent::kBodyEncoderFault},  // 7021
};
static_assert(sizeof kBySkillDrive / sizeof kBySkillDrive[0] == static_cast<size_t>(core::EndReason::kEncoderFault) + 1,
              "one per EndReason");

}  // namespace

void LogoController::carryAi(const logo::Action& a, uint32_t now) {
  if (a.kind == logo::ActKind::kAsk) return ask(a, now);
  if (a.kind == logo::ActKind::kSkill) return startSkill(a, now);
  if (a.kind == logo::ActKind::kArea) return toEngine(core::jsonSkillArea(m_out.buf(), m_out.cap(), m_run, a.area_m));
  if (a.kind == logo::ActKind::kLookFor) {
    return toEngine(core::jsonSkillLook(m_out.buf(), m_out.cap(), m_run, a.look_for));
  }
  speedWhileGoing(a, now);  // SPEED while a GO drives on; WAIT / WAIT UNTIL: nothing to do here
}

// The message just built in m_out goes to the skill server, if one is connected (none: the engine starts afresh).
void LogoController::toEngine(size_t len) {
  if (m_hub != nullptr && m_hub->server() >= 0) m_out.to(m_hub->server(), len);
}

// A question goes to the server (none: SEE? / HOWFAR's 300 ms give FALSE / -1; a map question's 1 s ends 7052).
void LogoController::ask(const logo::Action& a, uint32_t now) {
  if (m_hub == nullptr) return;
  const int32_t id = m_hub->ask(a.ask_q, a.thing, now);
  const bool game = m_prog.game && logo::isPersonWord(a.thing);  // the engine answers from PersonWatch (§27)
  if (id >= 0) m_out.to(m_hub->server(), core::jsonSkillAsk(m_out.buf(), m_out.cap(), id, a, m_run, game));
}

// A skill: a GO is held first (startSkill replaces a primitive without its end; HOLD does nothing when no GO drives),
// the drive primitive starts, then the lease goes to the server with skill_start (spots in the run's frame).
void LogoController::startSkill(const logo::Action& a, uint32_t now) {
  if (m_hub == nullptr || m_hub->server() < 0) return handle(m_rc.onSkillEnd(logo::SkillEnd::kStale, now), now);
  logo::Action hold;
  hold.kind = logo::ActKind::kHold;
  core::BridgeReason why = core::BridgeReason::kBodyOffline;
  m_h.start_motion(m_fd, hold, now, why);  // never refused
  if (!m_lease.start({m_fd, &a, m_run}, now, why)) return refused(why, now);
}

void LogoController::onSkillAnswer(int fd, int32_t id, int32_t value, uint32_t now) {
  if (!m_running || m_hub == nullptr || !m_hub->answerFor(fd, id, now)) return;  // late, old, or not the server's
  m_hub->clearAsk();
  handle(m_rc.onAskAnswer(value, now), now);
}

// A list answer (Tank Logo LLD §29.4): the hub checks it is the question out, the runner builds it in the pool.
void LogoController::onSkillList(int fd, int32_t id, const core::WireList& wl, uint32_t now) {
  if (!m_running || m_hub == nullptr || !m_hub->answerFor(fd, id, now)) return;  // late, old, or not the server's
  m_hub->clearAsk();
  handle(m_rc.answerList(wl, now), now);
}

void LogoController::onSkillEnd(int fd, int32_t id, logo::SkillEnd e, uint32_t now, const logo::MoveEnd& m) {
  if (m_running && m_hub != nullptr && id != m_lease.id() && m_hub->answerFor(fd, id, now)) {  // a question's (I2)
    m_hub->clearAsk();
    handle(m_rc.onAskFailed(e, now), now);
    return;
  }
  if (!m_running || m_hub == nullptr || id != m_lease.id() || !m_hub->endFor(fd, id)) return;
  const core::EndReason motion = e == logo::SkillEnd::kDone ? core::EndReason::kDone : core::EndReason::kCancelled;
  m_lease.end({false, core::LeaseEnd::kEnded, motion}, now);
  handle(m_rc.onSkillEnd(e, now, m), now);
}

void LogoController::onClientClose(int fd, uint32_t now) {
  if (m_hub == nullptr || fd < 0 || fd != m_hub->server()) return;
  const int32_t lease = m_hub->onClose(fd);  // also drops its question; its things empty at the next commit
  if (lease < 0 || lease != m_lease.id() || !m_running) return;
  m_lease.end({false, core::LeaseEnd::kEnded, core::EndReason::kCancelled}, now);
  handle(m_rc.onSkillEnd(logo::SkillEnd::kStale, now), now);  // 7052
}

void LogoController::onMotionEvent(core::MotionEvent e, uint32_t now) {
  if (!m_running) return;
  m_lease.end({true, leaseEndOf(e), core::EndReason::kCancelled}, now);  // nothing without a live lease
  handle(m_rc.onMotionEvent(e), now);
}

// A skill's drive primitive ended. Only the live lease's: the lease session's end() cleared its id before it. STOP /
// cancel wait for the MotionEvent behind them (MotionController::end sends it next: page / owner / stop); if none
// came, the server's frames are refused from now on and the hub's deadman ends the lease.
void LogoController::skillPrimitiveEnded(const core::PrimitiveEnd& e, uint32_t now) {
  if (!m_running || !m_lease.live() || e.id != m_lease.id()) return;
  if (e.reason == core::EndReason::kDone || e.reason == core::EndReason::kCancelled ||
      e.reason == core::EndReason::kStop) {
    return;
  }
  const SkillDriveEnd& row = kBySkillDrive[static_cast<uint8_t>(e.reason)];
  m_lease.end({true, row.why, e.reason}, now);
  handle(row.by_skill_end ? m_rc.onSkillEnd(row.skill, now) : m_rc.onMotionEvent(row.event), now);
}

// Each loop: the lease's deadman (7052 with skill_end deadman) and a server reaped without a close (ghost path).
void LogoController::tickHub(uint32_t now) {
  if (m_hub == nullptr) return;
  const int32_t lapsed = m_hub->tick(now);
  if (lapsed >= 0 && lapsed == m_lease.id() && m_running) {
    m_lease.end({true, core::LeaseEnd::kDeadman, core::EndReason::kDeadman}, now);
    handle(m_rc.onSkillEnd(logo::SkillEnd::kStale, now), now);
  }
  const int server = m_hub->server();
  if (server >= 0 && !m_out.clients().contains(server)) onClientClose(server, now);
}

}  // namespace app
}  // namespace cq
