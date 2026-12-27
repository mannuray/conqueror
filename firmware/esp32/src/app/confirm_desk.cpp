// The confirm desk (bridge LLD R41): today's askConfirm and the expiry, moved from SettingsController unchanged.
#include "app/confirm_desk.h"

#include <string.h>

namespace cq {
namespace app {

void ConfirmDesk::ask(const core::PendingChange& c, uint32_t now) {
  if (m_gate.busyFor(c.fd)) {  // Plan O final review I2: another device's change waits for the button
    m_out.nack(c.fd, c.id, core::BridgeReason::kBusy);
    return;
  }
  m_gate.begin(c, now);
  m_out.to(c.fd, core::jsonConfirm(m_out.buf(), m_out.cap(), core::changeName(c.kind),
                                   static_cast<uint8_t>(core::ConfirmGate::kWindowMs / 1000)));
}

void ConfirmDesk::tick(uint32_t now) {
  core::PendingChange old;
  if (m_gate.expired(now, old)) {
    m_out.to(old.fd, core::jsonConfirmExpired(m_out.buf(), m_out.cap(), core::changeName(old.kind)));
    memset(old.pass, 0, sizeof(old.pass));
  }
}

}  // namespace app
}  // namespace cq
