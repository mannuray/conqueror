// Plan N2 Task 6: the RunController with a fake motion layer - every ending of LLD §9, BLOCKED?, waits, the time
// limit, step mode, HOME, sensors from telemetry, and a second ending ignored.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unity.h>

#include "core/wire_list.h"
#include "logo/checker.h"
#include "logo/compiler.h"
#include "logo/list_pool.h"
#include "logo/lexer.h"
#include "logo/parser.h"
#include "logo/run_controller.h"

using namespace cq::logo;
using cq::core::EndReason;
using cq::core::MotionEvent;
using cq::core::PrimitiveEnd;

namespace {
TokenList g_t;
Diagnostics g_d;
Node g_nodes[4096];
Program g_prog;
Vm g_vm;
Vm g_launched;
RunController g_rc(g_vm, g_launched);
Cell g_cells[4000];
ListPool g_lists(g_cells, 4000);  // Plan N10: lists; a test may hand the runner a smaller pool
RunTelem g_tel;
uint32_t g_now;
char g_trace[2048];
RunOut g_last;
// The fake motion layer: how the n-th motion (1-based) ends; kDone for the others.
uint8_t g_motion;
uint8_t g_odd_motion;
EndReason g_odd_reason;

// checked = false skips the checker (the runner's own guards, LLD §26.4).
bool load(const char* src, bool step = false, bool checked = true) {
  static NodePool pool(g_nodes, 4096);
  static Parser p(pool, g_d);
  g_d.clear();
  pool.reset();
  lex(src, static_cast<uint16_t>(strlen(src)), g_t, g_d);
  Node* prog = p.parse(src, g_t);
  Caps caps;
  caps.ai = true;
  CheckResult r;
  r.ok = true;
  if (checked) r = Checker(p, src, g_t, g_d).check(prog, caps);
  if (!r.ok || !Compiler(p, src, g_t, g_d).compile(prog, r.handles_obstacles, g_prog)) return false;
  g_tel = RunTelem();
  g_now = 1000;
  g_trace[0] = '\0';
  g_motion = 0;
  g_odd_motion = 0;
  RunConfig cfg;
  cfg.step = step;
  g_rc.setPool(&g_lists);
  g_rc.start(g_prog, cfg, g_tel, g_now);
  return true;
}

void note(const RunOut& o) {
  if (!o.act || o.action.kind == ActKind::kUntilStart) return;
  char one[160];
  actionText(o.action, one, sizeof one);
  if (g_trace[0] != '\0') strncat(g_trace, " | ", sizeof g_trace - strlen(g_trace) - 1);
  strncat(g_trace, one, sizeof g_trace - strlen(g_trace) - 1);
}

// A motion the fake layer finishes at once: turns move the yaw, the n-th motion may end oddly.
RunOut finishMotion(const Action& a) {
  if (a.kind == ActKind::kTurn || a.kind == ActKind::kHome || a.kind == ActKind::kPivot || a.kind == ActKind::kArc) {
    g_tel.yaw_cdeg = static_cast<uint16_t>((g_tel.yaw_cdeg + 36000 + a.delta_cdeg % 36000) % 36000);
  }
  PrimitiveEnd e;
  e.reason = ++g_motion == g_odd_motion ? g_odd_reason : EndReason::kDone;
  e.ok = e.reason == EndReason::kDone;
  return g_rc.onPrimitiveEnd(e);
}

// Ticks every 2 ms (jumping over waits) until the program ends or `max_ticks` pass.
void drive(int max_ticks = 400000) {
  for (int i = 0; i < max_ticks; ++i) {
    if (!g_rc.ready() && g_rc.wakeAt() > g_now) g_now = g_rc.wakeAt();
    g_last = g_rc.tick(g_tel, g_now);
    note(g_last);
    if (g_rc.state() == RunState::kMotion) g_last = finishMotion(g_last.action);
    if (g_last.ended || g_rc.state() == RunState::kEnded || g_rc.state() == RunState::kPaused) return;
    g_now += 2;
  }
}
}  // namespace

void setUp() {}
void tearDown() {}

void test_square_finishes() {
  TEST_ASSERT_TRUE(load("REPEAT 2 [ FD 50 RT 90 ]"));
  drive();
  TEST_ASSERT_EQUAL_STRING("FORWARD 50 | RIGHT 90 | FORWARD 50 | RIGHT 90", g_trace);
  TEST_ASSERT_TRUE(g_last.ended);
  TEST_ASSERT_EQUAL(0, g_last.code);
  TEST_ASSERT_EQUAL(RunState::kEnded, g_rc.state());
}

void test_stop_word_ends_as_done() {  // Tank Logo LLD §25.6 (owner 2026-11-06): the STOP key alone is 7040
  TEST_ASSERT_TRUE(load("FD 10\nSTOP\nFD 20"));
  drive();
  TEST_ASSERT_TRUE(g_last.ended);
  TEST_ASSERT_EQUAL(0, g_last.code);
  TEST_ASSERT_EQUAL_STRING("", g_last.msg);
}

void test_cut_short_without_blocked_ends_7024() {
  TEST_ASSERT_TRUE(load("FD 10\nFD 100\nFD 20"));
  g_odd_motion = 2;
  g_odd_reason = EndReason::kBlocked;
  drive();
  TEST_ASSERT_EQUAL_STRING("FORWARD 10 | FORWARD 100", g_trace);
  TEST_ASSERT_EQUAL(7024, g_last.code);
  TEST_ASSERT_EQUAL_STRING("Something is in the way on line 2.", g_last.msg);
}

