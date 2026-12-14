#include "core/skill_hub.h"

#include <stdio.h>

namespace cq {
namespace core {

SkillHub::Decision SkillHub::onHello(int fd, const char* peer_ip, uint16_t page_port, uint8_t page_proto, bool people) {
  if (m_server >= 0 && m_server != fd) return Decision::kBusy;
  m_server = fd;
  m_people = people;
  m_page_url[0] = '\0';
  m_page_proto = 0;
  if (peer_ip != nullptr && peer_ip[0] != '\0' && page_port >= 1024) {
    snprintf(m_page_url, sizeof m_page_url, "ws://%s:%u/feed", peer_ip, static_cast<unsigned>(page_port));
    m_page_proto = page_proto;
  }
  return Decision::kOk;
}

bool SkillHub::onPerson(int fd, const PersonEst& e, uint16_t age_ms, uint32_t now) {
  if (fd < 0 || fd != m_server) return false;
  m_person = e;
  m_person.at_ms = now - age_ms;
  m_has_person = true;
  return true;
}

bool SkillHub::takePerson(PersonEst& out) {
  if (!m_has_person) return false;
  out = m_person;
  m_has_person = false;
  return true;
}

void SkillHub::onLearning(int fd, bool on) {
  if (fd >= 0 && fd == m_server) m_learning = on;
}

SkillHub::Decision SkillHub::onThingsPart(int fd, uint8_t part, uint8_t of, const ThingList& t) {
  if (fd != m_server || m_server < 0) return Decision::kNotServer;
  switch (m_things.onPart(part, of, t)) {
    case ThingsStore::Part::kOk: return Decision::kOk;
    case ThingsStore::Part::kReady: return Decision::kReady;
    case ThingsStore::Part::kTooBig: return Decision::kTooBig;
    default: return Decision::kBadPart;
  }
}

int32_t SkillHub::onClose(int fd) {
  if (fd < 0 || fd != m_server) return -1;
  m_server = -1;
  m_things.serverGone();
  m_ask.clear();
  m_page_url[0] = '\0';
  m_page_proto = 0;
  m_learning = false;
  m_people = false;
  m_has_person = false;
  return m_lease.end();
}

int32_t SkillHub::newId() {
  const int32_t id = m_next_id;
  m_next_id = m_next_id >= INT32_MAX ? 1 : m_next_id + 1;
  return id;
}

int32_t SkillHub::ask(logo::AskQ q, const char*, uint32_t now) {
  if (m_server < 0) return -1;
  const int32_t id = newId();
  m_ask.ask(id, logo::isMapAsk(q), now);
  return id;
}

bool SkillHub::answerFor(int fd, int32_t id, uint32_t now) const {
  return fd == m_server && m_ask.answerFor(id, now);
}

bool SkillHub::start(int32_t id, uint32_t now, int32_t* replaced) {
  if (m_server < 0 || id < 0) return false;
  const int32_t old = m_lease.start(id, now);
  if (replaced != nullptr) *replaced = old;
  return true;
}

bool SkillHub::endFor(int fd, int32_t id) const { return holder(fd, id); }

bool SkillHub::leaseOk(int fd, int32_t id, uint32_t now) {
  return fd == m_server && m_server >= 0 && m_lease.drive(id, now);
}

int32_t SkillHub::tick(uint32_t now) {
  m_ask.tick(now);
  return m_lease.tick(now);
}

bool copyForCheck(const SkillHub& hub, logo::ThingNames& dst, const LockPort& lock) {
  dst.clear();
  if (!lock.take(lock.ctx, LockPort::kForever)) return false;  // not taken: nothing copied, nothing given back
  const bool ai = hub.server() >= 0;
  if (ai && !hub.clearPending()) dst.copyFrom(hub.things());  // clearPending: the old server's list is on its way out
  lock.give(lock.ctx);
  return ai;
}

}  // namespace core
}  // namespace cq
