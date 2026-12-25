// Game mode joined to the bridge (bridge LLD R34): a game run's start (the seeing-test lock, the measured speed cap)
// and end, the child-play envelope through the Uno's acked queue, the engine's person estimates, caught (every motion
// ends, a beep), held (the run ends 7066, nothing moves until a STOP), back_ok (a backward move in a game asks the
// engine's map first) and the gate every DRIVE asks (BodyLink::setDriveGate): the keep-out, the game's speed cap, and
// a hold longer than kHoldEndMs ends the move "kept away". Link task only; captureless hooks.
#pragma once

#include <stdint.h>

#include "app/replies.h"
#include "core/game_mode.h"
#include "core/motion_service.h"
#include "cq_protocol.h"

namespace cq {
namespace app {

class GameController {
 public:
  // Review S-B1 (design-notes §288): the game's rules and its messages are here; the composition root only wires
  // these to the other controllers.
  struct Hooks {
    bool (*people)() = nullptr;                          // the engine's seeing test passed (SkillHub::people)
    bool (*drive_gated)() = nullptr;  // BodyLink has the gate (hasDriveGate): no gate, no game (7060, F2)
    int (*server)() = nullptr;                           // the skill server's fd, -1 none (SkillHub::server)
    int32_t (*new_id)() = nullptr;                       // a fresh question id (SkillHub::newId)
    uint32_t (*event_seq)() = nullptr;                   // the pages' next event number (TelemetryPublisher)
    uint32_t (*tank_ms)() = nullptr;                     // the Uno's clock for the pages' event
    bool (*queue_envelope)(uint8_t cap, uint8_t accel, uint8_t lock) = nullptr;  // false: the queue is full
    bool (*queue_sound)(uint8_t sound_id) = nullptr;     // through the Uno's acked queue
    void (*skill_kept_away)(uint32_t now) = nullptr;     // a running skill word ends normally (design-notes §240)
    void (*skill_caught)(uint32_t now) = nullptr;        // a running skill ends "caught"
    void (*motion_keep_away)(uint32_t now) = nullptr;    // any other running primitive ends as done
    void (*end_run)(uint16_t code, uint32_t now) = nullptr;  // end the running program with this code
    uint16_t (*roll_cm)() = nullptr;                     // the learned roll-on after a stop (cm)
    uint16_t (*sonar_mm)() = nullptr;                    // the forward sonar now (core::kSonarClearMm: no echo; R34.11)
  };
  static constexpr uint8_t kChildPlay = 1u << static_cast<uint8_t>(proto::EnvelopeFlagBit::kChildPlay);
  // The run's end codes (logo/spec errors, texts in logo/generated/words.h kErrors) - review 2: named, not bare.
  static constexpr uint16_t kErrNoCap = 7060;       // no game speed cap, or its envelope refused while arming
  static constexpr uint16_t kErrNoPeople = 7061;    // no seeing test passed
  static constexpr uint16_t kErrHeld = 7065;        // held: STOP first
  static constexpr uint16_t kErrNoNews = 7066;      // held mid-run: no news of the person
  static constexpr int16_t kBackDefaultCm = 30;       // a backward DRIVE whose length nobody gave
  static constexpr uint32_t kBackAnswerMs = 300;      // as every question (R26.1)
  static constexpr uint32_t kBackYesMs = 3000;        // one yes covers one backward move, at most this long
  static constexpr uint32_t kHoldEndMs = 300;         // a longer hold ends the move (the motion's watches, review I4)
  static constexpr uint32_t kReactionMs = 300;        // the stopping distance's reaction time (review I7)
  static constexpr uint16_t kGameTopCmsX10 = 300;     // a game's top speed, 30 cm/s: every forward move counts at it (R34.18)
  static constexpr uint16_t kGameRollCm = 12;  // the roll after a stop from the game's top speed (floor §265, owner §269 b)

