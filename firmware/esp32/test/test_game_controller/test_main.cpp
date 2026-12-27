// GameController (bridge LLD R34): game mode joined to the bridge - the run's start and end, the envelope, the
// engine's person estimates, caught, held, back_ok and the gate every DRIVE asks. Hooks are recorded by fakes.
// Final review fixes: the envelope's ack tied to its own op (C2), estimates at receipt (I6), long holds end the move
// (I4), the game cap on every DRIVE and a stopping distance from the speed (I7), Held refuses a run (I2).
#include <unity.h>

#include <stdlib.h>

#include <string>

#include "app/game_controller.h"
#include "fakes/fake_ports.h"

using cq::app::GameController;
using cq::core::GameState;
using cq::core::PersonEst;
namespace proto = cq::proto;

namespace {
constexpr int kServer = 9;  // the engine's socket
constexpr int kPage = 3;    // an /ai page
struct Rec {
  bool people = true;
  bool gated = true;  // BodyLink has the game's drive gate
  bool engine = true;  // a skill server is connected
  int env_n = 0;
  uint8_t env_cap = 0, env_lock = 0;
  bool queue_full = false;
  int keep_away = 0, caught = 0, motion = 0, beeps = 0;
  uint8_t sound = 0;
  uint16_t ended = 0;
  int asks = 0;
  uint16_t sonar_mm = 65535;
};
Rec rec;
cq::core::WsClients ws;
cq::app::Replies out(ws);

GameController::Hooks hooks() {
  GameController::Hooks h;
  h.people = [] { return rec.people; };
  h.drive_gated = [] { return rec.gated; };
  h.server = [] { return rec.engine ? kServer : -1; };
  h.new_id = [] { return static_cast<int32_t>(40 + ++rec.asks); };
  h.event_seq = [] { return 5u; };
  h.tank_ms = [] { return 1000u; };
  h.queue_envelope = [](uint8_t cap, uint8_t, uint8_t lock) {
    if (rec.queue_full) return false;
    ++rec.env_n;
    rec.env_cap = cap;
    rec.env_lock = lock;
    return true;
  };
  h.queue_sound = [](uint8_t id) {
    ++rec.beeps;
    rec.sound = id;
    return true;
  };
  h.motion_keep_away = [](uint32_t) { ++rec.motion; };
  h.roll_cm = [] { return static_cast<uint16_t>(3); };
  h.sonar_mm = [] { return rec.sonar_mm; };
  return h;
}
cq::app::RunPort runPort() {  // Plan K7: the running program's side, as LogoController does it
  cq::app::RunPort r;
  r.kept_away = [](uint32_t) { ++rec.keep_away; };
  r.caught = [](uint32_t) { ++rec.caught; };
  r.end_run = [](uint16_t code, uint32_t) { rec.ended = code; };
  return r;
}

// What the engine / the pages were sent (the fake port records every reply).
std::string lastWith(int fd, const char* needle) {
  const auto& sent = cq::fakes::world().sent;
  for (auto it = sent.rbegin(); it != sent.rend(); ++it) {
    if (it->fd == fd && it->json.find(needle) != std::string::npos) return it->json;
  }
  return "";
}
int gameOn() {  // the last {"t":"game"} to the engine: 1 / 0, -1 none
  const std::string s = lastWith(kServer, "\"t\":\"game\"");
  return s.empty() ? -1 : (s.find("true") != std::string::npos ? 1 : 0);
}
bool lastEventIs(const char* state) {
  return lastWith(kPage, "\"kind\":\"game\"").find(std::string("\"state\":\"") + state + "\"") != std::string::npos;
}
int16_t askCm() {
  const std::string s = lastWith(kServer, "\"q\":\"back_ok\"");
  const size_t at = s.find("\"cm\":");
  return at == std::string::npos ? -1 : static_cast<int16_t>(atoi(s.c_str() + at + 5));
}
GameController made() {
  GameController g;
  g.setHooks(hooks());
  g.setRunPort(runPort());
  g.setOut(&out);
  return g;
}

void see(GameController& g, uint32_t now, int16_t d, int16_t bearing = 0, bool seen = true) {
  g.onPerson(PersonEst{seen, d, bearing, 0, 200, now}, now);
}

// A game armed and playing at t = 20 ms, a person at 120 cm straight ahead.
GameController playing() {
  GameController g = made();
  g.setCap(75);
  TEST_ASSERT_EQUAL_UINT16(0, g.onRunStart(true, 0));
  g.tick(1);
  g.onEnvelopeDone(0, true, 10);
  see(g, 20, 120);
  g.tick(20);
  return g;
}

bool drive(GameController& g, int8_t v, int8_t w, proto::Source src = proto::Source::kAuto) {
  return GameController::gate(&g, v, w, src);
}
}  // namespace

