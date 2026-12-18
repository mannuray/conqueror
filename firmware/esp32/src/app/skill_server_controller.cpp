#include "app/skill_server_controller.h"

#include <string.h>

#include "core/wire_list.h"
#include "ports/client_out.h"

namespace cq {
namespace app {

bool SkillServerController::onHello(int fd, const core::WsCommand& c) {
  if (m_hub == nullptr || strcmp(c.client, "ai-skills") != 0) return true;
  char ip[16] = "";
  if (!ports::clientPeerIp(fd, ip, sizeof ip)) ip[0] = '\0';
  if (m_hub->onHello(fd, ip, c.page_port, c.page_proto, c.people) != core::SkillHub::Decision::kBusy) return true;
  m_out.nack(fd, c.has_id ? c.id : -1, core::BridgeReason::kBusy);
  return false;
}

void SkillServerController::onPageHello(int fd, const core::WsCommand& c) {
  if (!core::AiPages::wantsAiAt(c.client)) return;
  if (m_pages != nullptr && m_pages->onHello(fd)) sendAiAt(fd);
  if (strcmp(c.client, "ai-page") == 0 && m_game.on_page != nullptr) m_game.on_page(fd);  // game events: /ai only
}

void SkillServerController::sendAiAt(int fd) {
  const char* url = m_hub != nullptr ? m_hub->pageUrl() : "";
  const uint8_t proto = m_hub != nullptr ? m_hub->pageProto() : 0;
  m_out.to(fd, core::AiPages::text(m_out.buf(), m_out.cap(), url, proto));
}

// Bad -> BAD_FIELD, over a bound -> TOO_BIG, not the server -> NOT_OWNER.
void SkillServerController::onThings(int fd, int32_t id, const core::WsCommand& c, const char* text, size_t len) {
  if (m_hub == nullptr || len >= sizeof m_copy) return m_out.nack(fd, id, core::BridgeReason::kTooBig);
  memcpy(m_copy, text, len);
  m_copy[len] = '\0';
  const core::ThingParse p = core::parseThingList(m_copy, len, m_things);
  if (p != core::ThingParse::kOk) {
    return m_out.nack(fd, id, p == core::ThingParse::kTooBig ? core::BridgeReason::kTooBig : core::BridgeReason::kBadField);
  }
  switch (m_hub->onThingsPart(fd, c.part, c.of, m_things)) {
    case core::SkillHub::Decision::kOk: case core::SkillHub::Decision::kReady: return m_out.ack(fd, id);
    case core::SkillHub::Decision::kTooBig: return m_out.nack(fd, id, core::BridgeReason::kTooBig);
    case core::SkillHub::Decision::kNotServer: return m_out.nack(fd, id, core::BridgeReason::kNotOwner);
    default: return m_out.nack(fd, id, core::BridgeReason::kBadField);
  }
}

// A list answer is read into a WireList on this (the link) task's stack; a bad list is nacked BAD_FIELD - the question
// then runs out of time (7052), never half-read (bridge LLD R35.3).
void SkillServerController::onAnswer(int fd, const core::WsCommand& c, const char* text, size_t len, uint32_t now) {
  if (c.value_list) {
    core::WireList wl;
    if (!core::parseWireList(text, len, wl)) return m_out.nack(fd, c.id, core::BridgeReason::kBadField);
    return m_logo.onSkillList(fd, c.id, wl, now);
  }
  m_logo.onSkillAnswer(fd, c.id, c.value, now);
  if (m_game.on_answer != nullptr && m_hub != nullptr && fd == m_hub->server()) m_game.on_answer(c.id, c.value, now);
}

void SkillServerController::onLearning(int fd, bool on) {  // the hub ignores it from anyone but the server
  if (m_hub != nullptr) m_hub->onLearning(fd, on);
}

// R34.3: from the server only; game mode gets it now, not a loop later.
void SkillServerController::onPerson(int fd, const core::WsCommand& c, uint32_t now) {
  core::PersonEst e;
  if (m_hub == nullptr || !m_hub->onPerson(fd, c.person, c.person_age_ms, now) || !m_hub->takePerson(e)) return;
  if (m_game.on_person != nullptr) m_game.on_person(e, now);
}

void SkillServerController::tick(const core::LockPort& things_lock) {
  if (m_hub == nullptr) return;
  if (m_hub->commitPending()) m_hub->tryCommit(things_lock);
  announce();
}

void SkillServerController::announce() {
  if (m_pages == nullptr || !m_pages->changed(m_hub->pageUrl())) return;
  const size_t len = core::AiPages::text(m_out.buf(), m_out.cap(), m_hub->pageUrl(), m_hub->pageProto());
  for (uint8_t i = 0; i < core::AiPages::kMax; ++i) {
    if (m_pages->fdAt(i) >= 0) m_out.to(m_pages->fdAt(i), len);
  }
}

}  // namespace app
}  // namespace cq
