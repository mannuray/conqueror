// The bridge on the laptop (bridge LLD R37.2): net/link_task.cpp's composition, host ports; the wiring is shared
// (app/bridge_wiring, R39.2).
#include "host/host_bridge.h"

#include <chrono>
#include <string>
#include <new>

#include "app/bridge_wiring.h"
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

namespace cq {
namespace host {
namespace {

bool g_step_clock = false;  // --step: pong times from the step clock (R37.6)
uint32_t g_now = 0;         // the time of the last begin / step

uint64_t nowUs() {
  if (g_step_clock) return static_cast<uint64_t>(g_now) * 1000u;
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

const core::LockPort& thingsLock() {  // one thread on the laptop: always free
  static const core::LockPort port{[](void*, uint32_t) { return true; }, [](void*) {}, nullptr};
  return port;
}

app::LogoController::Took take(uint32_t prog, logo::Program& out, char* name, size_t cap) {
  return P->box.take(prog, out, name, cap) == logo::CheckBox::Take::kOk ? app::LogoController::Took::kOk
                                                                       : app::LogoController::Took::kCheckAgain;
}

// FORWARD / RIGHT / ARC / PIVOT / HOME / GO move the body itself, which the sim does not model: the runner ends the
// run "not in the sim" (the bridge would run them over DRIVE_RATE and see a stuck track, final review I3).
bool startMotion(int fd, const logo::Action& a, uint32_t now, core::BridgeReason& why) {
  if (logo::traits(a.kind).sim_body) {
    P->body.markMotionWord();
    why = core::BridgeReason::kBodyOffline;
    return false;
  }
  return P->motion.startLogo(fd, a, now, why);
}

uint32_t nowMs() { return g_now; }
bool libraryOn() { return P->lib_on; }

app::BridgeParts partsOf(Parts& p) {
  app::BridgeParts b;
  b.link = &p.link;
  b.owner = &p.owner;
  b.out = &p.out;
  b.tel = &p.tel;
  b.uno = &p.uno;
  b.motion = &p.motion;
  b.settings = &p.settings;
  b.tank = &p.tank;
  b.drive = &p.drive;
  b.events = &p.events;
  b.skills = &p.skills;
  b.pages = &p.pages;
  b.game = &p.game;
  b.clients = &p.clients;
  b.logo = &p.logo;
  b.router = &p.router;
  return b;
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
  app::PlatformHooks h;
  h.take = take;
  h.start_motion = startMotion;
  h.now_ms = nowMs;
  h.library_on = libraryOn;
  h.library_set = bridgeSetLibrary;
  h.things_lock = thingsLock;
  app::wireAll(partsOf(*P), h);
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
  app::stepAll(now);  // the controllers, in the tank's order (app/bridge_wiring.cpp)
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
void bridgeStepClock(bool on) { g_step_clock = on; }
HostBody& bridgeBody() { return P->body; }
WiringView bridgeWiring() {
  return {&P->game.hooks(),     &P->logo.hooks(),   &P->router.gameHooks(), &P->motion.hooks(),
          &P->settings.hooks(), &P->events.sinks(), P->link.hasDriveGate(), &P->logo.leasePort(),
          &P->logo.gamePort(),  &P->game.runPort(),
          &P->settings.wifi().hooks(), &P->settings.calibration().hooks()};
}

}  // namespace host
}  // namespace cq