void test_cut_short_with_blocked_goes_on() {
  TEST_ASSERT_TRUE(load("FD 100 IF BLOCKED? [ SAY [ oops ] BK 10 ] IF BLOCKED? [ BEEP ] FD 20"));
  g_odd_motion = 1;
  g_odd_reason = EndReason::kBlocked;
  drive();
  TEST_ASSERT_EQUAL_STRING("FORWARD 100 | SAY oops | BACK 10 | FORWARD 20", g_trace);  // BK 10 ended normally
  TEST_ASSERT_EQUAL(0, g_last.code);
}

void test_end_reasons_of_a_motion() {
  const EndReason reasons[] = {EndReason::kStalled, EndReason::kEncoderFault, EndReason::kNotOwner, EndReason::kStop,
                               EndReason::kLink};
  const uint16_t codes[] = {7044, 7021, 7045, 7040, 7034};
  for (int i = 0; i < 5; ++i) {
    TEST_ASSERT_TRUE(load("FD 10 FD 20"));
    g_odd_motion = 1;
    g_odd_reason = reasons[i];
    drive();
    TEST_ASSERT_EQUAL(codes[i], g_last.code);
  }
  TEST_ASSERT_TRUE(load("FD 10"));
  g_odd_motion = 1;
  g_odd_reason = EndReason::kEncoderFault;
  drive();
  TEST_ASSERT_EQUAL_STRING("This tank can't measure distance yet (FORWARD needs encoders).", g_last.msg);
}

void test_events_while_waiting_and_a_second_ending_is_ignored() {
  TEST_ASSERT_TRUE(load("WAIT 10 FD 1"));
  g_last = g_rc.tick(g_tel, g_now);
  TEST_ASSERT_EQUAL(RunState::kWaiting, g_rc.state());
  TEST_ASSERT_EQUAL(g_now + 10000, g_rc.wakeAt());
  const RunOut gone = g_rc.onMotionEvent(MotionEvent::kOwnerClosed);
  TEST_ASSERT_TRUE(gone.ended);
  TEST_ASSERT_EQUAL(7046, gone.code);
  TEST_ASSERT_FALSE(g_rc.onMotionEvent(MotionEvent::kStop).ended);
  TEST_ASSERT_FALSE(g_rc.onEvent(RunEvent::kLogoStop).ended);
  TEST_ASSERT_FALSE(g_rc.tick(g_tel, g_now + 20000).act);
}

void test_page_stop_battery_tilt_and_release() {
  const RunEvent ev[] = {RunEvent::kLogoStop, RunEvent::kBatteryLow, RunEvent::kTilt};
  const uint16_t codes[] = {7040, 7042, 7043};
  for (int i = 0; i < 3; ++i) {
    TEST_ASSERT_TRUE(load("FOREVER [ WAIT 1 ]"));
    TEST_ASSERT_EQUAL(codes[i], g_rc.onEvent(ev[i]).code);
  }
  TEST_ASSERT_TRUE(load("FOREVER [ WAIT 1 ]"));
  TEST_ASSERT_EQUAL(7045, g_rc.onMotionEvent(MotionEvent::kRelease).code);
}

void test_time_limit_is_7041() {
  TEST_ASSERT_TRUE(load("FOREVER [ WAIT 60 ]"));
  drive();
  TEST_ASSERT_EQUAL(7041, g_last.code);
  TEST_ASSERT_TRUE(g_now - 1000 >= 300000);
}

void test_empty_forever_never_hangs_a_tick() {
  TEST_ASSERT_TRUE(load("FOREVER [ ]"));
  for (int i = 0; i < 10; ++i) TEST_ASSERT_FALSE(g_rc.tick(g_tel, g_now += 2).ended);
  TEST_ASSERT_EQUAL(RunState::kRunning, g_rc.state());
}

void test_step_mode() {
  TEST_ASSERT_TRUE(load("FD 1\nRT 2", true));
  g_last = g_rc.tick(g_tel, g_now);
  TEST_ASSERT_TRUE(g_last.line);
  TEST_ASSERT_EQUAL(1, g_last.line_no);
  TEST_ASSERT_EQUAL(RunState::kPaused, g_rc.state());
  TEST_ASSERT_FALSE(g_rc.tick(g_tel, g_now += 2).act);  // stays paused
  g_rc.onEvent(RunEvent::kStep);
  drive();
  TEST_ASSERT_EQUAL_STRING("FORWARD 1", g_trace);
  TEST_ASSERT_EQUAL(RunState::kPaused, g_rc.state());
  g_rc.onEvent(RunEvent::kStep);
  drive();
  TEST_ASSERT_EQUAL_STRING("FORWARD 1 | RIGHT 2", g_trace);
}

void test_home_heading_distance_obstacle() {
  g_tel.yaw_cdeg = 0;
  TEST_ASSERT_TRUE(load("RT 90 FD HEADING HOME FD HEADING + 1"));
  drive();
  TEST_ASSERT_EQUAL_STRING("RIGHT 90 | FORWARD 90 | HOME | FORWARD 1", g_trace);
  TEST_ASSERT_TRUE(load("FD DISTANCE IF OBSTACLE? [ BEEP ]"));
  g_tel.distance_mm = 120;
  drive();
  TEST_ASSERT_EQUAL_STRING("FORWARD 12 | BEEP", g_trace);
}

