#include "app/command_router.h"

#include <string.h>

namespace cq {
namespace app {

namespace {
using K = core::WsCmdKind;
using C = CommandRouter;
using W = core::WsCommand;

logo::MoveEnd moveEnd(const W& c) {  // Plan N11 (Tank Logo LLD §29.3): a new move's end word, LOOKSTILL / CHECK's value
  logo::MoveEnd m;
  m.ended = c.ended;
  m.has_value = c.has_value && c.value_bool;
  m.value = m.has_value && c.value != 0;
  return m;
}
}  // namespace

// VARIANT POINT (LLD R15.4): one row per command kind.
const CommandRouter::Route CommandRouter::kRoutes[] = {
    {K::kHello, [](C& r, int fd, int32_t, const W& c, uint32_t) { r.onHello(fd, c); }},
    {K::kDrive, [](C& r, int fd, int32_t, const W& c, uint32_t now) { r.m_drive.onDrive(fd, c, now); }},
    {K::kCamJoy, [](C& r, int fd, int32_t, const W& c, uint32_t) { r.m_drive.onCamJoy(fd, c); }},
    {K::kCamHome, [](C& r, int fd, int32_t id, const W& c, uint32_t) { r.m_drive.onUnoRequest(fd, id, c); }},
    {K::kCamSet, [](C& r, int fd, int32_t id, const W& c, uint32_t) { r.m_drive.onCamSet(fd, id, c); }},
    {K::kSound, [](C& r, int fd, int32_t id, const W& c, uint32_t) { r.m_drive.onUnoRequest(fd, id, c); }},
    {K::kAudioMode, [](C& r, int fd, int32_t id, const W& c, uint32_t) { r.m_drive.onUnoRequest(fd, id, c); }},
    {K::kCamLock, [](C& r, int fd, int32_t id, const W& c, uint32_t) { r.m_drive.onUnoRequest(fd, id, c); }},
    {K::kRelease, [](C& r, int fd, int32_t id, const W&, uint32_t now) { r.m_drive.onRelease(fd, id, now); }},
    {K::kDebug, [](C& r, int fd, int32_t id, const W& c, uint32_t) { r.m_drive.onDebug(fd, id, c); }},
    {K::kPing, [](C& r, int fd, int32_t, const W& c, uint32_t now) {
       r.m_out.to(fd, core::jsonPong(r.m_out.buf(), r.m_out.cap(), c.t0, now, r.clockUs()));
     }},
    {K::kTurn, [](C& r, int fd, int32_t id, const W& c, uint32_t now) { r.m_motion.onTurn(fd, id, c, now); }},
    {K::kDriveRate, [](C& r, int fd, int32_t, const W& c, uint32_t now) { r.m_motion.onDriveRate(fd, c, now); }},
    {K::kCancel, [](C& r, int fd, int32_t id, const W&, uint32_t now) { r.m_motion.onCancel(fd, id, now); }},
    {K::kMove, [](C& r, int fd, int32_t id, const W& c, uint32_t now) { r.m_motion.onMove(fd, id, c, now); }},
    {K::kCalib, [](C& r, int fd, int32_t id, const W& c, uint32_t now) { r.onCalib(fd, id, c, now); }},
    {K::kWifiStatus, [](C& r, int fd, int32_t id, const W& c, uint32_t now) { r.m_settings.wifi().onCommand(fd, id, c, now); }},
    {K::kWifiScan, [](C& r, int fd, int32_t id, const W& c, uint32_t now) { r.m_settings.wifi().onCommand(fd, id, c, now); }},
    {K::kWifiSave, [](C& r, int fd, int32_t id, const W& c, uint32_t now) { r.m_settings.wifi().onCommand(fd, id, c, now); }},
    {K::kWifiForget, [](C& r, int fd, int32_t id, const W& c, uint32_t now) { r.m_settings.wifi().onCommand(fd, id, c, now); }},
    {K::kWifiMode, [](C& r, int fd, int32_t id, const W& c, uint32_t now) { r.m_settings.wifi().onCommand(fd, id, c, now); }},
    {K::kApPassword, [](C& r, int fd, int32_t id, const W& c, uint32_t now) { r.m_settings.wifi().onCommand(fd, id, c, now); }},
    {K::kSetting, [](C& r, int fd, int32_t id, const W& c, uint32_t now) { r.m_settings.onCommand(fd, id, c, now); }},
    {K::kRestart, [](C& r, int fd, int32_t id, const W& c, uint32_t now) { r.m_settings.onCommand(fd, id, c, now); }},
    {K::kTank, [](C& r, int fd, int32_t, const W&, uint32_t now) { r.m_tank.onTank(fd, now); }},
    {K::kLog, [](C& r, int fd, int32_t, const W& c, uint32_t now) { r.m_tank.onLog(fd, c.log_since, now); }},
    {K::kCameraSet, [](C& r, int fd, int32_t id, const W& c, uint32_t now) { r.m_tank.onCameraSet(fd, id, c, now); }},
    {K::kSelfTest, [](C& r, int fd, int32_t id, const W&, uint32_t) { r.m_tank.onSelfTest(fd, id); }},
    {K::kLogoRun, [](C& r, int fd, int32_t id, const W& c, uint32_t now) { r.m_logo.onRun(fd, id, c.prog, c.step, now); }},
    {K::kBadField, [](C& r, int fd, int32_t id, const W&, uint32_t) { r.m_out.nack(fd, id, core::BridgeReason::kBadField); }},
    {K::kLogoStep, [](C& r, int fd, int32_t id, const W&, uint32_t) { r.m_logo.onStep(fd, id); }},
    {K::kLogoStop, [](C& r, int fd, int32_t id, const W&, uint32_t now) { r.m_logo.onStop(fd, id, now); }},
    // Plan Z2a (bridge LLD R26.2): the skill server - its protocol is SkillServerController's (review S-B2)
    {K::kSkillThings, [](C& r, int fd, int32_t id, const W& c, uint32_t) { r.m_skill.onThings(fd, id, c, r.m_text, r.m_len); }},
    {K::kSkillAnswer, [](C& r, int fd, int32_t, const W& c, uint32_t now) { r.m_skill.onAnswer(fd, c, r.m_text, r.m_len, now); }},
    {K::kSkillDrive, [](C& r, int fd, int32_t, const W& c, uint32_t now) { r.m_motion.onSkillDrive(fd, c.id, c.v, c.rate_ddps, now); }},
    {K::kSkillDone, [](C& r, int fd, int32_t, const W& c, uint32_t now) { r.m_logo.onSkillEnd(fd, c.id, logo::SkillEnd::kDone, now, moveEnd(c)); }},
    {K::kSkillFailed, [](C& r, int fd, int32_t, const W& c, uint32_t now) { r.m_logo.onSkillEnd(fd, c.id, c.skill_end, now); }},
    {K::kSkillLearning, [](C& r, int fd, int32_t, const W& c, uint32_t) { r.m_skill.onLearning(fd, c.on); }},
    {K::kPerson, [](C& r, int fd, int32_t, const W& c, uint32_t now) { r.m_skill.onPerson(fd, c, now); }},
};

// hello: "ai-skills" registers the one skill server (another fd's gets BUSY, no welcome); everyone gets a welcome;
// an "ai-page" (/ai) and a "logo" (/logo, Plan C1) also get where the engine's AI feed is (Plan Z2b-1, R27.1).
void CommandRouter::onHello(int fd, const core::WsCommand& c) {
  if (!m_skill.onHello(fd, c)) return;
  m_tel.hello(fd, m_fw, m_sensor ? m_sensor() : "none");
  m_skill.onPageHello(fd, c);
}

// calib (R41): the developer switch rides on a calib message (Settings keeps it); a reset first, as before.
void CommandRouter::onCalib(int fd, int32_t id, const core::WsCommand& c, uint32_t now) {
  if (c.calib_reset < 0 && c.has_logo_lib) return m_settings.onLogoLib(fd, id, c.logo_lib);
  m_settings.calibration().onCalib(fd, id, c, now);
}

CommandRouter::Handler CommandRouter::find(core::WsCmdKind kind) {
  for (const Route& route : kRoutes) {
    if (route.kind == kind) return route.run;
  }
  return nullptr;
}

bool CommandRouter::routes(core::WsCmdKind kind) { return find(kind) != nullptr; }

void CommandRouter::onText(int fd, const char* text, size_t len, uint32_t post_seq, uint32_t now) {
  const core::WsCommand c = core::parseWsCommand(text, len);
  const int32_t id = c.has_id ? c.id : -1;
  if (c.kind == core::WsCmdKind::kStop) {
    m_drive.onStop(fd, id, post_seq, now);  // fast path: may overtake its own kWsOpen - never lost
    if (m_game.on_stop != nullptr) m_game.on_stop(now, c.press);  // R34: ends game mode; Held only for a press
    return;
  }
  if (!m_out.clients().contains(fd) || !m_drive.admitted(fd, c.kind, id, post_seq, now)) return;
  const Handler run = find(c.kind);
  if (run == nullptr) {
    m_out.nack(fd, id, core::BridgeReason::kInvalidCommand);
    return;
  }
  m_text = text;
  m_len = len;
  run(*this, fd, id, c, now);
}

}  // namespace app
}  // namespace cq
