// Plan N2 Tasks 3-4: source → checked tree → instructions → Vm, as a trace of effects (LLD §7-§8, grammar.md §8).
#include <stdio.h>
#include <string.h>
#include <unity.h>

#include "logo/checker.h"
#include "logo/compiler.h"
#include "logo/lexer.h"
#include "logo/parser.h"
#include "logo/vm.h"

using namespace cq::logo;

namespace {
TokenList g_t;
Diagnostics g_d;
Node g_nodes[4096];
Program g_prog;
Vm g_vm;
char g_trace[2048];
VmStatus g_end;
int g_effects;

void record(const Effect& e) {
  if (e.kind == EffectKind::kTick) return;
  char one[128], v[96];
  snprintf(one, sizeof one, "%s%s", g_trace[0] != '\0' ? " | " : "", effectWord(e.kind, e.sub));
  for (uint8_t i = 0; i < e.n; ++i) {
    valueText(g_prog, e.args[i], true, v, sizeof v);
    strncat(one, " ", sizeof one - strlen(one) - 1);
    strncat(one, v, sizeof one - strlen(one) - 1);
  }
  strncat(g_trace, one, sizeof g_trace - strlen(g_trace) - 1);
  ++g_effects;
}

// The host's side of an effect: FORWARD brings the wall 10 cm closer; each WAIT UNTIL tick lets 20 s pass.
void host(const Effect& e, Sensors& s, int& ticks) {
  if (e.kind == EffectKind::kForward) s.distance_milli -= 10000;
  if (e.kind == EffectKind::kAsk || e.kind == EffectKind::kSkill) g_vm.resume(Value{VTag::kBool, 1});
  if (e.kind == EffectKind::kTick) {
    s.timer_milli += 20000;
    ++ticks;
  }
}

// False when the program was refused before running (Diagnostics has why).
bool run(const char* src, int32_t distance_cm = 999, bool stepping = false, bool ai = false) {
  static NodePool pool(g_nodes, 4096);
  static Parser p(pool, g_d);
  g_d.clear();
  pool.reset();
  g_trace[0] = '\0';
  g_effects = 0;
  lex(src, static_cast<uint16_t>(strlen(src)), g_t, g_d);
  Node* prog = p.parse(src, g_t);
  Checker k(p, src, g_t, g_d);
  Caps caps;
  caps.ai = ai;
  const CheckResult r = k.check(prog, caps);
  if (!r.ok || !Compiler(p, src, g_t, g_d).compile(prog, r.handles_obstacles, g_prog)) return false;
  g_vm.load(g_prog, 1);
  g_vm.setStepping(stepping);
  Sensors s;
  s.distance_milli = distance_cm * 1000;
  int ticks = 0;
  for (int guard = 0; guard < 200000; ++guard) {
    g_end = g_vm.run(500, s);
    if (g_end == VmStatus::kEffect) {
      record(g_vm.effect());
      host(g_vm.effect(), s, ticks);
    }
    if (g_end != VmStatus::kEffect && g_end != VmStatus::kYield && g_end != VmStatus::kLine) break;
  }
  return true;
}
uint16_t firstCode() { return g_d.first() != nullptr ? g_d.first()->code : 0; }
}  // namespace

void setUp() {}
void tearDown() {}

// ---------------------------------------------------------------- Task 3: values and effects

void test_effects_in_order_with_their_values() {
  TEST_ASSERT_TRUE(run("FD 50 RT 90 LED GREEN SAY [ well done ] SOUND HORN PLAY [ C4 2 ] BEEP"));
  TEST_ASSERT_EQUAL_STRING("FORWARD 50 | RIGHT 90 | LED GREEN | SAY [well done] | SOUND HORN | PLAY [C4 2] | BEEP",
                           g_trace);
  TEST_ASSERT_EQUAL(VmStatus::kHalt, g_end);
}

void test_precedence_and_negatives() {
  TEST_ASSERT_TRUE(run("FD 2 + 3 * 4 FD (2 + 3) * 4 FD -5 + 10 FD 10 - 2 - 3 FD 7 / 2"));
  TEST_ASSERT_EQUAL_STRING("FORWARD 14 | FORWARD 20 | FORWARD 5 | FORWARD 5 | FORWARD 3.5", g_trace);
}

void test_words_lists_presets_and_inputs() {
  TEST_ASSERT_TRUE(run("SAY \"Done! LOOK [ 30 -10 ] ARC LEFT 90 50 LED [ 255 128 0 ]"));
  TEST_ASSERT_EQUAL_STRING("SAY Done! | LOOK [30 -10] | ARC LEFT 90 50 | LED [255 128 0]", g_trace);
}

