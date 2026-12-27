#include "app/logo_controller.h"
#include "core/sonar_codes.h"

#include <stdio.h>

#include "cq_protocol.h"

namespace cq {
namespace app {
namespace {

bool flag(uint32_t flags, proto::FastFlagBit b) { return ((flags >> static_cast<unsigned>(b)) & 1u) != 0; }

uint8_t batteryPct(uint16_t mv) {  // 2S pack: 6.6 V = 0 %, 8.4 V = 100 % (words.yaml BATTERY)
  if (mv <= 6600) return 0;
  if (mv >= 8400) return 100;
  return static_cast<uint8_t>((mv - 6600) * 100u / 1800u);
}

}  // namespace

// Why logo_run is refused now (answered), or false: then the program is in m_prog and the drive is ours.
bool LogoController::runRefused(int fd, int32_t id, uint32_t prog, uint32_t now) {
  core::BridgeReason why = core::BridgeReason::kBusy;
  if (m_running || m_h.ota()) {
    m_out.nack(fd, id, why);
    return true;
  }
  const Took t = m_h.take(prog, m_prog, m_name, sizeof m_name);
  if (t != Took::kOk) {
    m_out.nack(fd, id, t == Took::kBusy ? core::BridgeReason::kBusy : core::BridgeReason::kCheckAgain);
    return true;
  }
  const core::Decision d = m_h.claim(fd, now);
  if (d != core::Decision::kSend) {
    m_out.nack(fd, id, reasonOf(d));
    return true;
  }
  return false;
}

void LogoController::onRun(int fd, int32_t id, uint32_t prog, bool step, uint32_t now) {
  if (runRefused(fd, id, prog, now)) return;
  logo::RunConfig cfg;
  cfg.step = step;
  cfg.seed = now | 1u;
  const core::TankSnapshot& s = m_link.snapshot();
  m_odo.start(s.fast.enc_l, s.fast.enc_r, s.fast.yaw, m_h.cpm());  // first: the run's telemetry carries its pose
  if (!m_rc.start(m_prog, cfg, telem(), now)) return m_out.nack(fd, id, core::BridgeReason::kCheckAgain);
  m_running = true;
  m_lease.reset();
  ++m_run;  // the engine's next pose is this run's origin (Tank Logo LLD §29.5) - sent while a server is connected
  if (m_hub != nullptr) toEngine(core::jsonSkillRun(m_out.buf(), m_out.cap(), m_run));
  m_fd = fd;
  m_wait_ack = m_has_pending = false;
  m_hold_until = m_last_pose = now;
  m_tone_n = m_tone_i = 0;
  m_out.ack(fd, id);
  m_out.all(core::jsonLogoStarted(m_out.buf(), m_out.cap(), m_tel.nextEventSeq(), m_tel.tankMs(), m_name,
                                  m_out.clients().name(fd)));
  // R34: the lock, the cap. Review 2026-12-25 F2: fails closed - a game program without the game hooks is refused.
  const uint16_t refused = m_prog.game && !gameWired()       ? kErrNoGame
                           : m_h.game_start != nullptr ? m_h.game_start(m_prog.game, now)
                                                       : 0;
  if (refused != 0) endWith(refused, now);
}

// Caught (bridge LLD R34): a running skill word ends "caught" - the lease, then the runner (G3 final review C1:
// ending the lease alone left the runner waiting for a skill end that its cleared lease id dropped). Not an error.
void LogoController::onCaught(uint32_t now) {
  if (!m_running) return;
  const bool skill = m_lease.live();
  m_lease.end({true, core::LeaseEnd::kCaught, core::EndReason::kDone}, now);
  if (skill && m_running) handle(m_rc.onSkillEnd(logo::SkillEnd::kCaught, now), now);
}

// Kept away (design-notes §240): the keep-out ended a skill's move after a long hold - the word ends normally, as a
// move's would (left alone, the lease ran out: a false 7052).
void LogoController::onKeptAway(uint32_t now) {
  if (!m_running || !m_lease.live()) return;
  m_lease.end({true, core::LeaseEnd::kEnded, core::EndReason::kDone}, now);
  if (m_running) handle(m_rc.onSkillEnd(logo::SkillEnd::kDone, now), now);
}

bool LogoController::gameWired() const {
  return m_h.game_start != nullptr && m_h.game_ready != nullptr && m_h.game_caught != nullptr &&
         m_h.game_end != nullptr && m_h.game_backing != nullptr && m_lease.port().escaping != nullptr &&
         m_h.game_cap != nullptr;
}

void LogoController::endWith(uint16_t code, uint32_t now) {
  if (m_running) handle(m_rc.abort(code), now);
}

void LogoController::onStep(int fd, int32_t id) {
  if (!m_running) return m_out.nack(fd, id, core::BridgeReason::kNotRunning);
  handle(m_rc.onEvent(logo::RunEvent::kStep), 0);
  m_out.ack(fd, id);
}

void LogoController::onStop(int fd, int32_t id, uint32_t now) {  // from any page (LLD §20.4)
  if (!m_running) return m_out.nack(fd, id, core::BridgeReason::kNotRunning);
  m_lease.end({true, core::LeaseEnd::kStop, core::EndReason::kStop}, now);
  handle(m_rc.onEvent(logo::RunEvent::kLogoStop), now);
  m_out.ack(fd, id);
}

void LogoController::tick(uint32_t now) {
  tickHub(now);  // the lease's deadman, a lapsed question, a server gone without a close - also with no program
  if (!m_running) return;
  const core::Decision d = m_h.keep(m_fd, now);  // keeps the drive while it runs (no 5 s handback)
  if (d != core::Decision::kSend) {             // another phone or the IR remote took over, or the body went
    return onMotionEvent(d == core::Decision::kNackBodyOffline ? core::MotionEvent::kBodyOffline
                                                              : core::MotionEvent::kRelease, now);
  }
  pose(now);
  keepGoing(now);
  if (!pendingSent() || m_wait_ack) return;  // the program goes on at the Uno's ACK (§102)
  if (m_tone_i < m_tone_n && static_cast<int32_t>(now - m_tone_next) >= 0) return toneChunk(now);
  if (holding(now)) return;
  handle(m_rc.tick(telem(), now), now);
}

// The program waits: SAY's pause, or (R34) game mode arming - nothing moves before the envelope is on the Uno.
bool LogoController::holding(uint32_t now) const {
  if (static_cast<int32_t>(now - m_hold_until) < 0) return true;
  return m_h.game_ready != nullptr && !m_h.game_ready();
}

// LLD §22: a GO drives on only while the program keeps it alive (the bridge stops it after 300 ms without). In
// step mode a pause on a line holds it - the tank stops - and STEP drives on again (owner 2026-10-22, option a).
void LogoController::keepGoing(uint32_t now) {
  if (!m_rc.going()) {
    m_paused_go = false;
    return;
  }
  if (m_rc.state() == logo::RunState::kPaused) return pauseGo(now);
  if (m_paused_go) {
    m_paused_go = false;
    logo::Action go;
    go.kind = logo::ActKind::kGo;
    go.speed_pct = m_go_speed;
    return motion(go, now);
  }
  if (m_h.keep_go != nullptr) m_h.keep_go(now);
}

void LogoController::pauseGo(uint32_t now) {
  if (m_paused_go) return;
  m_paused_go = true;
  m_hold_end = true;  // HOLD's own end comes back at once: not the program's GO ending
  logo::Action hold;
  hold.kind = logo::ActKind::kHold;
  motion(hold, now);
}

void LogoController::onPrimitiveEnd(const core::PrimitiveEnd& e, uint32_t now) {
  if (e.kind == core::PrimKind::kSkill) return skillPrimitiveEnded(e, now);  // Plan Z2a: not the runner's kind
  if (m_hold_end && e.kind == core::PrimKind::kGo && e.reason == core::EndReason::kDone) {
    m_hold_end = false;  // the step pause's own HOLD
    return;
  }
  if (m_running) handle(m_rc.onPrimitiveEnd(e), now);
}

void LogoController::onUnoAlarm(logo::RunEvent e, uint32_t now) {
  if (m_running) handle(m_rc.onEvent(e), now);
}

void LogoController::onUnoDone(uint8_t status, uint32_t now) {
  if (!m_running || !m_wait_ack) return;
  m_wait_ack = false;
  if (status == UnoChannel::kLogoTimeout || status == UnoChannel::kLogoOffline) {
    return handle(m_rc.onMotionEvent(core::MotionEvent::kBodyOffline), now);  // 7034
  }
  if (status != 0) m_log.add(core::LogKind::kLogo, -1, status, "refused", m_tel.tankMs(), now);  // goes on
}

void LogoController::handle(const logo::RunOut& o, uint32_t now) {
  if (o.line) {
    m_out.all(core::jsonLogoLine(m_out.buf(), m_out.cap(), m_tel.nextEventSeq(), m_tel.tankMs(), o.line_no, o.round,
                                         o.part));
  }
  if (o.act) carry(o.action, now);
  if (o.ended) finish(o, now);
}

// Every ending (LLD §9 / §20.5): stop the tank, give the drive back, tell every page.
void LogoController::finish(const logo::RunOut& o, uint32_t now) {
  if (!m_running) return;
  m_running = false;
  m_lease.end({true, core::LeaseEnd::kEnded, core::EndReason::kCancelled}, now);  // the rest of the ways a lease ends
  m_h.stop_tank(m_h.keep(m_fd, now) == core::Decision::kSend, now);  // never STOP a new driver
  m_h.release(m_fd, now);
  m_out.all(core::jsonLogoEnded(m_out.buf(), m_out.cap(), m_tel.nextEventSeq(), m_tel.tankMs(), o.code, o.end_line,
                                o.msg));
  m_log.add(core::LogKind::kLogo, o.code, o.end_line, m_name, m_tel.tankMs(), now);
  if (m_lists != nullptr && m_lists->collections() > 0) {  // Plan N10: how the list pool did (the tank check)
    m_log.add(core::LogKind::kLists, static_cast<int32_t>(m_lists->longestUs()),
              static_cast<int32_t>(m_lists->collections()), "lists", m_tel.tankMs(), now);
  }
  if (m_h.game_end != nullptr) m_h.game_end(now);
  m_fd = -1;
  m_wait_ack = m_has_pending = false;
  m_tone_n = m_tone_i = 0;
}

// The driven path, every tick (AREA's anchor and SETXY's place read it); logo_pose to the pages at 10 Hz.
void LogoController::pose(uint32_t now) {
  const core::TankSnapshot& s = m_link.snapshot();
  const logo::Pose p = m_odo.update(s.fast.enc_l, s.fast.enc_r, s.fast.yaw, s.fast.spd_cmd_l, s.fast.spd_cmd_r);
  if (now - m_last_pose < kPoseMs) return;
  m_last_pose = now;
  m_out.all(core::jsonLogoPose(m_out.buf(), m_out.cap(), m_tel.nextEventSeq(), m_tel.tankMs(), p.x_mm, p.y_mm,
                               p.heading_deg));
}

logo::RunTelem LogoController::telem() const {
  const core::TankSnapshot& s = m_link.snapshot();
  logo::RunTelem t;
  t.yaw_cdeg = s.fast.yaw;
  t.distance_mm = core::sonarReal(s.fast.dist_mm) ? s.fast.dist_mm : 0;
  t.tilted = flag(s.fast.flags, proto::FastFlagBit::kTilted) || flag(s.fast.flags, proto::FastFlagBit::kLifted);
  t.battery_pct = s.slow_valid ? batteryPct(s.slow.batt_mv) : 100;
  t.pose = m_odo.pose();
  t.caught = m_h.game_caught != nullptr && m_h.game_caught();
  return t;
}

}  // namespace app
}  // namespace cq
