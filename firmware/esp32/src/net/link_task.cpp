// The link task (bridge LLD R2.7, R14, R15): composition root of the controllers and the 2 ms loop on core 1.
#include "net/link_task.h"

#include <Arduino.h>
#include <esp_system.h>
#include <esp_timer.h>
#include <esp_task_wdt.h>

#include <new>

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
#include "board_config.h"
#include "core/body_link.h"
#include "core/event_log.h"
#include "core/frame_tx.h"
#include "core/link_owner.h"
#include "core/ai_pages.h"
#include "core/skill_hub.h"
#include "core/ws_clients.h"
#include "core/ws_codec.h"
#include "core/ws_json.h"
#include "core/ws_json_skill.h"
#include "ports/motion_store.h"
#include "net/app_settings.h"
#include "net/log.h"
#include "net/logo_worker.h"
#include "net/psram.h"
#include "net/uart_port.h"
#include "version.h"

namespace cq {
namespace net {
namespace {

QueueHandle_t g_queue = nullptr;
portMUX_TYPE g_status_mux = portMUX_INITIALIZER_UNLOCKED;
LinkStatus g_status;
const char* noSensor() { return "none"; }
const char* (*g_sensor)() = noSensor;

// The objects, in dependency order (all static; link task only).
UartPort g_uart;
core::FrameTx g_tx;
core::BodyLink g_link(g_tx);
core::LinkOwner g_owner;
core::WsClients g_ws;
core::EventLog& g_log = *inPsram<core::EventLog>();  // Plan O (LLD R13): the Log tab; E-B1: 7 KB in PSRAM
app::Replies& g_out = *inPsram<app::Replies>(g_ws);  // review E-B1: its 4 KB of buffers in PSRAM
app::TelemetryPublisher g_tel(g_out, g_link);
app::UnoChannel g_uno(g_link, g_tx, g_out);
app::MotionController g_motion(g_out, g_log, g_link, g_owner, g_tel);
app::SettingsController g_settings(g_out, g_log, g_link);
app::TankAppController g_tank(g_out, g_log, g_link);
app::DriveController g_drive(g_out, g_log, g_owner, g_uno, g_motion, g_settings, g_tel);
app::UnoEventRouter g_events(g_out, g_log, g_tel, g_link);
core::SkillHub& g_skills = *inPsram<core::SkillHub>();  // Z2a (R26.1): the skill server, its things, the lease; PSRAM
core::AiPages g_pages;    // Plan Z2b-1 (bridge LLD R27.1): the /ai pages, told where the engine's AI feed is
app::GameController g_game;  // Plan G1 (bridge LLD R34): game mode - the people games' safety under every program
// Plan N3: built in linkTaskStart - the running program and its Vm live in the logo worker's memory (PSRAM).
alignas(app::LogoController) unsigned char g_logo_mem[sizeof(app::LogoController)];
app::LogoController* g_logo = nullptr;
app::CommandRouter* g_router = nullptr;

void drainTx() {
  const uint8_t* p = nullptr;
  size_t len = 0;
  while ((len = g_tx.peek(p)) != 0) {
    if (g_uart.txFree() < len) return;  // next tick (UART drains 25 B/ms); never a partial chunk
    g_uart.write(p, len);
    g_tx.pop();
  }
}

void handleCommand(const LinkCommand& cmd, uint32_t now) {
  switch (cmd.kind) {
    case LinkCommand::Kind::kWsOpen: g_drive.onClientOpen(cmd.fd, now); break;
    case LinkCommand::Kind::kWsClose:
      if (cmd.fd >= 0 && cmd.fd == g_skills.server()) g_game.onEngineGone(now);  // R34 S12: held until STOP
      g_logo->onClientClose(cmd.fd, now);  // Plan Z2a: the skill server's close ends a running skill (7052) first
      g_drive.onClientClose(cmd.fd, now);
      g_pages.onClose(cmd.fd);
      break;
    case LinkCommand::Kind::kWsText: g_router->onText(cmd.fd, cmd.text, cmd.len, cmd.post_seq, now); break;
    case LinkCommand::Kind::kOtaStart:
    default: g_drive.startOta(now); break;
  }
}

// Plan Z2b-1 (bridge LLD R27.1): the feed's address checked once a loop - so every way the server's socket ends
// (a close, a ghost, the 3 s silent rule) reaches the pages as url null.
void announceAiPages() {
  if (!g_pages.changed(g_skills.pageUrl())) return;
  const size_t len = core::AiPages::text(g_out.buf(), g_out.cap(), g_skills.pageUrl(), g_skills.pageProto());
  for (uint8_t i = 0; i < core::AiPages::kMax; ++i) {
    if (g_pages.fdAt(i) >= 0) g_out.to(g_pages.fdAt(i), len);
  }
}

void telemetry(uint32_t now) {
  const app::TelemetryPublisher::News news = g_tel.poll();  // td / tds to the clients that asked
  if (news.fast) {
    g_motion.onTelemetry(now);  // roll-on + the motion service step (50 Hz)
    g_tel.afterFast();          // tf at 10 Hz
  }
  g_motion.tick(now);  // telemetry gap / drive_rate deadman
  g_tel.tickTs(now);   // 1 Hz, also while the Uno is silent (body_offline)
}

void publishStatus() {
  LinkStatus s;
  s.state = g_owner.state();
  s.ota_active = g_drive.otaActive();
  s.ota_allowed = g_owner.otaAllowed() && !g_drive.otaActive();
  s.synced = g_link.synced();
  s.hello = g_link.hello();
  snprintf(s.driver, sizeof(s.driver), "%s", g_drive.ownerView().client);
  s.ws_clients = static_cast<uint8_t>(g_ws.count());
  s.frames_tx = g_link.stats().frames_tx;
  s.frames_rx = g_link.stats().frames_rx;
  s.bad_crc = g_link.parserStats().bad_crc;
  s.tx_dropped = g_tx.dropped();
  s.logo_running = g_logo->running();
  portENTER_CRITICAL(&g_status_mux);
  g_status = s;
  portEXIT_CRITICAL(&g_status_mux);
}

void step(uint32_t now) {
  uint8_t rx[256];
  size_t n = 0;
  while ((n = g_uart.read(rx, sizeof(rx))) != 0) {  // snapshot, events, STOP ACKs
    g_link.onUartBytes(rx, n, now, static_cast<uint64_t>(esp_timer_get_time()));  // Plan Q1: bus_us
  }
  LinkCommand cmd;
  while (xQueueReceive(g_queue, &cmd, 0) == pdTRUE) handleCommand(cmd, now);
  g_drive.tick(now);  // owner from a new slow frame, the 5 s handback, silent clients
  g_link.step(now);
  core::LinkEvent ev{};
  while (g_link.popEvent(ev)) g_events.route(ev, now);
  g_game.tick(now);  // R34: the person estimate, the envelope, caught / held - before any DRIVE this loop
  telemetry(now);
  g_logo->tick(now);     // Plan N3: a running Tank Logo program's slice; Z2a: the lease deadman (SkillHub::tick)
  if (g_skills.commitPending()) g_skills.tryCommit(logoThingsLock());  // a finished things list (2 ms lock at most)
  announceAiPages();
  g_settings.tick(now);  // confirmations, WiFi results, restart
  g_uno.tick(now);       // the next acked Uno request
  drainTx();
}

void linkTask(void*) {
  uint32_t last_publish = 0;
  TickType_t wake = xTaskGetTickCount();
  g_drive.begin(millis());  // R14 (design-notes §95): master of the Uno link from boot, with or without phones
  esp_task_wdt_add(nullptr);  // R15.8: a stuck link task restarts the bridge after 3 s
  for (;;) {
    const uint32_t now = millis();
    esp_task_wdt_reset();
    step(now);
    if (now - last_publish >= 100) {
      last_publish = now;
      publishStatus();
    }
    vTaskDelayUntil(&wake, pdMS_TO_TICKS(board::kLinkTickMs));
  }
}

// ---- wiring: the hooks between the controllers (captureless functions; no virtual, standard §1.1) ----
void wireViews() {
  g_tel.setViews({[] { return g_drive.ownerView(); }, [] { return g_motion.view(); }, [] { return !g_link.synced(); }});
  app::MotionController::Hooks m;
  m.claim = [](int fd, uint32_t now, bool moving) { return g_drive.claim(fd, now, moving); };
  m.ota = [] { return g_drive.otaActive(); };
  m.logo_fd = [] { return g_logo->fd(); };  // Plan N3: a running program is its page's primitive
  m.logo_end = [](const core::PrimitiveEnd& e, uint32_t now) {
    core::PrimitiveEnd x = e;  // R34 (review I5): in a game a block (the obstacle brake, pushing but not moving)
    if (x.reason == core::EndReason::kBlocked && g_game.state() != core::GameState::kOff) {  // ends the move as
      x.reason = core::EndReason::kDone;                                                   // kept away - not 7024,
      x.ok = true;                                                                         // not caught
    }
    g_logo->onPrimitiveEnd(x, now);
  };
  m.logo_event = [](core::MotionEvent e, uint32_t now) { g_logo->onMotionEvent(e, now); };
  m.lease_ok = [](int fd, int32_t id, uint32_t now) { return g_skills.leaseOk(fd, id, now); };  // Plan Z2a
  g_motion.setHooks(m);
}

void wireEvents() {
  app::UnoEventRouter::Sinks sinks{};
  sinks.body_online = [](uint32_t now) {
    g_drive.onSynced(true, now);
    g_game.onBodyOnline(now);  // R34: a game arms again; no game: the envelope cleared (boot, Uno restart)
  };
  sinks.body_offline = [](uint8_t, int16_t, uint32_t now) {
    g_motion.end(core::MotionEvent::kBodyOffline, now);
    g_drive.onSynced(false, now);
    g_uno.onBodyOffline();  // every waiting request answered (Review Focus 2)
  };
  sinks.uno_owner = [](uint8_t o, uint32_t now) { g_drive.onUnoOwner(o, now); };
  sinks.body_restart = [](uint32_t now) { g_game.onBodyOnline(now); };  // R34 (review C1): its envelope is gone
  sinks.button_press = [](uint32_t now) { g_settings.onButtonPress(now); };
  sinks.motion_event = [](uint8_t e, uint32_t now) {
    if (e == static_cast<uint8_t>(proto::EventKind::kStall) && g_game.state() != core::GameState::kOff) {
      return g_game.onCaughtEvent(now);  // R34 (review I3): a held track in a game is caught - the program goes on
    }
    g_motion.end(e == static_cast<uint8_t>(proto::EventKind::kStall) ? core::MotionEvent::kBodyStall
                                                                     : core::MotionEvent::kBodyEncoderFault, now);
  };
  sinks.ack_result = [](uint8_t seq, uint8_t status) { g_uno.onAck(seq, status); };
  sinks.stop_result = [](uint8_t status) { g_uno.onStopResult(status); };
  sinks.setting_value = [](uint8_t id, int32_t v) { g_uno.onSettingValue(id, v); };
  sinks.alarm = [](uint8_t e, uint32_t now) {  // Plan N3: ends a running Tank Logo program
    g_logo->onUnoAlarm(e == static_cast<uint8_t>(proto::EventKind::kBattCritical) ? logo::RunEvent::kBatteryLow
                                                                                  : logo::RunEvent::kTilt, now);
  };
  g_events.setSinks(sinks);
}

bool standingStill() {  // the self-test needs a tank that is not driving
  const core::TankSnapshot& s = g_link.snapshot();
  return !g_motion.active() && g_owner.state() != core::LinkState::kWebDriving && !(s.slow_valid && s.slow.driving != 0);
}

bool queueSelfTest(int fd, int32_t id) {
  core::AckedOp op;
  op.kind = core::AckedOp::kSelfTest;
  op.fd = fd;
  op.id = id;
  return g_uno.request(op);
}

void wireSettingsAndTank() {
  g_settings.setHooks({[] { return g_motion.active(); }, [] { return g_drive.otaActive(); },
                       [] { return g_owner.driverFd(); }, [](int fd) { g_motion.sendCalib(fd); },
                       [](const core::AckedOp& op) { return g_uno.request(op); }, &g_motion.cpm(), &g_motion.rollMm(),
                       [] { return g_uno.freeSlots(); }, &g_motion.coastMs(),
                       [](uint16_t v) { return g_motion.setGyroScale(v); }, [](uint8_t p) { g_game.setCap(p); }});
  g_tank.setSelfTestHooks({[] { return !g_link.synced(); }, [] { return !standingStill(); }, queueSelfTest});
}

// Plan N3 (Tank Logo LLD §20.5): the running program's hooks into the drive, the motion service and the Uno.
void wireLogo() {
  app::LogoController::Hooks h;
  h.claim = [](int fd, uint32_t now) { return g_drive.claim(fd, now); };
  h.keep = [](int fd, uint32_t now) { return g_owner.keepDriving(fd, now); };
  h.ota = [] { return g_drive.otaActive(); };
  h.take = logoTake;
  h.start_motion = [](int fd, const logo::Action& a, uint32_t now, core::BridgeReason& why) {
    return g_motion.startLogo(fd, a, now, why);
  };
  h.stop_tank = [](bool owns, uint32_t now) {
    if (g_motion.active()) g_motion.end(core::MotionEvent::kCancel, now);  // STOPs only while its client owns it
    if (owns) g_link.sendStop(now);  // R4.6: never a STOP for a phone or the IR remote that took over
  };
  h.release = [](int fd, uint32_t now) { g_drive.onRelease(fd, -1, now); };
  h.uno_request = [](const core::AckedOp& op) { return g_uno.request(op); };
  h.cpm = [] { return g_motion.cpm(); };
  h.keep_go = [](uint32_t now) { g_motion.keepLogoGo(now); };
  // Plan Z2a (bridge LLD R26.4): the skill's drive under the lease; the holder may move the camera until it ends.
  h.start_skill = [](int fd, int32_t id, uint32_t now, core::BridgeReason& why) {
    if (!g_motion.startSkill(fd, id, now, why)) return false;
    g_owner.setLeaseHolder(g_skills.server());
    return true;
  };
  h.end_skill = [](core::EndReason why, uint32_t now) {
    g_owner.clearLeaseHolder();
    g_motion.endSkill(why, now);  // a STOP while the program's phone owns the body; nothing if it already ended
  };
  h.game_start = [](bool game, uint32_t now) { return g_game.onRunStart(game, now); };  // R34
  h.game_ready = [] { return g_game.ready(); };
  h.game_caught = [] { return g_game.caught(); };
  h.game_end = [](uint32_t now) { g_game.onRunEnd(now); };
  h.game_backing = [](int16_t cm) { g_game.backing(cm); };
  h.game_escaping = [](bool on) { g_game.escaping(on); };  // R34.16
  h.game_cap = [] { return g_game.gameCap(); };
  g_logo->setHooks(h);
  g_logo->setSkillHub(&g_skills);
  g_uno.setLogoDone([](uint8_t status) { g_logo->onUnoDone(status, millis()); });
}

bool gameEnvelope(uint8_t cap, uint8_t accel, uint8_t lock) {  // R34: through the Uno's acked queue
  core::AckedOp op;
  op.kind = core::AckedOp::kEnvelope;
  op.a = cap;
  op.r = accel;
  op.g = lock;
  op.fd = core::kGameClient;
  return g_uno.request(op);
}

void gameCaught(uint32_t now) {  // R34 S3: everything stops, one beep; the program goes on
  g_logo->onCaught(now);   // a running skill ends "caught"
  g_motion.keepAway(now);  // any other primitive ends as done
  core::AckedOp beep;
  beep.kind = core::AckedOp::kSound;
  beep.a = static_cast<uint8_t>(proto::SoundId::kBlip);
  g_uno.request(beep);
}

int32_t gameAskBack(int16_t cm) {  // R34: may a backward move this long run over trusted floor?
  if (g_skills.server() < 0) return -1;
  const int32_t id = g_skills.newId();
  g_out.to(g_skills.server(), core::jsonSkillAskBackOk(g_out.buf(), g_out.cap(), id, cm));
  return id;
}

// Plan G1 (bridge LLD R34): game mode - the engine's person stream and seeing-test pass, the envelope through the
// Uno's acked queue, caught / held / kept away, back_ok, the pages' game event; every DRIVE through its gate.
void wireGame() {
  app::GameController::Hooks g;
  g.people = [] { return g_skills.people(); };
  g.send_game = [](bool on) {
    if (g_skills.server() >= 0) g_out.to(g_skills.server(), core::jsonGame(g_out.buf(), g_out.cap(), on));
  };
  g.queue_envelope = gameEnvelope;
  g.keep_away = [](uint32_t now) {
    g_logo->onKeptAway(now);  // a running skill word ends normally (design-notes §240)
    g_motion.keepAway(now);   // any other primitive ends as done
  };
  g.caught = gameCaught;
  g.end_run = [](uint16_t code, uint32_t now) { g_logo->endWith(code, now); };
  g.ask_back = gameAskBack;
  g.event = [](core::GameState st, int16_t, uint16_t caught) {
    g_out.all(core::jsonGameEvent(g_out.buf(), g_out.cap(), g_tel.nextEventSeq(), g_tel.tankMs(), st, caught));
  };
  g.roll_cm = [] { return static_cast<uint16_t>(g_motion.rollMm() / 10); };
  g.sonar_mm = [] { return g_link.snapshot().fast.dist_mm; };
  g_game.setHooks(g);
  g_game.setCap(ports::loadGameCap());
  g_link.setDriveGate(app::GameController::gateClamp, &g_game);
  g_uno.setGameDone([](uint8_t status, bool on) { g_game.onEnvelopeDone(status, on, millis()); });
  app::CommandRouter::GameHooks r;
  r.on_stop = [](uint32_t now, bool press) { g_game.onStop(now, press); };
  r.on_answer = [](int32_t id, int32_t value, uint32_t now) { g_game.onAnswer(id, value, now); };
  r.on_person = [](const core::PersonEst& e, uint32_t now) { g_game.onPerson(e, now); };
  r.on_page = [](int fd) {  // an /ai page that (re)connects mid-game sees its moment at once (G3 final review I1)
    g_out.to(fd, core::jsonGameEvent(g_out.buf(), g_out.cap(), g_tel.nextEventSeq(), g_tel.tankMs(), g_game.state(),
                                     g_game.caughtCount()));
  };
  g_router->setGameHooks(r);
}

}  // namespace

void linkTaskStart(const char* (*camera_sensor)()) {
  g_sensor = camera_sensor;
  g_motion.begin();  // Plan K: counts per metre and roll-on, before the link task runs
  net::appForgetAiUrl();  // design-notes §200: the retired Settings AI address leaves the flash
  g_logo = new (g_logo_mem) app::LogoController(g_out, g_log, g_link, g_tel, logoRunningProgram(), logoVm(),
                                                logoLaunchedVm());
  g_logo->setListPool(logoListPool());  // Plan N10
  g_router = inPsram<app::CommandRouter>(g_drive, g_motion, g_settings, g_tank, *g_logo, g_tel, g_out);
  g_router->setHello(CQ_FW_VERSION, g_sensor);
  g_router->setSkillHub(&g_skills);
  g_router->setAiPages(&g_pages);
  g_router->setClockUs([]() { return static_cast<uint64_t>(esp_timer_get_time()); });  // Plan Q1: pong
  wireLogo();
  wireGame();
  wireViews();
  wireEvents();
  wireSettingsAndTank();
  g_log.add(core::LogKind::kBoot, static_cast<int32_t>(esp_reset_reason()), 0, "", 0, millis());
  g_uart.begin();
  g_queue = xQueueCreate(16, sizeof(LinkCommand));
  xTaskCreatePinnedToCore(linkTask, "link", 8192, nullptr, 5, nullptr, 1);
  logf("uno link: Serial1 RX %d TX %d %lu baud", board::kUnoRxPin, board::kUnoTxPin,
       static_cast<unsigned long>(board::kUnoBaud));
}

bool linkPost(const LinkCommand& cmd, bool to_front) {
  if (g_queue == nullptr) return false;
  const TickType_t wait = pdMS_TO_TICKS(100);  // drained every 2 ms: waits only if 16 are queued
  return (to_front ? xQueueSendToFront(g_queue, &cmd, wait) : xQueueSendToBack(g_queue, &cmd, wait)) == pdTRUE;
}

const core::SkillHub& linkSkillHub() { return g_skills; }

LinkStatus linkStatus() {
  portENTER_CRITICAL(&g_status_mux);
  const LinkStatus s = g_status;
  portEXIT_CRITICAL(&g_status_mux);
  return s;
}

}  // namespace net
}  // namespace cq