void test_sensors_and_reporters() {
  TEST_ASSERT_TRUE(run("FD DISTANCE / 2 FD ABS -3 FD ROUND 2.5 FD REMAINDER 7 3 FD REPCOUNT + 1", 30));
  TEST_ASSERT_EQUAL_STRING("FORWARD 15 | FORWARD 3 | FORWARD 3 | FORWARD 1 | FORWARD 1", g_trace);
}

void test_run_time_error_has_its_line() {
  TEST_ASSERT_TRUE(run("FD 10\nFD 5 / 0"));
  TEST_ASSERT_EQUAL_STRING("FORWARD 10", g_trace);
  TEST_ASSERT_EQUAL(VmStatus::kError, g_end);
  TEST_ASSERT_EQUAL(7013, g_vm.error().code);
  TEST_ASSERT_EQUAL(2, g_vm.error().line);
}

void test_comparisons_give_true_or_false() {
  TEST_ASSERT_TRUE(run("SAY (\"cat = \"CAT) SAY (NOT (1 = 2) AND 3 >= 3) SAY (1 > 2 OR FALSE)"));
  TEST_ASSERT_EQUAL_STRING("SAY TRUE | SAY TRUE | SAY FALSE", g_trace);
}

void test_a_program_too_big_to_compile_is_7010() {
  static char src[6000];
  src[0] = '\0';
  for (int i = 0; i < 1100; ++i) strcat(src, "BEEP ");
  TEST_ASSERT_FALSE(run(src));
  TEST_ASSERT_EQUAL(7010, firstCode());
  TEST_ASSERT_NOT_NULL(strstr(g_d.first()->msg, "too many steps"));
}

void test_your_word_without_loops() {
  TEST_ASSERT_TRUE(run("TO STEP :d FD :d RT 90 END\nSTEP 10 STEP 5 * 4"));
  TEST_ASSERT_EQUAL_STRING("FORWARD 10 | RIGHT 90 | FORWARD 20 | RIGHT 90", g_trace);
}

void test_deep_calls_end_with_7011() {
  TEST_ASSERT_TRUE(run("TO D :n FD 1 D :n + 1 BEEP END D 0"));
  TEST_ASSERT_EQUAL(VmStatus::kError, g_end);
  TEST_ASSERT_EQUAL(7011, g_vm.error().code);
  TEST_ASSERT_EQUAL(100, g_effects);
}

void test_step_mode_stops_at_each_line() {
  TEST_ASSERT_TRUE(run("FD 1\nRT 2\n\nBEEP", 999, true));
  TEST_ASSERT_EQUAL_STRING("FORWARD 1 | RIGHT 2 | BEEP", g_trace);
  TEST_ASSERT_EQUAL(4, g_vm.line());
}

// ---------------------------------------------------------------- Task 4: control flow and your words

void test_repeat_and_repcount() {
  TEST_ASSERT_TRUE(run("REPEAT 3 [ FD REPCOUNT * 10 ] REPEAT 0 [ BEEP ] REPEAT 2 [ REPEAT 2 [ FD REPCOUNT ] ]"));
  TEST_ASSERT_EQUAL_STRING("FORWARD 10 | FORWARD 20 | FORWARD 30 | FORWARD 1 | FORWARD 2 | FORWARD 1 | FORWARD 2",
                           g_trace);
}

void test_if_ifelse_while() {
  TEST_ASSERT_TRUE(run("IFELSE 1 < 2 [ FD 1 ] [ FD 2 ] IF 2 < 1 [ FD 3 ] WHILE DISTANCE > 10 [ FD 10 ] BEEP", 45));  // FD 1 also comes 10 cm closer
  TEST_ASSERT_EQUAL_STRING("FORWARD 1 | FORWARD 10 | FORWARD 10 | FORWARD 10 | BEEP", g_trace);
}

void test_wait_until_goes_on_after_its_limit() {
  TEST_ASSERT_TRUE(run("WAIT UNTIL DISTANCE < 0 FD 1"));
  TEST_ASSERT_EQUAL_STRING("WAIT UNTIL | FORWARD 1", g_trace);
  TEST_ASSERT_EQUAL(VmStatus::kHalt, g_end);
  TEST_ASSERT_TRUE(run("WAIT UNTIL DISTANCE < 50 FD 1", 30));  // already true: no tick
  TEST_ASSERT_EQUAL_STRING("WAIT UNTIL | FORWARD 1", g_trace);
}

void test_forever_ends_only_with_stop() {
  TEST_ASSERT_TRUE(run("FOREVER [ FD 10 IF DISTANCE < 15 [ STOP ] ] BEEP", 40));
  TEST_ASSERT_EQUAL_STRING("FORWARD 10 | FORWARD 10 | FORWARD 10", g_trace);
  TEST_ASSERT_EQUAL(VmStatus::kStop, g_end);
}