void test_run_time_refusal_ends_with_its_line_and_speed_applies() {
  TEST_ASSERT_TRUE(load("TO F :n FD :n END\nSPEED 60 F 10\nF 600"));
  drive();
  TEST_ASSERT_EQUAL_STRING("SPEED 60 | FORWARD 10", g_trace);
  TEST_ASSERT_EQUAL(7025, g_last.code);
  TEST_ASSERT_EQUAL(1, g_last.end_line);
}

// Ticks until the runner is waiting for the laptop (a question or a skill), or ended.
void until(RunState s) {
  for (int i = 0; i < 1000 && g_rc.state() != s && g_rc.state() != RunState::kEnded; ++i) {
    g_last = g_rc.tick(g_tel, g_now);
    note(g_last);
    g_now += 2;
  }
  TEST_ASSERT_EQUAL(s, g_rc.state());
}

// LLD §24.2: a question waits at most 300 ms; then SEE? is FALSE and HOWFAR is -1.
void test_ask_waits_300_ms_then_false() {
  TEST_ASSERT_TRUE(load("IF SEE? \"ball [ BEEP ]\nSAY HOWFAR \"ball"));
  until(RunState::kAsking);
  const uint32_t asked = g_now - 2;
  g_now = asked + 299;
  g_rc.tick(g_tel, g_now);
  TEST_ASSERT_EQUAL(RunState::kAsking, g_rc.state());  // not yet
  g_now = asked + 300;
  g_last = g_rc.tick(g_tel, g_now);  // FALSE; on to the second question (HOWFAR)
  note(g_last);
  TEST_ASSERT_EQUAL(RunState::kAsking, g_rc.state());
  TEST_ASSERT_EQUAL_STRING("SEE? ball | HOWFAR ball", g_trace);
  g_now += 400;
  drive();
  TEST_ASSERT_EQUAL_STRING("SEE? ball | HOWFAR ball | SAY -1", g_trace);  // no BEEP
  TEST_ASSERT_EQUAL(0, g_last.code);
}

// An answer in time carries its value; STOP ends a question like any other state.
void test_answer_in_time_and_stop_while_asking() {
  TEST_ASSERT_TRUE(load("SAY HOWFAR \"ball"));
  until(RunState::kAsking);
  g_rc.onAskAnswer(87, g_now + 50);
  TEST_ASSERT_EQUAL(RunState::kRunning, g_rc.state());
  drive();
  TEST_ASSERT_EQUAL_STRING("HOWFAR ball | SAY 87", g_trace);
  TEST_ASSERT_TRUE(load("IF SEE? \"ball [ BEEP ]"));
  until(RunState::kAsking);
  const RunOut o = g_rc.onMotionEvent(MotionEvent::kStop);
  TEST_ASSERT_TRUE(o.ended);
  TEST_ASSERT_EQUAL(7040, o.code);
}

// Review Focus 2: an answer after the 300 ms, and an end while no skill runs, change nothing.
void test_late_answer_and_old_end_dropped() {
  TEST_ASSERT_TRUE(load("IF SEE? \"ball [ BEEP ]\nBEEP"));
  until(RunState::kAsking);
  g_now += 300;  // past the deadline, before the runner ticked
  g_rc.onAskAnswer(1, g_now);
  TEST_ASSERT_EQUAL(RunState::kAsking, g_rc.state());  // dropped: the runner still waits to give FALSE
  drive();
  TEST_ASSERT_EQUAL_STRING("SEE? ball | BEEP", g_trace);  // one BEEP: the second line's
  TEST_ASSERT_EQUAL(0, g_last.code);
  // after the end, nothing moves any more
  TEST_ASSERT_FALSE(g_rc.onAskAnswer(1, g_now).ended);
  TEST_ASSERT_FALSE(g_rc.onSkillEnd(SkillEnd::kNotFound, g_now).ended);
  TEST_ASSERT_EQUAL(RunState::kEnded, g_rc.state());

  TEST_ASSERT_TRUE(load("FIND \"ball\nWAIT 1\nBEEP"));
  TEST_ASSERT_FALSE(g_rc.onSkillEnd(SkillEnd::kNotFound, g_now).ended);  // nothing runs yet
  until(RunState::kSkill);
  TEST_ASSERT_FALSE(g_rc.onAskAnswer(1, g_now).ended);  // an answer is not an end
  TEST_ASSERT_EQUAL(RunState::kSkill, g_rc.state());
  TEST_ASSERT_FALSE(g_rc.onSkillEnd(SkillEnd::kDone, g_now).ended);
  const RunOut old = g_rc.onSkillEnd(SkillEnd::kNotFound, g_now);  // the old skill's second end
  TEST_ASSERT_FALSE(old.ended);
  TEST_ASSERT_EQUAL(RunState::kRunning, g_rc.state());
  drive();
  TEST_ASSERT_EQUAL_STRING("FIND ball | WAIT 1 | BEEP", g_trace);
  TEST_ASSERT_EQUAL(0, g_last.code);
}