void setUp() {
  rec = Rec();
  cq::fakes::reset();
  ws = cq::core::WsClients();
  ws.add(kServer, 0);
  ws.add(kPage, 0);
}
void tearDown() {}

void test_refusals() {
  GameController g = made();
  TEST_ASSERT_EQUAL_UINT16(7060, g.onRunStart(true, 0));  // no cap measured
  g.setCap(75);
  rec.people = false;
  TEST_ASSERT_EQUAL_UINT16(7061, g.onRunStart(true, 0));  // no seeing test
  TEST_ASSERT_EQUAL_UINT16(0, g.onRunStart(false, 0));    // not a game: nothing to check
  g.tick(5);
  TEST_ASSERT_EQUAL(0, rec.env_n);
  TEST_ASSERT_EQUAL(-1, gameOn());
}

// Review 2026-12-25 F2: game mode is never on without the drive gate (the keep-out and the cap live there) - a game
// run is refused 7060 and game mode stays off; a non-game run does not need it.
void test_no_drive_gate_refuses_a_game() {
  GameController g = made();
  g.setCap(75);
  rec.gated = false;
  TEST_ASSERT_EQUAL_UINT16(7060, g.onRunStart(true, 0));
  TEST_ASSERT_EQUAL(GameState::kOff, g.state());
  TEST_ASSERT_EQUAL_UINT16(0, g.onRunStart(false, 0));
  GameController::Hooks h = hooks();
  h.drive_gated = nullptr;  // not wired at all
  g.setHooks(h);
  g.setRunPort(runPort());
  TEST_ASSERT_EQUAL_UINT16(7060, g.onRunStart(true, 0));
  TEST_ASSERT_EQUAL(GameState::kOff, g.state());
  g.tick(5);
  TEST_ASSERT_EQUAL(0, rec.env_n);
}

void test_a_game_arms_the_envelope_and_waits_for_its_ack() {
  GameController g = made();
  g.setCap(75);
  g.onRunStart(true, 0);
  TEST_ASSERT_FALSE(g.ready());
  g.tick(1);
  TEST_ASSERT_EQUAL(1, rec.env_n);
  TEST_ASSERT_EQUAL_UINT8(75, rec.env_cap);
  TEST_ASSERT_EQUAL_UINT8(2, rec.env_lock);  // CHILD_PLAY
  TEST_ASSERT_EQUAL(1, gameOn());         // the engine starts its person stream
  g.onEnvelopeDone(0, true, 10);
  TEST_ASSERT_TRUE(g.ready());
}

void test_the_ack_of_a_clearing_envelope_never_arms() {  // C2
  GameController g = made();
  g.setCap(75);
  g.onBodyOnline(0);  // the boot clear is queued ...
  g.tick(1);
  g.onRunStart(true, 2);  // ... and a game arms behind it
  g.tick(3);
  TEST_ASSERT_EQUAL(2, rec.env_n);
  g.onEnvelopeDone(0, false, 10);  // the clear's ack
  TEST_ASSERT_FALSE(g.ready());
  g.onEnvelopeDone(0, true, 20);  // the game's own
  TEST_ASSERT_TRUE(g.ready());
}

