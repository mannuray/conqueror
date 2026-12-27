// The skill lease from start to end (bridge LLD R41.4): the order of every step is today's (Plan Z2a, R26.4, R34.16).
#include "app/lease_session.h"

namespace cq {
namespace app {

bool LeaseSession::start(const LeaseStart& s, uint32_t now, core::BridgeReason& why) {
  if (m_hub == nullptr || m_port.start_drive == nullptr) return false;
  const int32_t id = m_hub->newId();
  if (!m_port.start_drive(s.fd, id, now, why)) return false;
  int32_t replaced = -1;
  m_hub->start(id, now, &replaced);
  if (replaced >= 0) {  // never while every end goes through end() - but a lease is never replaced silently
    m_out.to(m_hub->server(), core::jsonSkillEnd(m_out.buf(), m_out.cap(), replaced, core::LeaseEnd::kEnded));
  }
  m_id = id;
  if (s.action->skill == logo::SkillKind::kEscape && m_port.escaping != nullptr) m_port.escaping(true);
  m_out.to(m_hub->server(), core::jsonSkillStart(m_out.buf(), m_out.cap(), id, *s.action, s.run));
  return true;
}

void LeaseSession::end(const LeaseEndCall& e, uint32_t now) {
  if (m_id < 0) return;
  const int32_t id = m_id;
  m_id = -1;  // first: the drive's own end calls back in
  if (m_port.escaping != nullptr) m_port.escaping(false);
  if (m_hub != nullptr) {
    if (m_hub->leaseId() == id) m_hub->endLease();
    if (e.tell) m_out.to(m_hub->server(), core::jsonSkillEnd(m_out.buf(), m_out.cap(), id, e.why));
  }
  if (m_port.end_drive != nullptr) m_port.end_drive(e.motion, now);
}

}  // namespace app
}  // namespace cq