// A huge HOWFAR answer is clamped (no overflow when it is scaled to 1/1000); an empty thing is not a thing.
void test_huge_answer_clamped_and_empty_thing_refused() {
  TEST_ASSERT_TRUE(load("SAY HOWFAR \"ball"));
  until(RunState::kAsking);
  g_rc.onAskAnswer(2147483647, g_now);
  drive();
  TEST_ASSERT_EQUAL_STRING("HOWFAR ball | SAY 1000000", g_trace);
  TEST_ASSERT_TRUE(load("SAY HOWFAR \"ball"));
  until(RunState::kAsking);
  g_rc.onAskAnswer(-2147483647, g_now);
  drive();
  TEST_ASSERT_EQUAL_STRING("HOWFAR ball | SAY -1000000", g_trace);
  TEST_ASSERT_TRUE(load("FIND \"\n"));
  drive();
  TEST_ASSERT_EQUAL(7012, g_last.code);
  TEST_ASSERT_NOT_NULL_MESSAGE(strstr(g_last.msg, "needs a thing"), g_last.msg);
}

// Review fix: a question loop asks about 10 times a second (LLD §24.1), not as fast as the answers come; a lone
// question is not delayed.
void test_question_loop_asks_at_most_10_per_second() {
  TEST_ASSERT_TRUE(load("WAIT UNTIL SEE? \"ball\nBEEP"));
  int asks = 0;
  const uint32_t t0 = g_now;
  while (g_now - t0 < 1000) {  // a laptop that answers FALSE at once, every 2 ms tick
    const RunOut o = g_rc.tick(g_tel, g_now);
    if (o.act && o.action.kind == ActKind::kAsk) {
      ++asks;
      g_rc.onAskAnswer(0, g_now);
    }
    g_now += 2;
  }
  TEST_ASSERT_LESS_OR_EQUAL(11, asks);
  TEST_ASSERT_GREATER_OR_EQUAL(8, asks);  // and it does keep asking
}

void test_a_lone_question_is_not_delayed() {
  TEST_ASSERT_TRUE(load("WAIT 1\nIF SEE? \"ball [ BEEP ]\nWAIT 1\nIF SEE? \"cup [ BEEP ]"));
  const uint32_t t0 = g_now;
  uint32_t at[2] = {0, 0};
  int asks = 0;
  while (asks < 2 && g_now < t0 + 5000) {  // each WAIT is 1 s: the question after it is far from the last one
    const RunOut o = g_rc.tick(g_tel, g_now);
    if (o.act && o.action.kind == ActKind::kAsk) {
      at[asks++] = g_now;
      g_rc.onAskAnswer(0, g_now);
    }
    g_now += 2;
  }
  TEST_ASSERT_EQUAL(2, asks);
  TEST_ASSERT_LESS_OR_EQUAL(t0 + 1000 + 4, at[0]);
  TEST_ASSERT_LESS_OR_EQUAL(at[0] + 1000 + 4, at[1]);
}

void test_skill_ends_map_to_their_codes() {
  const SkillEnd ends[] = {SkillEnd::kNotFound, SkillEnd::kLost,         SkillEnd::kOutsideArea,
                           SkillEnd::kNoWay,    SkillEnd::kBlocked,      SkillEnd::kUnknownThing,
                           SkillEnd::kStale,    SkillEnd::kRefused};
  const uint16_t codes[] = {7050, 7051, 7054, 7055, 7024, 7053, 7052, 7064};  // kRefused: design-notes §236
  for (int i = 0; i < 8; ++i) {
    TEST_ASSERT_TRUE(load("FIND \"ball"));
    until(RunState::kSkill);
    const RunOut o = g_rc.onSkillEnd(ends[i], g_now);
    TEST_ASSERT_TRUE(o.ended);
    TEST_ASSERT_EQUAL(codes[i], o.code);
  }
  TEST_ASSERT_TRUE(load("FIND \"ball"));
  until(RunState::kSkill);
  const RunOut o = g_rc.onSkillEnd(SkillEnd::kNotFound, g_now);
  TEST_ASSERT_EQUAL_STRING("I couldn't find the ball.", o.msg);
}

// The skill is a motion word: it replaces a GO, and a tank-side end is the move's end (STOP 7040, link 7034).
void test_skill_replaces_go_and_tank_side_ends_apply() {
  TEST_ASSERT_TRUE(load("GO\nFIND \"ball"));
  until(RunState::kSkill);
  TEST_ASSERT_FALSE(g_rc.going());
  TEST_ASSERT_EQUAL(7034, g_rc.onMotionEvent(MotionEvent::kBodyOffline).code);
  TEST_ASSERT_TRUE(load("FIND \"ball"));
  until(RunState::kSkill);
  g_now += 400000;  // the time limit applies in a skill
  TEST_ASSERT_EQUAL(7041, g_rc.tick(g_tel, g_now).code);
}

// Plan N3 Task 1: a program that did not compile completely never starts.
// Tank Logo LLD §22: a GO that is no longer kept alive (the bridge's 300 ms deadman) ends the program 7034.
void test_go_deadman_ends_7034() {
  TEST_ASSERT_TRUE(load("GO\nWAIT 5"));
  RunOut o = g_rc.tick(g_tel, g_now += 2);
  TEST_ASSERT_EQUAL(ActKind::kGo, o.action.kind);
  TEST_ASSERT_TRUE(g_rc.going());
  PrimitiveEnd e;
  e.reason = EndReason::kDeadman;
  o = g_rc.onPrimitiveEnd(e);
  TEST_ASSERT_TRUE(o.ended);
  TEST_ASSERT_EQUAL(7034, o.code);
}