void test_an_older_game_envelope_ack_never_arms_a_later_one() {  // C2: on, off, on - only the last on arms
  GameController g = made();
  g.setCap(75);
  g.onRunStart(true, 0);
  g.tick(1);
  g.onRunEnd(2);  // ended before its ack: a clear queued
  g.onRunStart(true, 3);
  g.tick(4);
  TEST_ASSERT_EQUAL(3, rec.env_n);
  g.onEnvelopeDone(0, true, 10);  // the first game's on
  TEST_ASSERT_FALSE(g.ready());
  g.onEnvelopeDone(0, false, 11);  // the clear
  TEST_ASSERT_FALSE(g.ready());
  g.onEnvelopeDone(0, true, 12);  // this game's on
  TEST_ASSERT_TRUE(g.ready());
}

void test_a_refused_game_envelope_ends_the_run_7060() {  // C2
  GameController g = made();
  g.setCap(75);
  g.onRunStart(true, 0);
  g.tick(1);
  g.onEnvelopeDone(3, true, 10);
  g.tick(11);
  TEST_ASSERT_EQUAL_UINT16(7060, rec.ended);
}

void test_a_failed_clear_is_sent_again() {  // final review minor
  GameController g = playing();
  g.onRunEnd(30);
  TEST_ASSERT_EQUAL(2, rec.env_n);
  g.onEnvelopeDone(3, false, 40);
  g.tick(41);
  TEST_ASSERT_EQUAL(3, rec.env_n);
  TEST_ASSERT_EQUAL_UINT8(100, rec.env_cap);
}

void test_a_full_queue_retries_the_envelope() {
  GameController g = made();
  g.setCap(75);
  g.onRunStart(true, 0);
  rec.queue_full = true;
  g.tick(1);
  TEST_ASSERT_EQUAL(0, rec.env_n);
  rec.queue_full = false;
  g.tick(3);
  TEST_ASSERT_EQUAL(1, rec.env_n);
}

void test_no_ack_ends_the_run_7060() {
  GameController g = made();
  g.setCap(75);
  g.onRunStart(true, 0);
  g.tick(1);
  g.tick(cq::core::GameMode::kArmAckMs + 10);
  TEST_ASSERT_EQUAL_UINT16(7060, rec.ended);
}

void test_caught_ends_the_motion_once_and_tells_the_pages() {
  GameController g = playing();
  see(g, 40, 8);  // the absolute level 10 (design-notes §248)
  g.tick(40);
  TEST_ASSERT_EQUAL(1, rec.caught);
  TEST_ASSERT_TRUE(g.caught());
  TEST_ASSERT_TRUE(lastEventIs("caught"));
  TEST_ASSERT_EQUAL_INT16(8, g.lastDistance());
  TEST_ASSERT_EQUAL(1, rec.motion);  // every other primitive ends too ...
  TEST_ASSERT_EQUAL(1, rec.beeps);   // ... and one beep
  TEST_ASSERT_EQUAL_UINT8(static_cast<uint8_t>(proto::SoundId::kBlip), rec.sound);
  see(g, 60, 8);
  g.tick(60);
  TEST_ASSERT_EQUAL(1, rec.caught);  // once
}

void test_an_estimate_counts_at_once() {  // I6: a DRIVE right after an estimate is gated against it
  GameController g = playing();
  TEST_ASSERT_TRUE(drive(g, 30, 0));
  see(g, 30, 20);  // before the next tick: 20 - 6 - 5 = 9, inside 10
  TEST_ASSERT_FALSE(drive(g, 30, 0));
}

