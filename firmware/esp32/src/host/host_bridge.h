// The bridge on the laptop (bridge LLD R37.2, Plan S1): the same controllers and the same wiring as the tank's link
// task (net/link_task.cpp), the ESP32's parts swapped for the laptop's - the recording ports (fakes/) for the
// sockets and the flash, the HostBody for the Uno, a CheckBox checked in place for the Logo worker. Host only.
#pragma once

#include <stdint.h>

#include <string>

#include "app/command_router.h"
#include "app/game_controller.h"
#include "app/logo_controller.h"
#include "app/motion_controller.h"
#include "app/settings_controller.h"
#include "app/uno_event_router.h"
#include "host/host_body.h"

namespace cq {
namespace host {

void bridgeBegin(uint16_t stop_mm, uint32_t now);
void bridgeOpen(int fd, uint32_t now);
void bridgeClose(int fd, uint32_t now);
void bridgeText(int fd, const std::string& text, uint32_t now);
void bridgeStep(uint32_t now);  // one 2 ms link loop, the Uno's answers and telemetry included
// Checks a program as the Logo worker does (the engine's things when it is connected): its number for logo_run,
// 0 when it cannot run (`why` says).
uint32_t bridgeCheck(const std::string& src, std::string& why);
// The same check as the tank's POST /logo/check reply (Tank Logo LLD §20.4), as one string; `ok` when it can run
// (Plan T1: cq-logo-run --check).
std::string bridgeCheckJson(const std::string& src, bool& ok);
bool bridgeSetLibrary(bool on);  // the developer switch (R37.1): false when the library's image does not build
bool bridgeEngineReady();  // the engine's hello came and its things list is in
bool bridgeBodyReady();  // the Uno said hello and its telemetry flows (a run before is refused BODY_OFFLINE)
bool bridgeRunning();
void bridgeStepClock(bool on);  // --step (R37.6): the bridge's microsecond clock from the step clock
HostBody& bridgeBody();
// R39.2: the hooks the wiring set, for the test that pins it (every slot set, the drive gate in place).
struct WiringView {
  const app::GameController::Hooks* game;
  const app::LogoController::Hooks* logo;
  const app::CommandRouter::GameHooks* router_game;
  const app::MotionController::Hooks* motion;
  const app::SettingsController::Hooks* settings;
  const app::UnoEventRouter::Sinks* events;
  bool drive_gate;
  const app::LeasePort* lease;  // Plan K7 (R41)
  const app::GamePort* game_port;
  const app::RunPort* run_port;
  const app::WifiController::Hooks* wifi;
  const app::CalibrationController::Hooks* calibration;
};
WiringView bridgeWiring();

}  // namespace host
}  // namespace cq
