// The bridge's one wiring (bridge LLD R39.2; was net/link_task.cpp and host/host_bridge.cpp, line for line). Captureless
// functions reach the parts through one static copy of BridgeParts (no virtual, standard §1.1).
#include "app/bridge_wiring.h"

#include "ports/motion_store.h"

namespace cq {
namespace app {
namespace {

BridgeParts P;
PlatformHooks H;

void wireViews() {
  P.tel->setViews({[] { return P.drive->ownerView(); }, [] { return P.motion->view(); }, [] { return !P.link->synced(); }});
  MotionController::Hooks m;
  m.claim = [](int fd, uint32_t now, bool moving) { return P.drive->claim(fd, now, moving); };
  m.ota = [] { return P.drive->otaActive(); };
  m.logo_fd = [] { return P.logo->fd(); };  // Plan N3: a running program is its page's primitive
  m.logo_end = [](const core::PrimitiveEnd& e, uint32_t now) { P.logo->onPrimitiveEnd(P.game->filterEnd(e), now); };
  m.logo_event = [](core::MotionEvent e, uint32_t now) { P.logo->onMotionEvent(e, now); };
  m.lease_ok = [](int fd, int32_t id, uint32_t now) { return P.skills->leaseOk(fd, id, now); };  // Plan Z2a
  P.motion->setHooks(m);
}

void wireEvents() {
  UnoEventRouter::Sinks sinks{};
  sinks.body_online = [](uint32_t now) {
    P.drive->onSynced(true, now);
    P.game->onBodyOnline(now);  // R34: a game arms again; no game: the envelope cleared (boot, Uno restart)
  };
  sinks.body_offline = [](uint8_t, int16_t, uint32_t now) {
    P.motion->end(core::MotionEvent::kBodyOffline, now);
    P.drive->onSynced(false, now);
    P.uno->onBodyOffline();  // every waiting request answered (Review Focus 2)
  };
  sinks.uno_owner = [](uint8_t o, uint32_t now) { P.drive->onUnoOwner(o, now); };
  sinks.body_restart = [](uint32_t now) { P.game->onBodyOnline(now); };  // R34 (review C1): its envelope is gone
  sinks.button_press = [](uint32_t now) { P.settings->onButtonPress(now); };
  sinks.motion_event = [](uint8_t e, uint32_t now) {
    const bool stall = e == static_cast<uint8_t>(proto::EventKind::kStall);
    if (stall && P.game->onStall(now)) return;  // R34: caught
    P.motion->end(stall ? core::MotionEvent::kBodyStall : core::MotionEvent::kBodyEncoderFault, now);
  };
  sinks.ack_result = [](uint8_t seq, uint8_t status) { P.uno->onAck(seq, status); };
  sinks.stop_result = [](uint8_t status) { P.uno->onStopResult(status); };
  sinks.setting_value = [](uint8_t id, int32_t v) { P.uno->onSettingValue(id, v); };
  sinks.alarm = [](uint8_t e, uint32_t now) {  // Plan N3: ends a running Tank Logo program
    const bool batt = e == static_cast<uint8_t>(proto::EventKind::kBattCritical);
    P.logo->onUnoAlarm(batt ? logo::RunEvent::kBatteryLow : logo::RunEvent::kTilt, now);
  };
  P.events->setSinks(sinks);
}

bool standingStill() {  // the self-test needs a tank that is not driving
  const core::TankSnapshot& s = P.link->snapshot();
  return !P.motion->active() && P.owner->state() != core::LinkState::kWebDriving && !(s.slow_valid && s.slow.driving != 0);
}

bool queueSelfTest(int fd, int32_t id) {
  core::AckedOp op;
  op.kind = core::AckedOp::Kind::kSelfTest;
  op.fd = fd;
  op.id = id;
  return P.uno->request(op);
}

void wireSettingsAndTank() {
  SettingsController::Hooks s{};
  s.motion_active = [] { return P.motion->active(); };
  s.ota = [] { return P.drive->otaActive(); };
  s.driver_fd = [] { return P.owner->driverFd(); };
  s.send_calib = [](int fd) { P.motion->sendCalib(fd); };
  s.queue_op = [](const core::AckedOp& op) { return P.uno->request(op); };
  s.free_slots = [] { return P.uno->freeSlots(); };
  s.set_logo_lib = [](bool on) { return H.library_set(on); };  // R37.1: the developer switch
  s.logo_running = [] { return P.logo->running(); };
  P.motion->setLogoLibSource(H.library_on);
  P.settings->setHooks(s);
  app::WifiController::Hooks w;  // R41: WiFi and calibration, each its own controller around the one desk
  w.queue_op = [](const core::AckedOp& op) { return P.uno->request(op); };
  P.settings->wifi().setHooks(w);
  app::CalibrationController::Hooks c;
  c.motion_active = [] { return P.motion->active(); };
  c.driver_fd = [] { return P.owner->driverFd(); };
  c.send_calib = [](int fd) { P.motion->sendCalib(fd); };
  c.set_cpm = [](uint16_t v) { return P.motion->setCpm(v); };  // review S-B3: MotionController saves its own
  c.reset_cpm = [] { P.motion->resetCpm(); };
  c.reset_roll = [] { P.motion->resetRoll(); };
  c.set_gyro_scale = [](uint16_t v) { return P.motion->setGyroScale(v); };
  c.set_game_cap = [](uint8_t p) { P.game->setCap(p); };
  P.settings->calibration().setHooks(c);
  P.tank->setSelfTestHooks({[] { return !P.link->synced(); }, [] { return !standingStill(); }, queueSelfTest});
}

bool startMotion(int fd, const logo::Action& a, uint32_t now, core::BridgeReason& why) {
  return H.start_motion != nullptr ? H.start_motion(fd, a, now, why) : P.motion->startLogo(fd, a, now, why);
}

void wireLogoGame() {  // R34, R41: the run's game mode, through GamePort
  app::GamePort g;
  g.start = [](bool game, uint32_t now) { return P.game->onRunStart(game, now); };
  g.ready = [] { return P.game->ready(); };
  g.caught = [] { return P.game->caught(); };
  g.end = [](uint32_t now) { P.game->onRunEnd(now); };
  g.backing = [](int16_t cm) { P.game->backing(cm); };
  g.cap = [] { return P.game->gameCap(); };
  P.logo->setGamePort(g);
}

// Plan N3 (Tank Logo LLD §20.5): the running program's hooks into the drive, the motion service and the Uno.
void wireLogo() {
  LogoController::Hooks h;
  h.claim = [](int fd, uint32_t now) { return P.drive->claim(fd, now); };
  h.keep = [](int fd, uint32_t now) { return P.owner->keepDriving(fd, now); };
  h.ota = [] { return P.drive->otaActive(); };
  h.take = H.take;
  h.start_motion = startMotion;
  h.stop_tank = [](bool owns, uint32_t now) {
    if (P.motion->active()) P.motion->end(core::MotionEvent::kCancel, now);  // STOPs only while its client owns it
    if (owns) P.link->sendStop(now);  // R4.6: never a STOP for a phone or the IR remote that took over
  };
  h.release = [](int fd, uint32_t now) { P.drive->onRelease(fd, -1, now); };
  h.uno_request = [](const core::AckedOp& op) { return P.uno->request(op); };
  h.cpm = [] { return P.motion->cpm(); };
  h.keep_go = [](uint32_t now) { P.motion->keepLogoGo(now); };
  P.logo->setHooks(h);
  wireLogoGame();
  // Plan Z2a (bridge LLD R26.4, R41): the skill's drive under the lease; the holder may move the camera until it ends.
  app::LeasePort lp;
  lp.start_drive = [](int fd, int32_t id, uint32_t now, core::BridgeReason& why) {
    if (!P.motion->startSkill(fd, id, now, why)) return false;
    P.owner->setLeaseHolder(P.skills->server());
    return true;
  };
  lp.end_drive = [](core::EndReason why, uint32_t now) {
    P.owner->clearLeaseHolder();
    P.motion->endSkill(why, now);  // a STOP while the program's phone owns the body; nothing if it already ended
  };
  lp.escaping = [](bool on) { P.game->escaping(on); };  // R34.16
  P.logo->setLeasePort(lp);
  P.logo->setSkillHub(P.skills);
  P.uno->setLogoDone([](uint8_t status) { P.logo->onUnoDone(status, H.now_ms()); });
}

bool gameEnvelope(uint8_t cap, uint8_t accel, uint8_t lock) {  // R34: through the Uno's acked queue
  core::AckedOp op;
  op.kind = core::AckedOp::Kind::kEnvelope;
  op.a = cap;
  op.r = accel;
  op.g = lock;
  op.fd = core::kGameClient;
  return P.uno->request(op);
}

bool gameSound(uint8_t id) {
  core::AckedOp beep;
  beep.kind = core::AckedOp::Kind::kSound;
  beep.a = id;
  return P.uno->request(beep);
}

void wireRouterGame() {  // a person's STOP and the engine's answers reach game mode
  CommandRouter::GameHooks r;
  r.on_stop = [](uint32_t now, bool press) { P.game->onStop(now, press); };
  r.on_answer = [](int32_t id, int32_t value, uint32_t now) { P.game->onAnswer(id, value, now); };
  r.on_person = [](const core::PersonEst& e, uint32_t now) { P.game->onPerson(e, now); };
  r.on_page = [](int fd) { P.game->sendState(fd); };
  P.router->setGameHooks(r);
}

// Plan G1 (bridge LLD R34): game mode - the engine's person stream and seeing-test pass, the envelope through the
// Uno's acked queue, caught / held / kept away, back_ok, the pages' game event; every DRIVE through its gate.
void wireGame() {
  GameController::Hooks g;
  g.people = [] { return P.skills->people(); };
  g.drive_gated = [] { return P.link->hasDriveGate(); };  // F2: no gate, no game
  g.server = [] { return P.skills->server(); };
  g.new_id = [] { return P.skills->newId(); };
  g.event_seq = [] { return P.tel->nextEventSeq(); };
  g.tank_ms = [] { return P.tel->tankMs(); };
  g.queue_envelope = gameEnvelope;
  g.queue_sound = gameSound;
  g.motion_keep_away = [](uint32_t now) { P.motion->keepAway(now); };
  g.roll_cm = [] { return static_cast<uint16_t>(P.motion->rollMm() / 10); };
  g.sonar_mm = [] { return P.link->snapshot().fast.dist_mm; };
  P.game->setHooks(g);
  app::RunPort r;  // R41: game mode reaches the running program only through this
  r.caught = [](uint32_t now) { P.logo->onCaught(now); };
  r.kept_away = [](uint32_t now) { P.logo->onKeptAway(now); };
  r.end_run = [](uint16_t code, uint32_t now) { P.logo->endWith(code, now); };
  P.game->setRunPort(r);
  P.game->setOut(P.out);
  P.game->setCap(ports::loadGameCap());
  P.link->setDriveGate(GameController::gateClamp, P.game);
  P.uno->setGameDone([](uint8_t status, bool on) { P.game->onEnvelopeDone(status, on, H.now_ms()); });
  wireRouterGame();
}

// A socket's close, in this order: the engine's close holds a game (R34 S12, held until STOP); then a running skill
// ends (7052, Plan Z2a) before the drive lets the client go; the /ai pages forget it.
void wireClients() {
  P.clients->onClose([](int fd, uint32_t now) {
    if (fd >= 0 && fd == P.skills->server()) P.game->onEngineGone(now);
  });
  P.clients->onClose([](int fd, uint32_t now) { P.logo->onClientClose(fd, now); });
  P.clients->onClose([](int fd, uint32_t now) { P.drive->onClientClose(fd, now); });
  P.clients->onClose([](int fd, uint32_t) { P.pages->onClose(fd); });
}

void telemetry(uint32_t now) {
  const TelemetryPublisher::News news = P.tel->poll();  // td / tds to the clients that asked
  if (news.fast) {
    P.motion->onTelemetry(now);  // roll-on + the motion service step (50 Hz)
    P.tel->afterFast();          // tf at 10 Hz
  }
  P.motion->tick(now);  // telemetry gap / drive_rate deadman
  P.tel->tickTs(now);   // 1 Hz, also while the Uno is silent (body_offline)
}

}  // namespace

void wireAll(const BridgeParts& parts, const PlatformHooks& platform) {
  P = parts;
  H = platform;
  wireLogo();
  wireGame();
  wireViews();
  wireEvents();
  wireSettingsAndTank();
  wireClients();
}

void stepAll(uint32_t now) {
  P.drive->tick(now);  // owner from a new slow frame, the 5 s handback, silent clients
  P.link->step(now);
  core::LinkEvent ev{};
  while (P.link->popEvent(ev)) P.events->route(ev, now);
  P.game->tick(now);  // R34: the person estimate, the envelope, caught / held - before any DRIVE this loop
  telemetry(now);
  P.logo->tick(now);  // Plan N3: a running Tank Logo program's slice; Z2a: the lease deadman (SkillHub::tick)
  P.router->skillServer().tick(H.things_lock());  // the things list committed, the /ai pages told the feed's address
  P.settings->tick(now);  // confirmations, WiFi results, restart
  P.uno->tick(now);       // the next acked Uno request
}

}  // namespace app
}  // namespace cq