void test_a_failed_compile_never_starts() {
  TEST_ASSERT_TRUE(load("FD 10"));
  g_prog.ok = false;
  TEST_ASSERT_FALSE(g_rc.start(g_prog, RunConfig(), g_tel, g_now));
}

// ---------------------------------------------------------------- Plan N9: LAUNCH (Tank Logo LLD §26)

void test_the_launched_part_may_never_move_the_tank() {  // the checker refuses it first; this is the guard
  TEST_ASSERT_TRUE(load("LAUNCH [ FD 10 ]  WAIT 2", false, false));
  drive();
  TEST_ASSERT_TRUE(g_last.ended);
  TEST_ASSERT_EQUAL(7057, g_last.code);
  TEST_ASSERT_NOT_NULL(strstr(g_last.msg, "FORWARD moves the tank"));
  TEST_ASSERT_NULL(strstr(g_trace, "FORWARD"));
}

void test_the_stop_key_ends_both_parts() {
  TEST_ASSERT_TRUE(load("LAUNCH [ FOREVER [ BEEP WAIT 1 ] ]  WANDER 120"));
  for (int i = 0; i < 50; ++i) {
    note(g_rc.tick(g_tel, g_now));
    g_now += 20;
  }
  TEST_ASSERT_EQUAL(RunState::kSkill, g_rc.state());
  const RunOut o = g_rc.onMotionEvent(MotionEvent::kStop);
  TEST_ASSERT_TRUE(o.ended);
  TEST_ASSERT_EQUAL(7040, o.code);
  TEST_ASSERT_EQUAL(RunState::kEnded, g_rc.state());
  TEST_ASSERT_FALSE(g_rc.ready());
  TEST_ASSERT_EQUAL(0, g_rc.wakeAt());  // the launched part is not left waiting either
  g_now += 5000;
  const RunOut after = g_rc.tick(g_tel, g_now);
  TEST_ASSERT_FALSE(after.act || after.line || after.ended);
}

void test_step_pauses_the_launched_part_too() {
  TEST_ASSERT_TRUE(load("LAUNCH [ FOREVER [ BEEP WAIT 0.1 ] ]\nFD 10\nFD 10", true));
  drive();  // paused at line 1, before LAUNCH runs
  g_rc.onEvent(RunEvent::kStep);
  drive();  // LAUNCH ran; paused at the first FD
  TEST_ASSERT_EQUAL(RunState::kPaused, g_rc.state());
  const size_t before = strlen(g_trace);
  for (int i = 0; i < 100; ++i) {  // 5 s paused: the launched part does nothing
    note(g_rc.tick(g_tel, g_now));
    g_now += 50;
  }
  TEST_ASSERT_EQUAL_STRING("", g_trace + before);
  g_rc.onEvent(RunEvent::kStep);  // going on: the launched part runs again
  for (int i = 0; i < 20; ++i) {
    note(g_rc.tick(g_tel, g_now));
    if (g_rc.state() == RunState::kMotion) note(finishMotion(g_last.action));
    g_now += 50;
  }
  TEST_ASSERT_NOT_NULL(strstr(g_trace + before, "BEEP"));
}

// ---------------------------------------------------------------- Plan N9 final review fixes

void test_output_in_the_launched_part_is_refused_while_running() {  // the checker refuses it first (7059)
  TEST_ASSERT_TRUE(load("TO F LAUNCH [ OUTPUT 1 ] WAIT 1 OUTPUT 2 END\nSAY F\nWAIT 1", false, false));
  drive();
  TEST_ASSERT_TRUE(g_last.ended);
  TEST_ASSERT_EQUAL(7059, g_last.code);
}

void test_the_same_program_twice_takes_the_same_turns() {  // M3: who goes first starts fresh each run
  const char* src = "LAUNCH [ BEEP BEEP BEEP ]  FD 10  FD 10";
  TEST_ASSERT_TRUE(load(src));
  g_rc.tick(g_tel, g_now);  // an odd number of ticks before the next run
  drive();
  char first[256];
  snprintf(first, sizeof first, "%s", g_trace);
  TEST_ASSERT_TRUE(load(src));
  drive();
  TEST_ASSERT_EQUAL_STRING(first, g_trace);
}

void test_the_launched_part_ending_clears_its_line() {  // M5: a line 0 for part 1 when its block ends
  TEST_ASSERT_TRUE(load("LAUNCH [ BEEP ]\nWAIT 1"));
  g_last = RunOut();
  bool cleared = false;
  for (int i = 0; i < 200 && !g_last.ended; ++i) {
    if (!g_rc.ready() && g_rc.wakeAt() > g_now) g_now = g_rc.wakeAt();
    g_last = g_rc.tick(g_tel, g_now);
    if (g_last.line && g_last.part == 1 && g_last.line_no == 0) cleared = true;
    g_now += 2;
  }
  TEST_ASSERT_TRUE(cleared);
}

void test_each_launch_has_its_own_random_numbers() {  // M7
  TEST_ASSERT_TRUE(load("LAUNCH [ SAY RANDOM 1000000 ]\nWAIT 1\nLAUNCH [ SAY RANDOM 1000000 ]\nWAIT 1"));
  drive();
  const char* a = strstr(g_trace, "SAY ");
  TEST_ASSERT_NOT_NULL(a);
  const char* b = strstr(a + 4, "SAY ");
  TEST_ASSERT_NOT_NULL(b);
  TEST_ASSERT_NOT_EQUAL(atoi(a + 4), atoi(b + 4));
}