void test_the_engine_gone_holds_and_ends_the_run_7066() {  // design-notes §236: held, its own words
  GameController g = playing();
  g.onEngineGone(30);
  g.tick(31);
  TEST_ASSERT_EQUAL_UINT16(7066, rec.ended);
  TEST_ASSERT_TRUE(lastEventIs("held"));
  TEST_ASSERT_FALSE(drive(g, 30, 0, proto::Source::kHuman));  // the stick too: zeros
  g.onRunEnd(40);  // the run ending does not release Held
  TEST_ASSERT_FALSE(drive(g, 30, 0));
  TEST_ASSERT_EQUAL_UINT16(7065, g.onRunStart(false, 45));  // nor a new run (I2): STOP first
  g.onStop(50, true);
  g.tick(51);
  TEST_ASSERT_TRUE(drive(g, 30, 0));
  TEST_ASSERT_EQUAL(0, gameOn());
  TEST_ASSERT_EQUAL_UINT8(100, rec.env_cap);  // the envelope cleared
  TEST_ASSERT_EQUAL_UINT8(0, rec.env_lock);
}

// Stopping distance (review I7; the caught level 10, design-notes §248): the roll at game speed 12 cm (owner §269 b)
// + speed x (0.3 s + the estimate's age); every forward move counts at the game's top speed, 30 cm/s (R34.18, §263).
void test_forward_close_ahead_ends_kept_away() {
  GameController g = playing();
  see(g, 30, 40);
  TEST_ASSERT_TRUE(drive(g, 30, 0));  // stop 12 + 30 x 0.3 = 21; 40 - 21 - 5 = 14 > 10
  g.tick(32);
  TEST_ASSERT_EQUAL(0, rec.keep_away);
  see(g, 40, 20);
  TEST_ASSERT_FALSE(drive(g, 30, 0));  // 20 - 21 - 5 < 0: towards - zeros, and the move ends normally
  g.tick(42);
  TEST_ASSERT_EQUAL(1, rec.keep_away);
  TEST_ASSERT_EQUAL(1, rec.motion);  // the skill word and any other primitive end, done
  TEST_ASSERT_EQUAL(0, rec.beeps);   // kept away is no catch
}

void test_a_long_hold_ends_the_move() {  // I4: the motion's no-progress watch must never see a long hold
  GameController g = playing();
  for (uint32_t t = 40; t <= 340; t += 20) {
    see(g, t, 120, 0, false);  // out of sight
    g.tick(t);
    drive(g, 30, 0);
  }
  TEST_ASSERT_EQUAL(0, rec.keep_away);  // unseen under 1 s: still allowed
  for (uint32_t t = 360; t <= 1400; t += 20) {
    see(g, t, 120, 0, false);
    g.tick(t);
    drive(g, 30, 0);
  }
  TEST_ASSERT_TRUE(rec.keep_away >= 1);  // held from ~1020 ms, ended by ~1320 ms
}

void test_the_game_cap_clamps_every_drive() {  // I7
  GameController g = playing();
  int8_t v = 100, w = 20;
  TEST_ASSERT_TRUE(GameController::gateClamp(&g, v, w, proto::Source::kHuman));
  TEST_ASSERT_EQUAL_INT8(75, v);
  TEST_ASSERT_EQUAL_INT8(15, w);
  GameController off;
  off.setHooks(hooks());
  off.setRunPort(runPort());
  int8_t v2 = 100, w2 = 20;
  TEST_ASSERT_TRUE(GameController::gateClamp(&off, v2, w2, proto::Source::kHuman));
  TEST_ASSERT_EQUAL_INT8(100, v2);  // no game: untouched
}

void test_the_stopping_distance_counts_the_game_top_speed_and_age() {  // I7, R34.18, owner §269 (b)
  GameController g = playing();
  see(g, 30, 40);
  TEST_ASSERT_TRUE(drive(g, 20, 0));  // stop 12 (the game roll) + 30 x 0.3 = 21; 40 - 21 - 5 = 14 > 10
  TEST_ASSERT_TRUE(drive(g, 75, 0));  // the same at any speed
  GameController h = playing();
  h.onPerson(PersonEst{true, 40, 0, 0, 200, 40}, 40);
  TEST_ASSERT_TRUE(drive(h, 75, 0));                    // fresh: 14 > 10
  h.onPerson(PersonEst{true, 40, 0, 0, 200, 40}, 240);  // the same estimate, 200 ms old
  TEST_ASSERT_FALSE(drive(h, 75, 0));                   // stop 12 + 30 x 0.5 = 27: 40 - 27 - 5 = 8
}