  void setHooks(const Hooks& h) { m_h = h; }
  const Hooks& hooks() const { return m_h; }  // R39.2: the wiring pin test
  void setOut(Replies* out) { m_out = out; }  // the engine's and the pages' messages
  void setCap(uint8_t pct) { m_cap = pct; }
  uint8_t cap() const { return m_cap; }
  // A run starts: 0 to go, 7065 (held: STOP first), 7061 (no seeing test), 7060 (no speed cap, or no drive gate).
  uint16_t onRunStart(bool game, uint32_t now);
  bool ready() const { return m_mode.state() != core::GameState::kArming; }  // false: the program waits
  bool caught() const { return m_mode.caught(); }
  core::GameState state() const { return m_mode.state(); }
  uint16_t caughtCount() const { return m_mode.caughtCount(); }
  uint8_t gameCap() const { return m_mode.state() == core::GameState::kOff ? 0 : m_cap; }  // 0: no game
  void onRunEnd(uint32_t now);
  void onStop(uint32_t now, bool press);  // press: the STOP button (only it releases Held)
  void onEngineGone(uint32_t now) { m_mode.onEngineGone(now); }
  void onBodyOnline(uint32_t now);  // the Uno (re)started: a game arms again; off, the envelope is cleared
  void onCaughtEvent(uint32_t now) { m_mode.onCaughtEvent(now); }  // the Uno's stall: a held track
  // The Uno's stall event (R34, review I3): in a game a held track is caught and the program goes on (true: taken
  // here); no game: false, the caller ends the motion as before.
  bool onStall(uint32_t now);
  // A primitive's end on its way to the program (R34, review I5): in a game a block (the obstacle brake, pushing but
  // not moving) ends the move as kept away - done, not 7024, not caught. Outside a game: unchanged.
  core::PrimitiveEnd filterEnd(const core::PrimitiveEnd& e) const;
  void sendState(int fd);  // an /ai page that (re)connects mid-game sees its moment at once (G3 final review I1)
  int16_t lastDistance() const { return m_mode.lastDistance(); }
  void onPerson(const core::PersonEst& e, uint32_t now);  // at receipt (review I6)
  void onEnvelopeDone(uint8_t status, bool on, uint32_t now);  // the answer to our ENVELOPE (on: the game's)
  void onAnswer(int32_t id, int32_t value, uint32_t now);  // the engine's skill_answer to back_ok
  void escaping(bool on) { m_mode.setEscaping(on); }  // R34.16: an ESCAPE lease starts / ends
  void backing(int16_t cm) { m_back_cm = cm; }             // the next backward move's length (Logo's BACK n)
  void tick(uint32_t now);
  // BodyLink's DriveGateFn: false = send zeros; v / w are clamped to the game's cap.
  static bool gateClamp(void* ctx, int8_t& v, int8_t& w, proto::Source src);
  static bool gate(void* ctx, int8_t v, int8_t w, proto::Source src) { return gateClamp(ctx, v, w, src); }

 private:
  enum class Back : uint8_t { kNone, kAsking, kYes, kNo, kDone };  // kDone: refused and its move already ended
  bool allows(int8_t& v, int8_t& w, proto::Source src);
  bool backAllowed(proto::Source src, uint32_t now);
  void backTimeout(uint32_t now);
  void lapse(uint32_t now);
  void clamp(int8_t& v, int8_t& w) const;
  void hold(bool held, bool moving);
  uint16_t stopCm(int8_t v) const;
  void envelope();
  void transitions(uint32_t now);
  void engine(bool on);
  void caughtNow(uint32_t now);
  void keepAwayNow(uint32_t now);
  int32_t askBack(int16_t cm);
  void sendEvent(int fd);  // -1: every client

  core::GameMode m_mode;
  Hooks m_h;
  Replies* m_out = nullptr;
  uint8_t m_cap = 0;
  uint32_t m_now = 0;
  bool m_keep_away = false;
  bool m_env_due = false, m_env_on = false;
  uint8_t m_env_queued = 0;  // ENVELOPEs queued, not yet answered (review C2: only the last one's ack counts)
  bool m_env_last_on = false;
  bool m_game_on = false;
  bool m_was_arming = false;
  bool m_holding = false;
  uint32_t m_hold_since = 0;
  core::GameState m_last = core::GameState::kOff;
  Back m_back = Back::kNone;
  int32_t m_back_id = -1;
  uint32_t m_back_at = 0;
  int16_t m_back_cm = 0;
};

}  // namespace app
}  // namespace cq
