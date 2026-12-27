// cq-logo-run's pieces (bridge LLD R37.2, Plan S1): the JSON-lines link, and the bridge wired as on the tank with
// the laptop's Uno - a program runs, the engine's lease and its deadman, the stop distance, LOOK reaching the sim.
#include <functional>
#include <stdlib.h>
#include <string.h>
#include <unity.h>

#include <string>

#include "fakes/fake_ports.h"
#include "host/host_bridge.h"
#include "host/stdio_link.h"

using namespace cq;

namespace {

constexpr int kEngine = 1;
constexpr int kPage = 2;
uint32_t g_t = 1000;

void step(uint32_t ms) {
  for (uint32_t i = 0; i < ms; i += 2) {
    g_t += 2;
    host::bridgeStep(g_t);
  }
}

bool sent(int fd, const char* needle) {
  for (const auto& m : fakes::world().sent) {
    if (m.fd == fd && m.json.find(needle) != std::string::npos) return true;
  }
  return false;
}

std::string lastTo(int fd, const char* needle) {
  std::string out;
  for (const auto& m : fakes::world().sent) {
    if (m.fd == fd && m.json.find(needle) != std::string::npos) out = m.json;
  }
  return out;
}

int field(const std::string& json, const char* key) {
  const std::string k = std::string("\"") + key + "\":";
  const size_t at = json.find(k);
  return at == std::string::npos ? -9999 : atoi(json.c_str() + at + k.size());
}

void engine() {
  host::bridgeOpen(kEngine, g_t);
  host::bridgeText(kEngine, "{\"t\":\"hello\",\"client\":\"ai-skills\",\"proto\":1,\"people\":false}", g_t);
  host::bridgeText(kEngine,
                   "{\"t\":\"skill_things\",\"part\":1,\"of\":1,\"things\":[{\"word\":\"ball\",\"names\":[\"ball\"]}]}",
                   g_t);
  step(10);
}

void run(const char* src) {
  std::string why;
  const uint32_t prog = host::bridgeCheck(src, why);
  TEST_ASSERT_NOT_EQUAL_MESSAGE(0u, prog, why.c_str());
  host::bridgeText(kPage, "{\"t\":\"logo_run\",\"id\":1,\"prog\":" + std::to_string(prog) + "}", g_t);
}

std::string ended() { return lastTo(kPage, "\"kind\":\"logo_ended\""); }

// The skill the bridge asked the engine to run: its id.
int skillId() { return field(lastTo(kEngine, "\"t\":\"skill_start\""), "id"); }

void drive(int id, int v) {
  host::bridgeText(kEngine,
                   "{\"t\":\"skill_drive\",\"id\":" + std::to_string(id) + ",\"v\":" + std::to_string(v) +
                       ",\"yaw_rate\":0}",
                   g_t);
}

void telem(int dist_mm) {
  host::bridgeBody().onSimTelem("{\"t\":\"sim_telem\",\"yaw_cdeg\":0,\"distance_mm\":" + std::to_string(dist_mm) +
                                ",\"x_mm\":0,\"y_mm\":0}", g_t);
}

// R39.2: every slot of a hook struct (function pointers only) is set.
template <typename T>
int unsetSlots(const T* hooks) {
  using Fn = void (*)();
  static_assert(sizeof(T) % sizeof(Fn) == 0, "a hook struct holds function pointers only");
  int unset = 0;
  for (size_t i = 0; i < sizeof(T) / sizeof(Fn); ++i) {
    Fn f = nullptr;
    memcpy(&f, reinterpret_cast<const unsigned char*>(hooks) + i * sizeof(Fn), sizeof(Fn));
    if (f == nullptr) ++unset;
  }
  return unset;
}

}  // namespace

void setUp() {
  g_t = 1000;
  host::bridgeBegin(100, g_t);
  host::bridgeOpen(kPage, g_t);
  host::bridgeText(kPage, "{\"t\":\"hello\",\"client\":\"logo\",\"proto\":1}", g_t);
  step(200);  // the Uno's hello, the first telemetry
}
void tearDown() {}