void test_stop_cm_counts_the_game_top_speed() {  // R34.18: 45 % does ~25 cm/s (design-notes §233), not 15
  GameController g = playing();
  see(g, 30, 36);
  TEST_ASSERT_FALSE(drive(g, 45, 0));  // stop 12 + 9 = 21: 36 - 21 - 5 = 10, not > 10
}

void test_stop_cm_counts_the_roll_at_game_speed() {  // owner §269 (b): ~12 cm from ~29 cm/s (§265), not the learned 3
  GameController g = playing();
  see(g, 30, 37);
  TEST_ASSERT_TRUE(drive(g, 45, 0));  // 37 - (12 + 9) - 5 = 11 > 10
  GameController h = playing();
  see(h, 30, 36);
  TEST_ASSERT_FALSE(drive(h, 45, 0));  // 36 - 21 - 5 = 10: held (with the learned 3 cm roll: 19, allowed)
}

void test_backing_asks_the_map_first() {
  GameController g = playing();
  g.backing(25);
  TEST_ASSERT_FALSE(drive(g, -30, 0));  // held while asking
  TEST_ASSERT_EQUAL(1, rec.asks);
  TEST_ASSERT_EQUAL_INT16(25, askCm());
  TEST_ASSERT_FALSE(drive(g, -30, 0));
  TEST_ASSERT_EQUAL(1, rec.asks);  // asked once
  g.onAnswer(41, 1, 50);
  TEST_ASSERT_TRUE(drive(g, -30, 0));  // yes: it backs
  TEST_ASSERT_TRUE(drive(g, 0, 0));    // the backward move ended
  TEST_ASSERT_FALSE(drive(g, -30, 0, proto::Source::kHuman));  // the stick backing asks again
  TEST_ASSERT_EQUAL(2, rec.asks);
  TEST_ASSERT_EQUAL_INT16(30, askCm());  // no length given: 30 cm
}

void test_a_skills_backing_is_not_asked() {  // final review minor: the engine checks its own way out
  GameController g = playing();
  TEST_ASSERT_TRUE(drive(g, -30, 0, proto::Source::kAuto));
  TEST_ASSERT_EQUAL(0, rec.asks);
}

void test_a_yes_lasts_3_s() {  // final review minor: one yes is not a licence to back forever
  GameController g = playing();
  TEST_ASSERT_FALSE(drive(g, -30, 0, proto::Source::kHuman));
  g.onAnswer(41, 1, 30);
  TEST_ASSERT_TRUE(drive(g, -30, 0, proto::Source::kHuman));
  for (uint32_t t = 40; t <= 3100; t += 100) {
    see(g, t, 120);
    g.tick(t);
  }
  TEST_ASSERT_FALSE(drive(g, -30, 0, proto::Source::kHuman));  // asks again
  TEST_ASSERT_EQUAL(2, rec.asks);
}

void test_backing_refused_or_unanswered_is_kept_away() {
  GameController g = playing();
  g.backing(20);
  TEST_ASSERT_FALSE(drive(g, -30, 0));
  g.onAnswer(41, 0, 50);  // no
  TEST_ASSERT_FALSE(drive(g, -30, 0));
  g.tick(52);
  TEST_ASSERT_EQUAL(1, rec.keep_away);
  GameController h = playing();
  rec.keep_away = 0;
  h.backing(20);
  TEST_ASSERT_FALSE(drive(h, -30, 0));
  see(h, 390, 120);
  h.tick(400);  // no answer within 300 ms
  TEST_ASSERT_FALSE(drive(h, -30, 0));
  h.tick(402);
  TEST_ASSERT_EQUAL(1, rec.keep_away);
}

