// Settings, camera trims, the developer switch and restart; the tank's button for all three settings controllers
// (bridge LLD R9, R13, R15.4, R41). A change from a page waits at the one ConfirmDesk; a press takes it and this
// routes it by kind (WiFi, calibration, an Uno setting); a double press switches the WiFi.
#pragma once

#include <stdint.h>

#include "app/calibration_controller.h"
#include "app/confirm_desk.h"
#include "app/replies.h"
#include "app/wifi_controller.h"
#include "core/acked_ops.h"
#include "core/body_link.h"
#include "core/confirm.h"
#include "core/event_log.h"
#include "core/ws_codec.h"

namespace cq {
namespace app {

class SettingsController {
 public:
  struct Hooks {  // the other controllers' parts of a setting
    bool (*motion_active)();
    bool (*ota)();
    int (*driver_fd)();
    void (*send_calib)(int fd);
    bool (*queue_op)(const core::AckedOp& op);  // false: the Uno request queue is full
    size_t (*free_slots)();  // free Uno request slots (shared with the phones' requests, R15.5)
    // R37.1: the developer switch - saved, the check box emptied; false = no library image (UNAVAILABLE)
    bool (*set_logo_lib)(bool on) = nullptr;
    bool (*logo_running)() = nullptr;             // a Logo program runs (the switch waits: BUSY)
  };

  SettingsController(Replies& out, core::EventLog& log, const core::BodyLink& link)
      : m_out(out), m_log(log), m_link(link), m_desk(out), m_wifi(out, log, link, m_desk), m_calib(out, m_desk) {}
  void setHooks(const Hooks& h) { m_h = h; }
  const Hooks& hooks() const { return m_h; }  // R39.2: the wiring pin test
  WifiController& wifi() { return m_wifi; }
  CalibrationController& calibration() { return m_calib; }
  void onCommand(int fd, int32_t id, const core::WsCommand& c, uint32_t now);  // setting, restart
  void onLogoLib(int fd, int32_t id, bool on);  // R37.1: the developer switch (rides on a calib message)
  void onButtonPress(uint32_t now);
  void onClientClosed(int fd) { m_desk.dropClient(fd); }
  void tick(uint32_t now);  // expired confirmations, WiFi results, a due restart

 private:
  uint32_t tankMs() const;
  void onSetting(int fd, int32_t id, const core::WsCommand& c, uint32_t now);
  void onTry(int fd, int32_t id, const core::WsCommand& c);  // R23: a camera trim, RAM only
  void onRestart(int fd, int32_t id, uint32_t now);
  void applyChange(core::PendingChange& ch);
  void applySetting(const core::PendingChange& ch);

  Replies& m_out;
  core::EventLog& m_log;
  const core::BodyLink& m_link;
  Hooks m_h{};
  ConfirmDesk m_desk;  // first: the WiFi and calibration controllers ask at it
  WifiController m_wifi;
  CalibrationController m_calib;
  uint32_t m_restart_at = 0;
};

}  // namespace app
}  // namespace cq