void test_stdio_link_round_trip() {
  const std::string line = host::StdioLink::format(1, "a\"b\n\\c");
  const auto f = host::StdioLink::parse(line);
  TEST_ASSERT_TRUE(f.has_value());
  TEST_ASSERT_EQUAL(1, f->fd);
  TEST_ASSERT_EQUAL_STRING("a\"b\n\\c", f->text.c_str());
  TEST_ASSERT_TRUE(host::StdioLink::parse("{\"fd\":1,\"open\":true}")->kind == host::Frame::Kind::kOpen);
  TEST_ASSERT_TRUE(host::StdioLink::parse("{\"fd\":1,\"close\":true}")->kind == host::Frame::Kind::kClose);
  TEST_ASSERT_FALSE(host::StdioLink::parse("not ours").has_value());
}

// Final review I3: the bridge runs FORWARD / RIGHT / GO itself over DRIVE_RATE (the Lite caps), so no TURN / MOVE
// frame ever comes - a motion word must still end the run "not in the sim", never a false stuck track (7044).
void test_a_motion_word_is_not_in_the_sim() {
  for (const char* src : {"FORWARD 20", "RIGHT 90", "GO"}) {
    setUp();
    run(src);
    step(3000);
    TEST_ASSERT_TRUE_MESSAGE(host::bridgeBody().motionWord(), src);
    TEST_ASSERT_TRUE_MESSAGE(ended().find("7044") == std::string::npos, ended().c_str());
  }
}

// Final review I4: the settings and tank-app hooks are wired as on the tank (net/link_task.cpp wireSettingsAndTank),
// so a page's calib / selftest frame gets an answer instead of throwing bad_function_call out of the runner.
void test_calib_and_selftest_are_answered() {
  try {
    host::bridgeText(kPage, "{\"t\":\"calib\",\"id\":5}", g_t);
    host::bridgeText(kPage, "{\"t\":\"calib\",\"id\":6,\"counts_per_m\":7300}", g_t);
    host::bridgeText(kPage, "{\"t\":\"selftest\",\"id\":7}", g_t);
    step(500);
  } catch (const std::bad_function_call&) {
    TEST_FAIL_MESSAGE("a hook is not wired");
  }
  TEST_ASSERT_TRUE(sent(kPage, "\"id\":6"));  // nack (not the driver) - but answered
}

void test_say_1_ends_the_run() {
  run("SAY 1");
  step(5000);  // SAY's pause while the words are read
  TEST_ASSERT_TRUE(sent(kPage, "\"kind\":\"logo_line\""));
  TEST_ASSERT_TRUE_MESSAGE(ended().find("\"reason\":\"finished\"") != std::string::npos, ended().c_str());
  TEST_ASSERT_FALSE(host::bridgeRunning());
}

void test_find_against_a_scripted_engine() {
  engine();
  run("FIND \"ball");
  step(10);
  const int id = skillId();
  TEST_ASSERT_TRUE(id > 0);
  for (int i = 0; i < 10; ++i) {  // a second of driving, one skill_drive every 100 ms
    drive(id, 20);
    step(100);
  }
  TEST_ASSERT_TRUE(host::bridgeRunning());
  host::bridgeText(kEngine, "{\"t\":\"skill_done\",\"id\":" + std::to_string(id) + "}", g_t);
  step(50);
  TEST_ASSERT_TRUE_MESSAGE(ended().find("\"reason\":\"finished\"") != std::string::npos, ended().c_str());
}

// Plan S2 Task 10: the developer switch on - FIND runs from the library: the engine sees its questions and moves
// in the library's order (REMEMBER, LOOKSTILL, WHERE, INAREA?, APPROACH) and the run ends finished.
std::string lastStartOrAsk() {
  std::string out;
  for (const auto& m : fakes::world().sent) {
    if (m.fd == kEngine && (m.json.find("\"t\":\"skill_ask\"") != std::string::npos ||
                            m.json.find("\"t\":\"skill_start\"") != std::string::npos)) {
      out = m.json;
    }
  }
  return out;
}

std::string wordOf(const std::string& json) {
  for (const char* k : {"\"q\":\"", "\"skill\":\""}) {
    const size_t at = json.find(k);
    if (at != std::string::npos) {
      const size_t from = at + strlen(k);
      return json.substr(from, json.find('"', from) - from);
    }
  }
  return "";
}

