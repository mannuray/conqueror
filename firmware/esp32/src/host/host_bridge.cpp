// The bridge on the laptop (bridge LLD R37.2): net/link_task.cpp's composition, host ports.
#include "host/host_bridge.h"

#include <chrono>
#include <string>
#include <new>

#include "app/client_lifecycle.h"
#include "app/command_router.h"
#include "app/drive_controller.h"
#include "app/game_controller.h"
#include "app/logo_controller.h"
#include "app/motion_controller.h"
#include "app/replies.h"
#include "app/settings_controller.h"
#include "app/tank_app_controller.h"
#include "app/telemetry_publisher.h"
#include "app/uno_channel.h"
#include "app/uno_event_router.h"
#include "core/ai_pages.h"
#include "core/body_link.h"
#include "core/event_log.h"
#include "core/frame_tx.h"
#include "core/link_owner.h"
#include "core/skill_hub.h"
#include "core/things_store.h"
#include "core/ws_clients.h"
#include "fakes/fake_ports.h"
#include "logo/check_box.h"
#include "logo/check_job.h"
#include "logo/check_json.h"
#include "logo/generated/library.h"
#include "logo/library_image.h"
#include "ports/motion_store.h"

namespace cq {
namespace host {
namespace {

uint64_t nowUs() {
  return static_cast<uint64_t>(
      std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::steady_clock::now().time_since_epoch())
          .count());
}
const char* sensor() { return "sim"; }

// Everything the tank's link task owns, one per bridge (a test makes a fresh one).
struct Parts {
  explicit Parts(uint16_t stop_mm) : body(link, tx, stop_mm) {}
  core::FrameTx tx;
  core::BodyLink link{tx};
  core::LinkOwner owner;
  core::WsClients ws;
  core::EventLog log;
  app::Replies out{ws};
  app::TelemetryPublisher tel{out, link};
  app::UnoChannel uno{link, tx, out};
  app::MotionController motion{out, log, link, owner, tel};
  app::SettingsController settings{out, log, link};
  app::TankAppController tank{out, log, link};
  app::DriveController drive{out, log, owner, uno, motion, settings, tel};
  app::UnoEventRouter events{out, log, tel, link};
  core::SkillHub skills;
  core::AiPages pages;
  app::GameController game;
  app::ClientLifecycle clients;
  // The Logo worker's memory (on the tank in PSRAM): the running program, its Vms, the list pool, one check.
  logo::Program running, checked;
  logo::Vm vm, launched;
  static constexpr uint32_t kCells = 20000;
  logo::Cell cells[kCells];
  logo::ListPool pool{cells, kCells};
  logo::CheckSpace space;
  logo::ThingNames things;
  logo::CheckBox box{checked};
  logo::LibraryImage lib;  // the built-in library (Tank Logo LLD §31.3), built when the switch is first turned on
  bool lib_on = false;     // the developer switch (bridge LLD R37.1)
  app::LogoController logo{out, log, link, tel, running, vm, launched};
  app::CommandRouter router{drive, motion, settings, tank, logo, tel, out};
  HostBody body;
};
Parts* P = nullptr;
uint32_t g_now = 0;

const core::LockPort& thingsLock() {  // one thread on the laptop: always free
  static const core::LockPort port{[](void*, uint32_t) { return true; }, [](void*) {}, nullptr};
  return port;
}

app::LogoController::Took take(uint32_t prog, logo::Program& out, char* name, size_t cap) {
  return P->box.take(prog, out, name, cap) == logo::CheckBox::Take::kOk ? app::LogoController::Took::kOk
                                                                       : app::LogoController::Took::kCheckAgain;
}

void wireViews() {
  P->tel.setViews({[] { return P->drive.ownerView(); }, [] { return P->motion.view(); }, [] { return !P->link.synced(); }});
  app::MotionController::Hooks m;
  m.claim = [](int fd, uint32_t now, bool moving) { return P->drive.claim(fd, now, moving); };
  m.ota = [] { return P->drive.otaActive(); };
  m.logo_fd = [] { return P->logo.fd(); };
  m.logo_end = [](const core::PrimitiveEnd& e, uint32_t now) { P->logo.onPrimitiveEnd(P->game.filterEnd(e), now); };
  m.logo_event = [](core::MotionEvent e, uint32_t now) { P->logo.onMotionEvent(e, now); };
  m.lease_ok = [](int fd, int32_t id, uint32_t now) { return P->skills.leaseOk(fd, id, now); };
  P->motion.setHooks(m);
}

void wireEvents() {
  app::UnoEventRouter::Sinks sinks{};
  sinks.body_online = [](uint32_t now) {
    P->drive.onSynced(true, now);
    P->game.onBodyOnline(now);
  };
  sinks.body_offline = [](uint8_t, int16_t, uint32_t now) {
    P->motion.end(core::MotionEvent::kBodyOffline, now);
    P->drive.onSynced(false, now);
    P->uno.onBodyOffline();
  };
  sinks.uno_owner = [](uint8_t o, uint32_t now) { P->drive.onUnoOwner(o, now); };
  sinks.body_restart = [](uint32_t now) { P->game.onBodyOnline(now); };
  sinks.button_press = [](uint32_t now) { P->settings.onButtonPress(now); };
  sinks.motion_event = [](uint8_t e, uint32_t now) {
    if (e == static_cast<uint8_t>(proto::EventKind::kStall) && P->game.onStall(now)) return;
    P->motion.end(e == static_cast<uint8_t>(proto::EventKind::kStall) ? core::MotionEvent::kBodyStall
                                                                     : core::MotionEvent::kBodyEncoderFault, now);
  };
  sinks.ack_result = [](uint8_t seq, uint8_t status) { P->uno.onAck(seq, status); };
  sinks.stop_result = [](uint8_t status) { P->uno.onStopResult(status); };
  sinks.setting_value = [](uint8_t id, int32_t v) { P->uno.onSettingValue(id, v); };
  sinks.alarm = [](uint8_t e, uint32_t now) {
    P->logo.onUnoAlarm(e == static_cast<uint8_t>(proto::EventKind::kBattCritical) ? logo::RunEvent::kBatteryLow
                                                                                  : logo::RunEvent::kTilt, now);
  };
  P->events.setSinks(sinks);
}

// FORWARD / RIGHT / ARC / PIVOT / HOME / GO move the body itself, which the sim does not model: the runner ends the
// run "not in the sim" (the bridge would run them over DRIVE_RATE and see a stuck track, final review I3).
bool startMotion(int fd, const logo::Action& a, uint32_t now, core::BridgeReason& why) {
  if (logo::waitsForMotion(a.kind) || a.kind == logo::ActKind::kGo) {
    P->body.markMotionWord();
    why = core::BridgeReason::kBodyOffline;
    return false;
  }
  return P->motion.startLogo(fd, a, now, why);
}

// As net/link_task.cpp wireSettingsAndTank (final review I4): a page's calib / setting / selftest reaches real hooks.
bool standingStill() {
  const core::TankSnapshot& s = P->link.snapshot();
  return !P->motion.active() && P->owner.state() != core::LinkState::kWebDriving &&
         !(s.slow_valid && s.slow.driving != 0);
}

bool queueSelfTest(int fd, int32_t id) {
  core::AckedOp op;
  op.kind = core::AckedOp::Kind::kSelfTest;
  op.fd = fd;
  op.id = id;
  return P->uno.request(op);
}

void wireSettingsAndTank() {
  app::SettingsController::Hooks s{};
  s.motion_active = [] { return P->motion.active(); };
  s.ota = [] { return P->drive.otaActive(); };
  s.driver_fd = [] { return P->owner.driverFd(); };
  s.send_calib = [](int fd) { P->motion.sendCalib(fd); };
  s.queue_op = [](const core::AckedOp& op) { return P->uno.request(op); };
  s.free_slots = [] { return P->uno.freeSlots(); };
  s.set_cpm = [](uint16_t v) { return P->motion.setCpm(v); };
  s.reset_cpm = [] { P->motion.resetCpm(); };
  s.reset_roll = [] { P->motion.resetRoll(); };
  s.set_gyro_scale = [](uint16_t v) { return P->motion.setGyroScale(v); };
  s.set_game_cap = [](uint8_t p) { P->game.setCap(p); };
  s.set_logo_lib = [](bool on) { return bridgeSetLibrary(on); };  // R37.1, as the tank's link task
  s.logo_running = [] { return P->logo.running(); };
  P->motion.setLogoLibSource([] { return P->lib_on; });
  P->settings.setHooks(s);
  P->tank.setSelfTestHooks({[] { return !P->link.synced(); }, [] { return !standingStill(); }, queueSelfTest});
}

void wireLogo() {
  app::LogoController::Hooks h;
  h.claim = [](int fd, uint32_t now) { return P->drive.claim(fd, now); };
  h.keep = [](int fd, uint32_t now) { return P->owner.keepDriving(fd, now); };
  h.ota = [] { return P->drive.otaActive(); };
  h.take = take;
  h.start_motion = startMotion;
  h.stop_tank = [](bool owns, uint32_t now) {
    if (P->motion.active()) P->motion.end(core::MotionEvent::kCancel, now);
    if (owns) P->link.sendStop(now);
  };
  h.release = [](int fd, uint32_t now) { P->drive.onRelease(fd, -1, now); };
  h.uno_request = [](const core::AckedOp& op) { return P->uno.request(op); };
  h.cpm = [] { return P->motion.cpm(); };
  h.keep_go = [](uint32_t now) { P->motion.keepLogoGo(now); };
  h.start_skill = [](int fd, int32_t id, uint32_t now, core::BridgeReason& why) {
    if (!P->motion.startSkill(fd, id, now, why)) return false;
    P->owner.setLeaseHolder(P->skills.server());
    return true;
  };
  h.end_skill = [](core::EndReason why, uint32_t now) {
    P->owner.clearLeaseHolder();
    P->motion.endSkill(why, now);
  };
  h.game_start = [](bool game, uint32_t now) { return P->game.onRunStart(game, now); };
  h.game_ready = [] { return P->game.ready(); };
  h.game_caught = [] { return P->game.caught(); };
  h.game_end = [](uint32_t now) { P->game.onRunEnd(now); };
  h.game_backing = [](int16_t cm) { P->game.backing(cm); };
  h.game_escaping = [](bool on) { P->game.escaping(on); };
  h.game_cap = [] { return P->game.gameCap(); };
  P->logo.setHooks(h);
  P->logo.setSkillHub(&P->skills);
  P->uno.setLogoDone([](uint8_t status) { P->logo.onUnoDone(status, g_now); });
}

bool gameEnvelope(uint8_t cap, uint8_t accel, uint8_t lock) {
  core::AckedOp op;
  op.kind = core::AckedOp::Kind::kEnvelope;
  op.a = cap;
  op.r = accel;
  op.g = lock;
  op.fd = core::kGameClient;
  return P->uno.request(op);
}

bool gameSound(uint8_t id) {
  core::AckedOp beep;
  beep.kind = core::AckedOp::Kind::kSound;
  beep.a = id;
  return P->uno.request(beep);
}

void wireGame() {
  app::GameController::Hooks g;
  g.people = [] { return P->skills.people(); };
  g.drive_gated = [] { return P->link.hasDriveGate(); };  // F2: no gate, no game
  g.server = [] { return P->skills.server(); };
  g.new_id = [] { return P->skills.newId(); };
  g.event_seq = [] { return P->tel.nextEventSeq(); };
  g.tank_ms = [] { return P->tel.tankMs(); };
  g.queue_envelope = gameEnvelope;
  g.queue_sound = gameSound;
  g.skill_kept_away = [](uint32_t now) { P->logo.onKeptAway(now); };
  g.skill_caught = [](uint32_t now) { P->logo.onCaught(now); };
  g.motion_keep_away = [](uint32_t now) { P->motion.keepAway(now); };
  g.end_run = [](uint16_t code, uint32_t now) { P->logo.endWith(code, now); };
  g.roll_cm = [] { return static_cast<uint16_t>(P->motion.rollMm() / 10); };
  g.sonar_mm = [] { return P->link.snapshot().fast.dist_mm; };
  P->game.setHooks(g);
  P->game.setOut(&P->out);
  P->game.setCap(ports::loadGameCap());
  P->link.setDriveGate(app::GameController::gateClamp, &P->game);
  P->uno.setGameDone([](uint8_t status, bool on) { P->game.onEnvelopeDone(status, on, g_now); });
  app::CommandRouter::GameHooks r;
  r.on_stop = [](uint32_t now, bool press) { P->game.onStop(now, press); };
  r.on_answer = [](int32_t id, int32_t value, uint32_t now) { P->game.onAnswer(id, value, now); };
  r.on_person = [](const core::PersonEst& e, uint32_t now) { P->game.onPerson(e, now); };
  r.on_page = [](int fd) { P->game.sendState(fd); };
  P->router.setGameHooks(r);
}

void wireClients() {
  P->clients.onClose([](int fd, uint32_t now) {
    if (fd >= 0 && fd == P->skills.server()) P->game.onEngineGone(now);
  });
  P->clients.onClose([](int fd, uint32_t now) { P->logo.onClientClose(fd, now); });
  P->clients.onClose([](int fd, uint32_t now) { P->drive.onClientClose(fd, now); });
  P->clients.onClose([](int fd, uint32_t) { P->pages.onClose(fd); });
}

void telemetry(uint32_t now) {
  const app::TelemetryPublisher::News news = P->tel.poll();
  if (news.fast) {
    P->motion.onTelemetry(now);
    P->tel.afterFast();
  }
  P->motion.tick(now);
  P->tel.tickTs(now);
}

}  // namespace

void bridgeBegin(uint16_t stop_mm, uint32_t now) {
  g_now = now;
  delete P;
  fakes::reset();
  P = new Parts(stop_mm);
  P->motion.begin();
  P->logo.setListPool(&P->pool);
  P->router.setHello("host-runner", sensor);
  P->router.setSkillHub(&P->skills);
  P->router.setAiPages(&P->pages);
  P->router.setClockUs(nowUs);
  wireSettingsAndTank();
  wireLogo();
  wireGame();
  wireViews();
  wireEvents();
  wireClients();
  P->drive.begin(now);
}

void bridgeOpen(int fd, uint32_t now) { P->drive.onClientOpen(fd, now); }
void bridgeClose(int fd, uint32_t now) { P->clients.closed(fd, now); }
void bridgeText(int fd, const std::string& text, uint32_t now) {
  P->router.onText(fd, text.c_str(), text.size(), 0, now);
}

void bridgeStep(uint32_t now) {
  g_now = now;
  P->body.tick(now);  // the Uno: what the bridge sent it last loop, then its telemetry
  P->drive.tick(now);
  P->link.step(now);
  core::LinkEvent ev{};
  while (P->link.popEvent(ev)) P->events.route(ev, now);
  P->game.tick(now);
  telemetry(now);
  P->logo.tick(now);
  P->router.skillServer().tick(thingsLock());
  P->settings.tick(now);
  P->uno.tick(now);
}

uint32_t bridgeCheck(const std::string& src, std::string& why) {
  logo::Caps caps;
  caps.ai = core::copyForCheck(P->skills, P->things, thingsLock());
  if (caps.ai) caps.things = &P->things;
  caps.ai_learning = P->skills.learning();
  caps.library = P->lib_on;
  const bool runnable = logo::checkProgram(src.c_str(), static_cast<uint16_t>(src.size()), caps, P->space, &P->lib);
  if (!runnable) {
    why = P->space.diags.count() > 0 ? std::to_string(P->space.diags.at(0).code) + " " + P->space.diags.at(0).msg
                                     : "not runnable";
    return 0;
  }
  return P->box.put(&P->space.program, "sim");
}

namespace {
bool appendTo(void* ctx, const char* data, size_t len) {
  static_cast<std::string*>(ctx)->append(data, len);
  return true;
}
}  // namespace

std::string bridgeCheckJson(const std::string& src, bool& ok) {
  std::string why;
  const uint32_t prog = bridgeCheck(src, why);
  ok = prog != 0;
  std::string out;
  logo::JsonOut json(appendTo, &out);
  logo::writeCheckReply(P->space, src.c_str(), ok, prog, json);
  json.finish();
  return out;
}

// The developer switch (bridge LLD R37.1): the library's image is built at its first use; a library that does not
// build keeps the switch off. The check box is emptied, as on the tank.
bool bridgeSetLibrary(bool on) {
  if (on && !P->lib.ok && !P->lib.build(logo::gen::kLibrarySource, logo::gen::kLibrarySourceLen, P->space)) return false;
  P->lib_on = on;
  P->box.clear();
  return true;
}

bool bridgeEngineReady() { return P->skills.server() >= 0 && P->skills.things().size() > 0; }
bool bridgeBodyReady() { return P->link.synced() && P->link.snapshot().fast_valid; }
bool bridgeRunning() { return P->logo.running(); }
HostBody& bridgeBody() { return P->body; }

}  // namespace host
}  // namespace cq
