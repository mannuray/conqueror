// The bridge's one wiring (bridge LLD R39.2): the hooks between the controllers and the controllers' part of each
// link loop, shared by the tank's link task (net/link_task.cpp) and the laptop's bridge (host/host_bridge.cpp), so a
// hook can no longer be wired on one side only. The few platform points come in as PlatformHooks.
#pragma once

#include <stddef.h>
#include <stdint.h>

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
#include "core/link_owner.h"
#include "core/skill_hub.h"
#include "core/things_store.h"

namespace cq {
namespace app {

// The controllers the wiring joins (owned by the platform: statics and PSRAM on the tank, one Parts on the laptop).
struct BridgeParts {
  core::BodyLink* link = nullptr;
  core::LinkOwner* owner = nullptr;
  Replies* out = nullptr;
  TelemetryPublisher* tel = nullptr;
  UnoChannel* uno = nullptr;
  MotionController* motion = nullptr;
  SettingsController* settings = nullptr;
  TankAppController* tank = nullptr;
  DriveController* drive = nullptr;
  UnoEventRouter* events = nullptr;
  core::SkillHub* skills = nullptr;
  core::AiPages* pages = nullptr;
  GameController* game = nullptr;
  ClientLifecycle* clients = nullptr;
  LogoController* logo = nullptr;
  CommandRouter* router = nullptr;
};

// What differs between the tank and the laptop.
struct PlatformHooks {
  LogoController::Took (*take)(uint32_t prog, logo::Program& out, char* name, size_t cap) = nullptr;  // checked program
  // A Logo motion; nullptr: MotionController::startLogo (the tank). The sim refuses the words that move the body.
  bool (*start_motion)(int fd, const logo::Action& a, uint32_t now, core::BridgeReason& why) = nullptr;
  uint32_t (*now_ms)() = nullptr;          // the clock for the Uno's late answers
  bool (*library_on)() = nullptr;          // the developer switch (R37.1) ...
  bool (*library_set)(bool on) = nullptr;  // ... and turning it
  const core::LockPort& (*things_lock)() = nullptr;  // the things list's lock (the Logo worker's)
};

// Wires every hook (the parts must outlive the wiring; a second call rewires to new parts).
void wireAll(const BridgeParts& parts, const PlatformHooks& platform);
// The controllers' part of one link loop, in order; the platform reads the UART and its queue before it and sends
// the TX frames after it.
void stepAll(uint32_t now);

}  // namespace app
}  // namespace cq