void test_your_words_inputs_and_output() {
  TEST_ASSERT_TRUE(run("TO SQUARE :size REPEAT 4 [ FD :size RT 90 ] END\nTO DOUBLE :x OUTPUT :x * 2 END\n"
                       "SQUARE DOUBLE 5"));
  TEST_ASSERT_EQUAL(8, g_effects);
  TEST_ASSERT_EQUAL(0, strncmp(g_trace, "FORWARD 10 | RIGHT 90", 21));
}

void test_tail_calls_run_in_one_frame() {
  TEST_ASSERT_TRUE(run("TO COUNTDOWN :n IFELSE :n = 0 [ BEEP ] [ COUNTDOWN :n - 1 ] END COUNTDOWN 500"));
  TEST_ASSERT_EQUAL_STRING("BEEP", g_trace);
  TEST_ASSERT_TRUE(run("TO PING :n IF :n > 0 [ PONG :n - 1 2 ] END\nTO PONG :n :k IF :n > 0 [ PING :n - 1 ] END\n"
                       "PING 300 BEEP"));
  TEST_ASSERT_EQUAL_STRING("BEEP", g_trace);
  TEST_ASSERT_TRUE(run("TO SUM :n :acc IFELSE :n = 0 [ OUTPUT :acc ] [ OUTPUT SUM :n - 1 :acc + :n ] END\n"
                       "FD (SUM 300 0) / 1000"));
  TEST_ASSERT_EQUAL_STRING("FORWARD 45.15", g_trace);
}

void test_reporter_without_output_and_output_inside_loops() {
  TEST_ASSERT_TRUE(run("TO SIDE IF 1 > 2 [ OUTPUT 5 ] END FD SIDE"));
  TEST_ASSERT_EQUAL(7031, g_vm.error().code);
  TEST_ASSERT_TRUE(run("TO F REPEAT 5 [ OUTPUT REPCOUNT * 100 ] END REPEAT 2 [ FD F + REPCOUNT ]"));
  TEST_ASSERT_EQUAL_STRING("FORWARD 101 | FORWARD 102", g_trace);
}

void test_stop_inside_a_word_ends_the_program() {
  TEST_ASSERT_TRUE(run("TO S STOP END REPEAT 3 [ FD 1 S ] FD 9"));
  TEST_ASSERT_EQUAL_STRING("FORWARD 1", g_trace);
  TEST_ASSERT_EQUAL(VmStatus::kStop, g_end);
}

// Final review C1: a word that gives back a value but ends with a call of a command word is 7031, not a crash
// (the call is not a tail call: TCALL would leave the frame without a value).
void test_reporter_ending_with_a_command_call_is_7031() {
  TEST_ASSERT_TRUE(run("TO Q\nBEEP\nEND\nTO P :n\nIF :n > 0 [ OUTPUT 1 ]\nQ\nEND\nFD P 0"));
  TEST_ASSERT_EQUAL_STRING("BEEP", g_trace);
  TEST_ASSERT_EQUAL(VmStatus::kError, g_end);
  TEST_ASSERT_EQUAL(7031, g_vm.error().code);
  TEST_ASSERT_TRUE(run("TO Q BEEP END\nTO P :n IF :n > 0 [ OUTPUT 1 ] IF :n = 0 [ Q ] END\nFD P 0"));
  TEST_ASSERT_EQUAL(7031, g_vm.error().code);
}

// Plan N3 Task 1: every WAIT UNTIL has its own 60 s - also one inside a word that another WAIT UNTIL's test calls.
void test_wait_until_inside_a_reporter_has_its_own_deadline() {
  TEST_ASSERT_TRUE(run("TO F WAIT UNTIL DISTANCE < 0 OUTPUT FALSE END\nWAIT UNTIL F BEEP"));
  TEST_ASSERT_EQUAL_STRING("WAIT UNTIL | WAIT UNTIL | BEEP", g_trace);
  TEST_ASSERT_EQUAL(VmStatus::kHalt, g_end);
}

// Plan N3 Task 1: 100 calls of a 3-input word reach the 100-calls limit (7011) before the value stack runs out.
void test_deep_calls_with_inputs_are_7011_not_7014() {
  TEST_ASSERT_TRUE(run("TO D :a :b :c D :a :b :c BEEP END D 1 2 3"));
  TEST_ASSERT_EQUAL(7011, g_vm.error().code);
}

// Plan N3 Task 1: a compiled program says so; a failed compile does not.
void test_program_ok_flag() {
  TEST_ASSERT_TRUE(run("FD 10"));
  TEST_ASSERT_TRUE(g_prog.ok);
  static char src[6000];
  src[0] = '\0';
  for (int i = 0; i < 1100; ++i) strcat(src, "BEEP ");
  TEST_ASSERT_FALSE(run(src));
  TEST_ASSERT_FALSE(g_prog.ok);
}

