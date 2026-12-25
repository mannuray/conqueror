// The link task (bridge LLD R2.7, R14, R15): composition root of the controllers and the 2 ms loop on core 1.
#include "net/link_task.h"

#include <Arduino.h>
#include <esp_system.h>
#include <esp_timer.h>
#include <esp_task_wdt.h>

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
#include "net/app_settings.h"
#include "net/http_server.h"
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
app::GameController g_game;
app::ClientLifecycle g_clients;  // review S-B1: who hears a page's socket close, in order  // Plan G1 (bridge LLD R34): game mode - the people games' safety under every program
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
    case LinkCommand::Kind::kWsClose: g_clients.closed(cmd.fd, now); break;
    case LinkCommand::Kind::kWsText: g_router->onText(cmd.fd, cmd.text, cmd.len, cmd.post_seq, now); break;
    case LinkCommand::Kind::kOtaStart:
    default: g_drive.startOta(now); break;
  }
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
  s.bad_decode = g_link.stats().bad_decode;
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
  app::stepAll(now);  // the controllers, in order (app/bridge_wiring.cpp, shared with the laptop's bridge)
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
      wsKick();  // R39.3: a held message (a stuck client) tried again
    }
    vTaskDelayUntil(&wake, pdMS_TO_TICKS(board::kLinkTickMs));
  }
}

uint32_t nowMs() { return millis(); }

app::BridgeParts parts() {
  app::BridgeParts b;
  b.link = &g_link;
  b.owner = &g_owner;
  b.out = &g_out;
  b.tel = &g_tel;
  b.uno = &g_uno;
  b.motion = &g_motion;
  b.settings = &g_settings;
  b.tank = &g_tank;
  b.drive = &g_drive;
  b.events = &g_events;
  b.skills = &g_skills;
  b.pages = &g_pages;
  b.game = &g_game;
  b.clients = &g_clients;
  b.logo = g_logo;
  b.router = g_router;
  return b;
}

void wire() {  // R39.2: the one wiring, shared with the laptop's bridge
  app::PlatformHooks h;
  h.take = logoTake;
  h.now_ms = nowMs;  // start_motion: MotionController::startLogo
  h.library_on = logoLibraryOn;
  h.library_set = logoLibrarySet;
  h.things_lock = logoThingsLock;
  app::wireAll(parts(), h);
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
  wire();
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