void reply(const std::string& extra) {
  const int id = field(lastStartOrAsk(), "id");
  const bool ask = lastStartOrAsk().find("skill_ask") != std::string::npos;
  host::bridgeText(kEngine,
                   std::string("{\"t\":\"") + (ask ? "skill_answer" : "skill_done") + "\",\"id\":" +
                       std::to_string(id) + extra + "}",
                   g_t);
  step(150);  // the next question waits for the 100 ms gap
}

void test_find_runs_from_the_library() {
  TEST_ASSERT_TRUE(host::bridgeSetLibrary(true));
  engine();
  run("FIND \"ball");
  step(150);
  std::string order;
  const char* replies[] = {",\"value\":[]", ",\"value\":true", ",\"value\":[20,100]", ",\"value\":true",
                           ",\"ended\":\"done\""};
  for (const char* r : replies) {
    order += wordOf(lastStartOrAsk()) + " ";
    reply(r);
  }
  TEST_ASSERT_EQUAL_STRING("remember lookstill where inarea? approach ", order.c_str());
  TEST_ASSERT_TRUE_MESSAGE(ended().find("\"reason\":\"finished\"") != std::string::npos, ended().c_str());
}

void test_a_silent_engine_ends_the_lease_7052() {
  engine();
  run("FIND \"ball");
  step(10);
  const int id = skillId();
  drive(id, 20);
  step(100);
  step(400);  // no skill_drive for 400 ms: the deadman (300 ms) ends the lease
  TEST_ASSERT_TRUE(sent(kEngine, "\"why\":\"deadman\""));
  TEST_ASSERT_TRUE_MESSAGE(ended().find("\"reason\":7052") != std::string::npos, ended().c_str());
}

void test_stop_distance_ends_the_drive_blocked() {
  engine();
  run("FIND \"ball");
  step(10);
  const int id = skillId();
  drive(id, 20);
  step(100);
  telem(90);  // 9 cm: inside the 10 cm stop distance, going forward
  drive(id, 20);
  step(100);
  TEST_ASSERT_TRUE_MESSAGE(ended().find("\"reason\":7024") != std::string::npos, ended().c_str());
}

// The bridge's turn-rate check (stalled: commanding a turn, measuring < 2 °/s for 1.5 s) reads the Uno's yaw_rate:
// the laptop Uno reports the sim's own turn, so a spin is not a stall (found by the comparison: 7044).
void test_a_spin_is_not_a_stall() {
  engine();
  run("FIND \"ball");
  step(10);
  const int id = skillId();
  for (int i = 0; i < 30; ++i) {  // 3 s at 60 °/s left, the sim's heading following
    host::bridgeText(kEngine,
                     "{\"t\":\"skill_drive\",\"id\":" + std::to_string(id) + ",\"v\":0,\"yaw_rate\":60}", g_t);
    host::bridgeBody().onSimTelem("{\"t\":\"sim_telem\",\"yaw_cdeg\":" + std::to_string(i * 600) +
                                  ",\"distance_mm\":0,\"x_mm\":0,\"y_mm\":0}", g_t);
    step(100);
  }
  TEST_ASSERT_TRUE_MESSAGE(host::bridgeRunning(), ended().c_str());
  TEST_ASSERT_FALSE(sent(kEngine, "\"reason\":\"stalled\""));
}

void test_look_sends_the_camera_to_the_sim() {
  run("LOOK RIGHT");
  step(300);
  float pan = 0, tilt = 0;
  TEST_ASSERT_TRUE(host::bridgeBody().camChanged(pan, tilt));
  TEST_ASSERT_FLOAT_WITHIN(0.1f, 60.0f, pan);  // + right
  TEST_ASSERT_FLOAT_WITHIN(0.1f, 0.0f, tilt);
  TEST_ASSERT_TRUE_MESSAGE(ended().find("\"reason\":\"finished\"") != std::string::npos, ended().c_str());
}

void test_the_body_is_ready_after_the_uno_hello() {
  host::bridgeBegin(100, g_t);
  TEST_ASSERT_FALSE(host::bridgeBodyReady());
  step(100);
  TEST_ASSERT_TRUE(host::bridgeBodyReady());
}