// Plan N10 Review Focus 1: collections while a FOREACH is mid-way keep its list, its item and the inner MAP's
// result (30 cells in all through a 14-cell pool).
void test_a_collection_inside_foreach_keeps_cursor_and_acc() {
  static Cell small[14];
  static ListPool tiny(small, 14);
  TEST_ASSERT_TRUE(load("FOREACH MAP [ ? * 2 ] [ 1 2 3 4 5 ] [ SAY MAP [ ? + 1 ] LIST ? ? ]"));
  g_rc.setPool(&tiny);
  g_rc.start(g_prog, RunConfig(), g_tel, g_now);
  drive();
  TEST_ASSERT_EQUAL_STRING("SAY 3 3 | SAY 5 5 | SAY 7 7 | SAY 9 9 | SAY 11 11", g_trace);
  TEST_ASSERT_EQUAL(0, g_last.code);
}

// Plan N10: STOP while a FOREACH step moves ends the run (7040) after that move, as in any loop.
void test_stop_during_foreach_ends_7040() {
  TEST_ASSERT_TRUE(load("FOREACH [ 10 20 30 ] [ FD ? ]"));
  until(RunState::kMotion);
  const RunOut o = g_rc.onMotionEvent(MotionEvent::kStop);
  TEST_ASSERT_TRUE(o.ended);
  TEST_ASSERT_EQUAL(7040, o.code);
  TEST_ASSERT_EQUAL_STRING("FORWARD 10", g_trace);
}

// ---- Plan N10 Task 4: the pool under load and across LAUNCH (Review Focus 2-5)
namespace {
void runWith(ListPool& pool, const char* src) {
  TEST_ASSERT_TRUE(load(src));
  g_rc.setPool(&pool);
  g_rc.start(g_prog, RunConfig(), g_tel, g_now);
  drive(4000000);
}
}  // namespace

void test_garbage_every_tick_never_runs_out() {  // Review Focus 3: 2 000 000 cells through 1 000
  static Cell cells[1000];
  static ListPool pool(cells, 1000);
  runWith(pool,
          "TO KEEP :n :xs IF :n = 0 [ OUTPUT :xs ] OUTPUT KEEP :n - 1 MAP [ ? + 1 ] [ 1 2 3 4 5 6 7 8 9 10 ] END\n"
          "SAY COUNT KEEP 100000 [ ]");
  TEST_ASSERT_EQUAL_STRING("SAY 10", g_trace);
  TEST_ASSERT_EQUAL(0, g_last.code);
}

void test_a_live_list_bigger_than_the_pool_ends_7035() {
  static Cell cells[50];
  static ListPool pool(cells, 50);
  runWith(pool, "TO GROW :n :xs IF :n = 0 [ OUTPUT :xs ] OUTPUT GROW :n - 1 FPUT :n :xs END\nSAY COUNT GROW 100 [ ]");
  TEST_ASSERT_TRUE(g_last.ended);
  TEST_ASSERT_EQUAL(7035, g_last.code);
}

// Review 2026-12-25 (bridge-core F3): list words walk their list, and the slice budget now charges for it (one
// unit per kWalkPerStep cells) - a big list can no longer hold the link task for seconds in one tick.
void test_list_walking_is_charged_to_the_slice() {
  TEST_ASSERT_TRUE(load("TO GROW :n :xs IF :n = 0 [ OUTPUT :xs ] OUTPUT GROW :n - 1 FPUT :n :xs END\n"
                        "TO POKE :k :xs IF :k = 0 [ OUTPUT 0 ] IF EMPTY? :xs [ BEEP ] OUTPUT POKE :k - 1 :xs END\n"
                        "SAY POKE 300 GROW 3000 [ ]"));
  uint32_t most = 0;
  for (int i = 0; i < 400000 && g_rc.state() != RunState::kEnded; ++i) {
    const uint32_t before = g_vm.walked();
    g_last = g_rc.tick(g_tel, g_now);
    const uint32_t step = g_vm.walked() - before;
    if (step > most) most = step;
    g_now += 2;
  }
  TEST_ASSERT_EQUAL(0, g_last.code);
  // a slice: 500 units x 32 cells, plus the one list word that crossed the line (at most 3000 cells)
  TEST_ASSERT_LESS_OR_EQUAL_UINT32(500u * Vm::kWalkPerStep + 3001u, most);
}

// Deep review 2026-12-25: comparing two big lists walks both - charged too (= / <>, MEMBER? into nested lists).
void test_comparing_big_lists_is_charged_to_the_slice() {
  // RUNIT's inputs (the two lists) are built before its body, so "SAY 1" marks the start of the comparisons
  TEST_ASSERT_TRUE(load("TO GROW :n :xs IF :n = 0 [ OUTPUT :xs ] OUTPUT GROW :n - 1 FPUT :n :xs END\n"
                        "TO SAME :k :a :b IF :k = 0 [ OUTPUT 0 ] IF :a = :b [ BEEP ] OUTPUT SAME :k - 1 :a :b END\n"
                        "TO RUNIT :a :b SAY 1 SAY SAME 300 :a :b END\n"
                        "RUNIT GROW 1500 [ ] GROW 1500 [ ]"));
  uint32_t most = 0, start = 0;
  bool comparing = false;
  for (int i = 0; i < 400000 && g_rc.state() != RunState::kEnded; ++i) {
    const uint32_t before = g_vm.walked();
    g_last = g_rc.tick(g_tel, g_now);
    note(g_last);
    if (comparing && g_vm.walked() - before > most) most = g_vm.walked() - before;
    if (!comparing && strstr(g_trace, "SAY 1") != nullptr) comparing = true, start = g_vm.walked();
    g_now += 2;
  }
  TEST_ASSERT_EQUAL(0, g_last.code);
  TEST_ASSERT_TRUE(comparing);
  TEST_ASSERT_GREATER_OR_EQUAL_UINT32(300u * 1500u, g_vm.walked() - start);  // every comparison's walk counted
  TEST_ASSERT_LESS_OR_EQUAL_UINT32(500u * Vm::kWalkPerStep + 1501u, most);
}