void test_an_old_answer_is_ignored() {
  GameController g = playing();
  g.backing(20);
  TEST_ASSERT_FALSE(drive(g, -30, 0));
  g.onAnswer(7, 1, 50);  // not this question's id
  TEST_ASSERT_FALSE(drive(g, -30, 0));
}

void test_body_online_rearms_a_game_or_clears_when_off() {
  GameController off;
  off.setHooks(hooks());
  off.setRunPort(runPort());
  off.onBodyOnline(5);
  off.tick(6);
  TEST_ASSERT_EQUAL(1, rec.env_n);  // the boot / reboot clear
  TEST_ASSERT_EQUAL_UINT8(100, rec.env_cap);
  rec = Rec();
  GameController g = playing();
  rec.env_n = 0;
  g.onBodyOnline(4000);  // C1: a restart long after the start gets a fresh arming window
  TEST_ASSERT_FALSE(g.ready());
  g.tick(4001);
  TEST_ASSERT_EQUAL(1, rec.env_n);
  TEST_ASSERT_EQUAL_UINT8(75, rec.env_cap);
  g.tick(4600);
  TEST_ASSERT_EQUAL_UINT16(0, rec.ended);
  g.onEnvelopeDone(0, true, 4700);
  TEST_ASSERT_TRUE(g.ready());
}

void test_a_non_game_never_gates() {
  GameController g = made();
  g.setCap(75);
  g.onRunStart(false, 0);
  g.tick(1);
  TEST_ASSERT_TRUE(drive(g, 30, 0));
  TEST_ASSERT_TRUE(drive(g, -30, 0, proto::Source::kHuman));
  TEST_ASSERT_EQUAL(0, rec.asks);
}

void test_the_sonar_ahead_catches_when_the_camera_reads_far() {  // R34.11, design-notes §235
  GameController g = playing();
  rec.sonar_mm = 290;  // the body at 29 cm: the hands ~9 cm, inside the absolute level
  see(g, 30, 60);      // the camera boxed only the body (31 cm farther: agrees, §246)
  g.tick(30);
  TEST_ASSERT_TRUE(g.caught());
  TEST_ASSERT_EQUAL_INT(1, rec.caught);
}

void test_the_sonar_aside_does_not_catch() {
  GameController g = playing();
  rec.sonar_mm = 480;  // a chair ahead, the person 40 deg aside
  see(g, 30, 60, 40);
  g.tick(30);
  TEST_ASSERT_FALSE(g.caught());
}

// Review S-B1: moved from the composition root (link_task) - the rules now live and are tested here.
void test_in_a_game_a_blocked_move_ends_done() {  // R34 review I5
  cq::core::PrimitiveEnd e;
  e.reason = cq::core::EndReason::kBlocked;
  e.ok = false;
  GameController off = made();
  TEST_ASSERT_EQUAL(static_cast<int>(cq::core::EndReason::kBlocked), static_cast<int>(off.filterEnd(e).reason));
  TEST_ASSERT_FALSE(off.filterEnd(e).ok);
  GameController g = playing();
  TEST_ASSERT_EQUAL(static_cast<int>(cq::core::EndReason::kDone), static_cast<int>(g.filterEnd(e).reason));
  TEST_ASSERT_TRUE(g.filterEnd(e).ok);
  e.reason = cq::core::EndReason::kStop;  // anything else passes as it is
  TEST_ASSERT_EQUAL(static_cast<int>(cq::core::EndReason::kStop), static_cast<int>(g.filterEnd(e).reason));
}

void test_a_stall_in_a_game_is_caught_outside_it_is_not_ours() {  // R34 review I3
  GameController off = made();
  TEST_ASSERT_FALSE(off.onStall(5));
  GameController g = playing();
  TEST_ASSERT_TRUE(g.onStall(30));
  g.tick(31);
  TEST_ASSERT_TRUE(g.caught());
  TEST_ASSERT_EQUAL(1, rec.caught);
  TEST_ASSERT_EQUAL(1, rec.beeps);
}