// Plan T1 (AI engine LLD §34.6): `cq-logo-run --check` prints the tank's own check reply - the same JSON as
// POST /logo/check - and says whether it can run.
void test_check_json_is_the_tanks_check_reply() {
  engine();
  bool ok = false;
  std::string json = host::bridgeCheckJson("FORWARD 10", ok);
  TEST_ASSERT_TRUE_MESSAGE(ok, json.c_str());
  TEST_ASSERT_TRUE_MESSAGE(json.find("\"ok\":true") != std::string::npos, json.c_str());
  json = host::bridgeCheckJson("FIND \"ball", ok);  // an engine word, the engine's things in
  TEST_ASSERT_TRUE_MESSAGE(ok, json.c_str());
  json = host::bridgeCheckJson("FROBNICATE 3", ok);
  TEST_ASSERT_FALSE(ok);
  TEST_ASSERT_TRUE_MESSAGE(json.find("\"diags\":[{") != std::string::npos, json.c_str());
  TEST_ASSERT_TRUE_MESSAGE(json.find("\"line\":1") != std::string::npos, json.c_str());
  json = host::bridgeCheckJson("IF FIND? \"ball [FORWARD 10]", ok);  // the library off: 7070
  TEST_ASSERT_FALSE(ok);
  TEST_ASSERT_TRUE_MESSAGE(json.find("7070") != std::string::npos, json.c_str());
}

// R39.2: the wiring the tank shares sets every game hook, every hook the game's safety goes through, and the drive
// gate - a hook can no longer be left unwired on one side.
void test_the_wiring_sets_every_hook_and_the_drive_gate() {
  const host::WiringView w = host::bridgeWiring();
  TEST_ASSERT_EQUAL_MESSAGE(0, unsetSlots(w.game), "GameController hooks");
  TEST_ASSERT_EQUAL_MESSAGE(0, unsetSlots(w.logo), "LogoController hooks");
  TEST_ASSERT_EQUAL_MESSAGE(0, unsetSlots(w.router_game), "CommandRouter game hooks");
  TEST_ASSERT_EQUAL_MESSAGE(0, unsetSlots(w.motion), "MotionController hooks");
  TEST_ASSERT_EQUAL_MESSAGE(0, unsetSlots(w.settings), "SettingsController hooks");
  TEST_ASSERT_EQUAL_MESSAGE(0, unsetSlots(w.events), "UnoEventRouter sinks");
  TEST_ASSERT_TRUE_MESSAGE(w.drive_gate, "the drive gate");
  TEST_ASSERT_EQUAL_MESSAGE(0, unsetSlots(w.lease), "LeasePort (R41)");
  TEST_ASSERT_EQUAL_MESSAGE(0, unsetSlots(w.game_port), "GamePort (R41)");
  TEST_ASSERT_EQUAL_MESSAGE(0, unsetSlots(w.run_port), "RunPort (R41)");
  TEST_ASSERT_EQUAL_MESSAGE(0, unsetSlots(w.wifi), "WifiController hooks (R41)");
  TEST_ASSERT_EQUAL_MESSAGE(0, unsetSlots(w.calibration), "CalibrationController hooks (R41)");
}

int main(int, char**) {
  UNITY_BEGIN();
  RUN_TEST(test_stdio_link_round_trip);
  RUN_TEST(test_say_1_ends_the_run);
  RUN_TEST(test_calib_and_selftest_are_answered);
  RUN_TEST(test_a_motion_word_is_not_in_the_sim);
  RUN_TEST(test_find_against_a_scripted_engine);
  RUN_TEST(test_find_runs_from_the_library);
  RUN_TEST(test_a_silent_engine_ends_the_lease_7052);
  RUN_TEST(test_stop_distance_ends_the_drive_blocked);
  RUN_TEST(test_a_spin_is_not_a_stall);
  RUN_TEST(test_look_sends_the_camera_to_the_sim);
  RUN_TEST(test_the_body_is_ready_after_the_uno_hello);
  RUN_TEST(test_check_json_is_the_tanks_check_reply);
  RUN_TEST(test_the_wiring_sets_every_hook_and_the_drive_gate);
  return UNITY_END();
}