// ---------------------------------------------------------------- Plan N9: LAUNCH (Tank Logo LLD §26.4)

void test_launch_is_an_effect_and_the_main_part_jumps_over_its_block() {
  TEST_ASSERT_TRUE(run("LAUNCH [ BEEP WAIT 1 ]  FD 10"));
  TEST_ASSERT_EQUAL_STRING("LAUNCH | FORWARD 10", g_trace);
  TEST_ASSERT_EQUAL(VmStatus::kHalt, g_end);
}

void test_the_launched_part_runs_its_block_from_its_entry_and_ends() {
  TEST_ASSERT_TRUE(run("LAUNCH [ BEEP WAIT 1 ]  FD 10"));
  g_vm.load(g_prog, 1);
  Sensors s;
  TEST_ASSERT_EQUAL(VmStatus::kEffect, g_vm.run(500, s));
  TEST_ASSERT_EQUAL(EffectKind::kLaunch, g_vm.effect().kind);
  const uint16_t entry = g_vm.effect().entry;
  Vm part;
  part.load(g_prog, 1, entry);
  g_trace[0] = '\0';
  VmStatus st = VmStatus::kYield;
  for (int guard = 0; guard < 100 && st != VmStatus::kHalt; ++guard) {
    st = part.run(500, s);
    if (st == VmStatus::kEffect) record(part.effect());
  }
  TEST_ASSERT_EQUAL_STRING("BEEP | WAIT 1", g_trace);
  TEST_ASSERT_EQUAL(VmStatus::kHalt, st);
}


// Plan N11 Task 3 (Tank Logo LLD §29.6): a question gives a value, RULEOUT / MISSED are commands (nothing pushed),
// LOOKSTILL / CHECK are moves that give a value, LOOKFOR its own effect, ENDED a reporter.
void test_engine_words_compile_to_their_effects() {
  TEST_ASSERT_TRUE(run("LOOKFOR \"ball GOTO [10 20] RULEOUT [1 2] SAY LOOKSTILL 45 1 SAY CHECK \"ball [5 5] SAY POS", 999,
                       false, true));
  TEST_ASSERT_EQUAL_STRING(
      "LOOKFOR ball | GOTO [10 20] | RULEOUT [1 2] | LOOKSTILL 45 1 | SAY TRUE | CHECK ball [5 5] | SAY TRUE | POS | "
      "SAY TRUE",
      g_trace);
  TEST_ASSERT_EQUAL(VmStatus::kHalt, g_end);
  TEST_ASSERT_TRUE(run("MISSED [1 2] SPIN 90 GOTO.NEAR [1 2] 30 GOTO.FOR [1 2] 5 APPROACH \"ball 30 SAY ENDED", 999, false, true));
  TEST_ASSERT_EQUAL_STRING("MISSED [1 2] | SPIN 90 | GOTO.NEAR [1 2] 30 | GOTO.FOR [1 2] 5 | APPROACH ball 30 | SAY ",
                           g_trace);
  TEST_ASSERT_EQUAL(VmStatus::kHalt, g_end);
}

int main(int, char**) {
  UNITY_BEGIN();
  RUN_TEST(test_effects_in_order_with_their_values);
  RUN_TEST(test_precedence_and_negatives);
  RUN_TEST(test_words_lists_presets_and_inputs);
  RUN_TEST(test_sensors_and_reporters);
  RUN_TEST(test_run_time_error_has_its_line);
  RUN_TEST(test_comparisons_give_true_or_false);
  RUN_TEST(test_a_program_too_big_to_compile_is_7010);
  RUN_TEST(test_your_word_without_loops);
  RUN_TEST(test_deep_calls_end_with_7011);
  RUN_TEST(test_step_mode_stops_at_each_line);
  RUN_TEST(test_repeat_and_repcount);
  RUN_TEST(test_if_ifelse_while);
  RUN_TEST(test_wait_until_goes_on_after_its_limit);
  RUN_TEST(test_forever_ends_only_with_stop);
  RUN_TEST(test_your_words_inputs_and_output);
  RUN_TEST(test_tail_calls_run_in_one_frame);
  RUN_TEST(test_reporter_without_output_and_output_inside_loops);
  RUN_TEST(test_stop_inside_a_word_ends_the_program);
  RUN_TEST(test_reporter_ending_with_a_command_call_is_7031);
  RUN_TEST(test_wait_until_inside_a_reporter_has_its_own_deadline);
  RUN_TEST(test_deep_calls_with_inputs_are_7011_not_7014);
  RUN_TEST(test_program_ok_flag);
  RUN_TEST(test_launch_is_an_effect_and_the_main_part_jumps_over_its_block);
  RUN_TEST(test_the_launched_part_runs_its_block_from_its_entry_and_ends);
  RUN_TEST(test_engine_words_compile_to_their_effects);
  return UNITY_END();
}
