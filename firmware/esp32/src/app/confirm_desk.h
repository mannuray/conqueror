// The one desk a change from a page waits at for the tank's button (bridge LLD R9.3, R41, review F9): the WiFi,
// calibration and settings controllers ask here; a press takes the change, a double press with nothing waiting
// switches the WiFi. Link task only.
#pragma once

#include <stdint.h>

#include "app/replies.h"
#include "core/confirm.h"

namespace cq {
namespace app {

class ConfirmDesk {
 public:
  explicit ConfirmDesk(Replies& out) : m_out(out) {}
  // A change waits for the button (30 s); another client's change already waiting: BUSY, never swapped in.
  void ask(const core::PendingChange& c, uint32_t now);
  bool take(core::PendingChange& out) { return m_gate.take(out); }
  core::ButtonAction press(uint32_t now) { return m_button.onPress(now); }
  void dropClient(int fd) { m_gate.dropClient(fd); }
  void tick(uint32_t now);  // a change not confirmed in 30 s: confirm_expired

 private:
  Replies& m_out;
  core::ConfirmGate m_gate;
  core::ButtonRouter m_button{m_gate};
};

}  // namespace app
}  // namespace cq