void test_back_ok_needs_an_engine_and_goes_to_it() {
  GameController g = playing();
  rec.engine = false;
  g.backing(25);
  TEST_ASSERT_FALSE(drive(g, -30, 0));  // no engine: refused at once (kept away), nothing asked
  TEST_ASSERT_EQUAL(0, rec.asks);
  TEST_ASSERT_EQUAL_STRING("", lastWith(kServer, "back_ok").c_str());
  rec.engine = true;
  GameController h = playing();
  h.backing(25);
  drive(h, -30, 0);
  TEST_ASSERT_EQUAL_STRING("{\"t\":\"skill_ask\",\"id\":41,\"q\":\"back_ok\",\"cm\":25}",
                           lastWith(kServer, "back_ok").c_str());
}

void test_a_page_that_says_hello_hears_the_state() {  // G3 final review I1
  GameController g = playing();
  cq::fakes::reset();
  g.sendState(kPage);
  TEST_ASSERT_EQUAL_STRING(
      "{\"t\":\"ev\",\"seq\":5,\"tank_ms\":1000,\"kind\":\"game\",\"state\":\"playing\",\"caught\":0}",
      cq::fakes::lastTo(kPage).c_str());
  TEST_ASSERT_EQUAL_STRING("", cq::fakes::lastTo(kServer).c_str());
}

int main(int, char**) {
  UNITY_BEGIN();
  RUN_TEST(test_refusals);
  RUN_TEST(test_no_drive_gate_refuses_a_game);
  RUN_TEST(test_a_game_arms_the_envelope_and_waits_for_its_ack);
  RUN_TEST(test_the_ack_of_a_clearing_envelope_never_arms);
  RUN_TEST(test_an_older_game_envelope_ack_never_arms_a_later_one);
  RUN_TEST(test_a_refused_game_envelope_ends_the_run_7060);
  RUN_TEST(test_a_failed_clear_is_sent_again);
  RUN_TEST(test_a_full_queue_retries_the_envelope);
  RUN_TEST(test_no_ack_ends_the_run_7060);
  RUN_TEST(test_caught_ends_the_motion_once_and_tells_the_pages);
  RUN_TEST(test_an_estimate_counts_at_once);
  RUN_TEST(test_the_engine_gone_holds_and_ends_the_run_7066);
  RUN_TEST(test_forward_close_ahead_ends_kept_away);
  RUN_TEST(test_a_long_hold_ends_the_move);
  RUN_TEST(test_the_game_cap_clamps_every_drive);
  RUN_TEST(test_the_stopping_distance_counts_the_game_top_speed_and_age);
  RUN_TEST(test_stop_cm_counts_the_game_top_speed);
  RUN_TEST(test_stop_cm_counts_the_roll_at_game_speed);
  RUN_TEST(test_backing_asks_the_map_first);
  RUN_TEST(test_a_skills_backing_is_not_asked);
  RUN_TEST(test_a_yes_lasts_3_s);
  RUN_TEST(test_backing_refused_or_unanswered_is_kept_away);
  RUN_TEST(test_an_old_answer_is_ignored);
  RUN_TEST(test_body_online_rearms_a_game_or_clears_when_off);
  RUN_TEST(test_a_non_game_never_gates);
  RUN_TEST(test_the_sonar_ahead_catches_when_the_camera_reads_far);
  RUN_TEST(test_the_sonar_aside_does_not_catch);
  RUN_TEST(test_in_a_game_a_blocked_move_ends_done);
  RUN_TEST(test_a_stall_in_a_game_is_caught_outside_it_is_not_ours);
  RUN_TEST(test_back_ok_needs_an_engine_and_goes_to_it);
  RUN_TEST(test_a_page_that_says_hello_hears_the_state);
  return UNITY_END();
}