void test_launch_and_main_keep_their_lists_through_a_collection() {  // Review Focus 2
  static Cell cells[40];
  static ListPool pool(cells, 40);
  runWith(pool,
          "TO HOLDIT :xs WAIT 1 SAY :xs END\n"
          "LAUNCH [ HOLDIT LIST 7 8 ]\n"
          "REPEAT 200 [ IF EMPTY? MAP [ ? + 1 ] [ 1 2 3 4 5 ] [ BEEP ] ]\n"
          "WAIT 2\nSAY LIST 1 2");
  TEST_ASSERT_EQUAL(0, g_last.code);
  TEST_ASSERT_NOT_NULL(strstr(g_trace, "SAY 7 8"));
  TEST_ASSERT_NOT_NULL(strstr(g_trace, "SAY 1 2"));
}

void test_stop_during_map_then_a_new_run_starts_with_an_empty_pool() {  // Review Focus 5
  TEST_ASSERT_TRUE(load("TO SLOW :x WAIT 1 OUTPUT :x END\nSAY MAP \"SLOW LIST 1 2"));
  until(RunState::kWaiting);
  TEST_ASSERT_TRUE(g_lists.freeCells() < g_lists.size());  // the list and MAP's result are in the pool
  const RunOut o = g_rc.onMotionEvent(MotionEvent::kStop);
  TEST_ASSERT_TRUE(o.ended);
  TEST_ASSERT_EQUAL(7040, o.code);
  TEST_ASSERT_TRUE(load("SAY 1"));
  TEST_ASSERT_EQUAL_UINT32(g_lists.size(), g_lists.freeCells());
}

// ---- Plan N11 Task 4 (Tank Logo LLD §29.3-§29.4): list answers in the pool, a map question's 1 s

namespace {
cq::core::WireList wire(const char* list) {
  char json[400];
  snprintf(json, sizeof json, "{\"t\":\"skill_answer\",\"value\":%s}", list);
  cq::core::WireList wl;
  TEST_ASSERT_TRUE(cq::core::parseWireList(json, strlen(json), wl));
  return wl;
}
const char* kEight = "[[1,2],[3,4],[5,6],[7,8],[9,10],[11,12],[13,14],[15,16]]";  // 24 cells
// Until the main part's question goes out (ticks every 2 ms; a question may wait for the 100 ms gap); false when
// the run ended first.
bool untilAsking() {
  for (int i = 0; i < 100000; ++i) {
    g_last = g_rc.tick(g_tel, g_now);
    note(g_last);
    if (g_last.ended) return false;
    if (g_last.act && g_last.action.kind == ActKind::kAsk) return true;
    g_now += 2;
  }
  return false;
}
}  // namespace

// An 8-spot answer while the pool is nearly full of garbage collects first; a pool too small for it ends 7035.
void test_answer_list_built_in_pool() {
  static Cell cells[40];
  static ListPool pool(cells, 40);
  TEST_ASSERT_TRUE(load("SAY COUNT MAP [ ? + 1 ] [ 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 21 22 23 24 25 26 27 "
                        "28 29 30 ]  SAY COUNT MAYBES \"ball  SAY ITEM 8 MAYBES \"ball"));
  g_rc.setPool(&pool);
  g_rc.start(g_prog, RunConfig(), g_tel, g_now);
  TEST_ASSERT_TRUE(untilAsking());
  TEST_ASSERT_TRUE(pool.freeCells() < 24);  // the MAP's 30 cells are garbage, not yet collected
  TEST_ASSERT_FALSE(g_rc.answerList(wire(kEight), g_now).ended);
  TEST_ASSERT_TRUE(untilAsking());
  TEST_ASSERT_FALSE(g_rc.answerList(wire(kEight), g_now).ended);
  drive();
  TEST_ASSERT_EQUAL_STRING("SAY 30 | MAYBES ball | SAY 8 | MAYBES ball | SAY 15 16", g_trace);
  TEST_ASSERT_EQUAL(0, g_last.code);

  static Cell few[20];
  static ListPool small(few, 20);
  TEST_ASSERT_TRUE(load("SAY COUNT MAYBES \"ball"));
  g_rc.setPool(&small);
  g_rc.start(g_prog, RunConfig(), g_tel, g_now);
  TEST_ASSERT_TRUE(untilAsking());
  const RunOut o = g_rc.answerList(wire(kEight), g_now);
  TEST_ASSERT_TRUE(o.ended);
  TEST_ASSERT_EQUAL(7035, o.code);
  g_rc.setPool(&g_lists);
}

