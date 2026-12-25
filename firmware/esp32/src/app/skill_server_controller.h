// The skill server's side of the page protocol (bridge LLD R26.2, R27.1, R34.3, R35.3; review S-B2): its hello and
// the /ai pages' hellos, the things list in parts, the answers (a value or a list) and who else hears them, its person
// estimates and its learning flag; each loop the finished things list is committed and a changed AI-feed address
// told to every /ai page. CommandRouter's rows forward here. Link task only.
#pragma once

#include <stddef.h>
#include <stdint.h>

#include "app/logo_controller.h"
#include "app/replies.h"
#include "core/ai_pages.h"
#include "core/skill_hub.h"
#include "core/thing_list.h"
#include "core/ws_codec.h"
#include "generated/bridge_limits.h"

namespace cq {
namespace app {

class SkillServerController {
 public:
  struct GameHooks {  // Plan G1 (bridge LLD R34): the engine's answers and person estimates reach game mode
    void (*on_answer)(int32_t id, int32_t value, uint32_t now) = nullptr;
    void (*on_person)(const core::PersonEst& e, uint32_t now) = nullptr;  // at receipt (review I6)
    void (*on_page)(int fd) = nullptr;  // an /ai page said hello: the game's state now (G3 final review I1)
  };
  SkillServerController(Replies& out, LogoController& logo) : m_out(out), m_logo(logo) {}
  void setHub(core::SkillHub* hub) { m_hub = hub; }
  void setPages(core::AiPages* pages) { m_pages = pages; }
  void setGameHooks(const GameHooks& g) { m_game = g; }

  // hello from "ai-skills": the one skill server, with the address its socket comes from (never typed) and its page
  // port. False: another fd is the server - nacked BUSY here, no welcome. Anyone else: true.
  bool onHello(int fd, const core::WsCommand& c);
  void onPageHello(int fd, const core::WsCommand& c);  // after the welcome: an "ai-page" hears where the feed is
  // skill_things: one part of the list, parsed from a copy of the message (ThingNames::add copies the text).
  void onThings(int fd, int32_t id, const core::WsCommand& c, const char* text, size_t len);
  // skill_answer: a value (the program, and game mode's back_ok) or a list read from the frame itself (Plan N11).
  void onAnswer(int fd, const core::WsCommand& c, const char* text, size_t len, uint32_t now);
  void onLearning(int fd, bool on);
  void onPerson(int fd, const core::WsCommand& c, uint32_t now);
  // Each link loop: a finished things list made the live one (the lock 2 ms at most), and - Plan Z2b-1 (R27.1) - the
  // feed's address checked, so every way the server's socket ends (a close, a ghost, the 3 s silent rule) reaches
  // the pages as url null.
  void tick(const core::LockPort& things_lock);

 private:
  void sendAiAt(int fd);
  void announce();

  Replies& m_out;
  LogoController& m_logo;
  core::SkillHub* m_hub = nullptr;
  core::AiPages* m_pages = nullptr;
  GameHooks m_game;
  char m_copy[limits::kWsMessageBytes + 1];  // skill_things: parsed in place (one LinkCommand at most)
  core::ThingList m_things;  // ~1.7 KB: a member, never on the link task's stack
};

}  // namespace app
}  // namespace cq
