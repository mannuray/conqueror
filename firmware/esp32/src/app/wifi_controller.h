// The WiFi from the pages and the tank's button (bridge LLD R9, R13, R41): status, scan, a saved network, forget,
// the mode, the AP password - each change waits at the confirm desk; the double press switches the mode.
#pragma once

#include <stdint.h>

#include "app/confirm_desk.h"
#include "app/replies.h"
#include "core/acked_ops.h"
#include "core/body_link.h"
#include "core/event_log.h"
#include "core/wifi_types.h"
#include "core/ws_codec.h"

namespace cq {
namespace app {

class WifiController {
 public:
  struct Hooks {
    bool (*queue_op)(const core::AckedOp& op) = nullptr;  // the jingle and the blink (a full queue drops them)
  };

  WifiController(Replies& out, core::EventLog& log, const core::BodyLink& link, ConfirmDesk& desk)
      : m_out(out), m_log(log), m_link(link), m_desk(desk) {}
  void setHooks(const Hooks& h) { m_h = h; }
  const Hooks& hooks() const { return m_h; }  // R39.2: the wiring pin test
  void onCommand(int fd, int32_t id, const core::WsCommand& c, uint32_t now);  // wifi_*, ap_password
  void apply(core::PendingChange& ch);  // a confirmed WiFi change (the password wiped after)
  void toggle();                        // the double press: home WiFi <-> own AP
  void tick(uint32_t now);              // the WiFi task's results

 private:
  uint32_t tankMs() const;
  void sendStatus(int fd);
  void onScan(int fd, int32_t id);
  void pushFeedback(bool to_ap);
  void onResult(const core::WifiResult& res, uint32_t now);

  Replies& m_out;
  core::EventLog& m_log;
  const core::BodyLink& m_link;
  ConfirmDesk& m_desk;
  Hooks m_h{};
};

}  // namespace app
}  // namespace cq