// A map question waits 1 s (an answer at 600 ms is taken); no answer in 1 s ends 7052; SEE? keeps its 300 ms.
void test_map_question_waits_one_second() {
  TEST_ASSERT_TRUE(load("SAY FIRST POS"));
  TEST_ASSERT_TRUE(untilAsking());
  g_now += 600;
  g_last = g_rc.tick(g_tel, g_now);
  TEST_ASSERT_FALSE(g_last.ended);
  TEST_ASSERT_FALSE(g_rc.answerList(wire("[30,50]"), g_now).ended);
  drive();
  TEST_ASSERT_EQUAL_STRING("POS | SAY 30", g_trace);
  TEST_ASSERT_EQUAL(0, g_last.code);

  TEST_ASSERT_TRUE(load("SAY POS  BEEP"));
  TEST_ASSERT_TRUE(untilAsking());
  g_now += 1001;
  g_last = g_rc.tick(g_tel, g_now);
  TEST_ASSERT_TRUE(g_last.ended);
  TEST_ASSERT_EQUAL(7052, g_last.code);
  TEST_ASSERT_FALSE(g_rc.answerList(wire("[30,50]"), g_now).ended);  // after the end: nothing

  TEST_ASSERT_TRUE(load("IF FREE? [0 10] [ BEEP ]  BEEP"));
  TEST_ASSERT_TRUE(untilAsking());
  TEST_ASSERT_FALSE(g_rc.answerList(wire("[1,2]"), g_now).ended);  // a list for a yes / no question: not its answer
  TEST_ASSERT_FALSE(g_rc.onAskAnswer(1, g_now + 900).ended);
  drive();
  TEST_ASSERT_EQUAL_STRING("FREE? 0 10 | BEEP | BEEP", g_trace);
}

// LOOKSTILL / CHECK give the engine's value; a blocked or caught one gives FALSE and the program goes on.
void test_value_moves_always_give_a_value() {
  TEST_ASSERT_TRUE(load("IF LOOKSTILL 0 1 [ BEEP ]\nIF BLOCKED? [ SAY ENDED ]\nSAY 5"));
  until(RunState::kSkill);
  TEST_ASSERT_FALSE(g_rc.onSkillEnd(SkillEnd::kBlocked, g_now).ended);
  drive();
  TEST_ASSERT_EQUAL_STRING("LOOKSTILL 0 1000 | SAY  | SAY 5", g_trace);
  TEST_ASSERT_EQUAL(0, g_last.code);
}

int main(int, char**) {
  UNITY_BEGIN();
  RUN_TEST(test_square_finishes);
  RUN_TEST(test_stop_word_ends_as_done);
  RUN_TEST(test_cut_short_without_blocked_ends_7024);
  RUN_TEST(test_cut_short_with_blocked_goes_on);
  RUN_TEST(test_end_reasons_of_a_motion);
  RUN_TEST(test_events_while_waiting_and_a_second_ending_is_ignored);
  RUN_TEST(test_page_stop_battery_tilt_and_release);
  RUN_TEST(test_time_limit_is_7041);
  RUN_TEST(test_empty_forever_never_hangs_a_tick);
  RUN_TEST(test_step_mode);
  RUN_TEST(test_home_heading_distance_obstacle);
  RUN_TEST(test_run_time_refusal_ends_with_its_line_and_speed_applies);
  RUN_TEST(test_a_failed_compile_never_starts);
  RUN_TEST(test_go_deadman_ends_7034);
  RUN_TEST(test_ask_waits_300_ms_then_false);
  RUN_TEST(test_answer_in_time_and_stop_while_asking);
  RUN_TEST(test_late_answer_and_old_end_dropped);
  RUN_TEST(test_huge_answer_clamped_and_empty_thing_refused);
  RUN_TEST(test_question_loop_asks_at_most_10_per_second);
  RUN_TEST(test_a_lone_question_is_not_delayed);
  RUN_TEST(test_skill_ends_map_to_their_codes);
  RUN_TEST(test_skill_replaces_go_and_tank_side_ends_apply);
  RUN_TEST(test_the_launched_part_may_never_move_the_tank);
  RUN_TEST(test_the_stop_key_ends_both_parts);
  RUN_TEST(test_step_pauses_the_launched_part_too);
  RUN_TEST(test_output_in_the_launched_part_is_refused_while_running);
  RUN_TEST(test_the_same_program_twice_takes_the_same_turns);
  RUN_TEST(test_the_launched_part_ending_clears_its_line);
  RUN_TEST(test_each_launch_has_its_own_random_numbers);
  RUN_TEST(test_a_collection_inside_foreach_keeps_cursor_and_acc);
  RUN_TEST(test_stop_during_foreach_ends_7040);
  RUN_TEST(test_garbage_every_tick_never_runs_out);
  RUN_TEST(test_a_live_list_bigger_than_the_pool_ends_7035);
  RUN_TEST(test_list_walking_is_charged_to_the_slice);
  RUN_TEST(test_comparing_big_lists_is_charged_to_the_slice);
  RUN_TEST(test_launch_and_main_keep_their_lists_through_a_collection);
  RUN_TEST(test_stop_during_map_then_a_new_run_starts_with_an_empty_pool);
  RUN_TEST(test_answer_list_built_in_pool);
  RUN_TEST(test_map_question_waits_one_second);
  RUN_TEST(test_value_moves_always_give_a_value);
  return UNITY_END();
}
