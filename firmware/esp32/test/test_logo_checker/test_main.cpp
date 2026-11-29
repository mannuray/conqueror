// Plan N1 Task 6: scope, needs, level, ranges, OUTPUT, ?, BLOCKED?, tail positions (grammar.md §8, §11).
#include <string.h>
#include <unity.h>

#include "logo/checker.h"
#include "logo/lexer.h"
#include "logo/parser.h"

using namespace cq::logo;

namespace {
TokenList g_t;
Diagnostics g_d;
Node g_nodes[4096];
CheckResult C(const char* s, Caps caps = Caps()) {
  static NodePool pool(g_nodes, 4096);
  static Parser p(pool, g_d);
  g_d.clear();
  pool.reset();
  lex(s, static_cast<uint16_t>(strlen(s)), g_t, g_d);
  Node* prog = p.parse(s, g_t);
  Checker k(p, s, g_t, g_d);
  return k.check(prog, caps);
}
uint16_t first() { return g_d.first() ? g_d.first()->code : 0; }
}  // namespace

void setUp() {}
void tearDown() {}

// Things the AI helper knows: toy (car, racing car), ball.
Caps withThings(ThingNames& t) {
  static const char* const words[] = {"toy", "ball"};
  static const uint8_t n[] = {2, 1};
  static const char* const names[] = {"car", "racing car", nullptr, nullptr, nullptr, nullptr, nullptr, nullptr,
                                      "ball", nullptr,     nullptr, nullptr, nullptr, nullptr, nullptr, nullptr};
  t.set(words, n, names, 2);
  Caps c;
  c.ai = true;
  c.things = &t;
  return c;
}

void test_find_known_name_ok() {
  ThingNames t;
  const Caps c = withThings(t);
  TEST_ASSERT_TRUE(C("FIND \"Car", c).ok);  // loose: case; "racing car" squeezes in ThingNames' own test
  TEST_ASSERT_TRUE(C("FIND \"toy", c).ok);
}

void test_find_unknown_is_7053() {
  ThingNames t;
  const Caps c = withThings(t);
  C("FIND \"dragon", c);
  TEST_ASSERT_EQUAL(7053, first());
  TEST_ASSERT_EQUAL(6, g_d.first()->col);
  TEST_ASSERT_NOT_NULL(strstr(g_d.first()->msg, "dragon"));
}

void test_unknown_long_literal_is_cut_visibly() {
  ThingNames t;
  const Caps c = withThings(t);
  char src[96] = "FIND \"";
  memset(src + 6, 'x', 70);
  src[76] = '\0';
  C(src, c);
  const Diag* d = nullptr;
  for (uint8_t i = 0; i < g_d.count(); ++i) {
    if (g_d.at(i).code == 7053) d = &g_d.at(i);
  }
  TEST_ASSERT_NOT_NULL(d);
  TEST_ASSERT_NOT_NULL(strstr(d->msg, "xxx..."));
}

void test_find_without_server_is_7020() {
  Caps c;
  c.ai = false;
  C("FIND \"dragon", c);
  TEST_ASSERT_EQUAL(7020, first());
  ThingNames t;  // a list without the AI helper: still 7020
  c = withThings(t);
  c.ai = false;
  C("FIND \"dragon", c);
  TEST_ASSERT_EQUAL(7020, first());
}

// Plan Z2b-1 (Tank Logo LLD §24.4): while the AI helper learns a word, every AI word gives 7056 at its call.
void test_learning_gives_7056_for_ai_words() {
  ThingNames t;
  Caps c = withThings(t);
  c.ai_learning = true;
  C("FIND \"ball", c);
  TEST_ASSERT_EQUAL(7056, first());
  C("IF SEE? \"ball [ BEEP ]", c);
  TEST_ASSERT_EQUAL(7056, first());
  TEST_ASSERT_TRUE(C("FORWARD 10", c).ok);  // a word without the AI is not touched
}

void test_no_ai_beats_learning() {
  Caps c;
  c.ai = false;
  c.ai_learning = true;
  C("FIND \"ball", c);
  TEST_ASSERT_EQUAL(7020, first());
}

void test_see_and_howfar_resolve_too() {
  ThingNames t;
  const Caps c = withThings(t);
  TEST_ASSERT_TRUE(C("IF SEE? \"ball [ SAY HOWFAR \"car ]", c).ok);
  C("IF SEE? \"dragon [ BEEP ]", c);
  TEST_ASSERT_EQUAL(7053, first());
  C("SAY HOWFAR \"dragon", c);
  TEST_ASSERT_EQUAL(7053, first());
}

void test_computed_thing_not_checked() {
  ThingNames t;
  Caps c = withThings(t);
  c.version = 2;  // FIRST is a level-3 word, reserved (7030) in v1
  TEST_ASSERT_TRUE(C("FIND FIRST [dragon]", c).ok);
  TEST_ASSERT_TRUE(C("TO FETCH :what FIND :what END FETCH \"dragon", c).ok);  // a procedure's input: the engine checks
}

void test_list_words_check_clean_by_default() {  // Plan N10: v1.1 is the default - no 7030
  TEST_ASSERT_TRUE(C("SAY FIRST [1 2]").ok);
  TEST_ASSERT_TRUE(C("SAY MAP [? * 2] [1 2]").ok);
}

void test_check_scope() {
  C("TO SQUARE :size REPEAT 4 [ FD :sise RT 90 ] END");
  TEST_ASSERT_EQUAL(7009, first());
  TEST_ASSERT_NOT_NULL(strstr(g_d.first()->msg, ":size"));
  C("TO A :x FD :x END\nFD :x");
  TEST_ASSERT_EQUAL(7009, first());
  TEST_ASSERT_EQUAL(2, g_d.first()->line);
}

void test_check_needs_before_level() {
  C("IF SEE? \"ball [ BEEP ]");
  TEST_ASSERT_EQUAL(7020, first());
  Caps v1;
  v1.version = 1;  // the v1 rule is kept for a v1 checker (Plan N10 made v1.1 the default)
  C("FD FIRST [ 10 20 ]", v1);
  TEST_ASSERT_EQUAL(7030, first());
  Caps no_enc;
  no_enc.encoders = false;
  C("FD 50", no_enc);
  TEST_ASSERT_EQUAL(7021, first());
  TEST_ASSERT_TRUE(C("TO D :x OUTPUT :x * 2 END FD D 5").ok);  // OUTPUT is in v1
}

void test_check_ranges_and_arc() {
  C("FD 600");
  TEST_ASSERT_EQUAL(7025, first());
  TEST_ASSERT_NOT_NULL(strstr(g_d.first()->msg, "1 to 500 cm"));
  C("ARC RIGHT 90 20");
  TEST_ASSERT_EQUAL(7022, first());
  TEST_ASSERT_EQUAL(14, g_d.first()->col);
  TEST_ASSERT_TRUE(C("FD 2.5 RT 720").ok);
}

void test_check_output_placeholder_blocked() {
  C("OUTPUT 5");
  TEST_ASSERT_EQUAL(7026, first());
  C("FD ?");
  TEST_ASSERT_EQUAL(7006, first());
  TEST_ASSERT_TRUE(C("FOREVER [ FD 50 IF BLOCKED? [ BK 10 RT 90 ] ]").handles_obstacles);
  TEST_ASSERT_FALSE(C("FD 100").handles_obstacles);
}

void test_check_tail_positions() {
  CheckResult r = C("TO COUNTDOWN :n IFELSE :n = 0 [ BEEP ] [ FD 10 COUNTDOWN :n - 1 ] END COUNTDOWN 500");
  TEST_ASSERT_TRUE(r.ok);
  TEST_ASSERT_TRUE(r.tail_callees == 1);  // proc 0
  r = C("TO A :n REPEAT 2 [ A :n - 1 ] END");
  TEST_ASSERT_TRUE(r.tail_callees == 0);
  r = C("TO PING :n IF :n > 0 [ RT 10 PONG :n - 1 ] END TO PONG :n IF :n > 0 [ LT 10 PING :n - 1 ] END PING 3");
  TEST_ASSERT_TRUE(r.tail_callees == 3);
  r = C("TO Q BEEP END TO P :n IF :n > 0 [ OUTPUT 1 ] Q END FD P 0");
  TEST_ASSERT_TRUE(r.tail_callees == 0);  // final review C1: a value word ending with a command call
  r = C("TO SUM :n :acc IFELSE :n = 0 [ OUTPUT :acc ] [ OUTPUT SUM :n - 1 :acc + :n ] END FD SUM 20 0");
  TEST_ASSERT_TRUE(r.tail_callees == 1);
}

// Final review I1: a long program is checked to its last statement (no silent skip when the walk is wide).
void test_check_long_program_checks_every_statement() {
  static char src[2200];
  src[0] = '\0';
  for (int i = 0; i < 300; ++i) strcat(src, "BEEP\n");
  strcat(src, "FD 50");
  Caps no_enc;
  no_enc.encoders = false;
  TEST_ASSERT_FALSE(C(src, no_enc).ok);
  TEST_ASSERT_EQUAL(7021, first());
  TEST_ASSERT_EQUAL(301, g_d.first()->line);
}

// A tree deeper than the walk stack (a 300-term sum) is refused with 7010, never passed unchecked.
void test_check_too_deep_tree_is_7010() {
  static char src[1400];
  strcpy(src, "FD 1");
  for (int i = 0; i < 300; ++i) strcat(src, " + 1");
  TEST_ASSERT_FALSE(C(src).ok);
  TEST_ASSERT_EQUAL(7010, first());
}

// Plan N2 Task 1: a PLAY list is checked before anything moves.
void test_check_play_notes() {
  TEST_ASSERT_TRUE(C("PLAY [ C4 E4 2 G4 R C#5 0.5 ]").ok);
  C("PLAY [ C4 H4 ]");
  TEST_ASSERT_EQUAL(7029, first());
  TEST_ASSERT_EQUAL(11, g_d.first()->col);
  C("PLAY [ 2 C4 ]");
  TEST_ASSERT_EQUAL(7029, first());  // a length needs a note before it
  C("PLAY [ C4 2 3 ]");
  TEST_ASSERT_EQUAL(7029, first());  // two lengths in a row
  C("PLAY [ C4 0.1 ]");
  TEST_ASSERT_EQUAL(7025, first());
  C("PLAY [ ]");
  TEST_ASSERT_EQUAL(7025, first());
  TEST_ASSERT_NOT_NULL(strstr(g_d.first()->msg, "1 to 64 notes"));
}

// Plan G1 (Tank Logo LLD §27.2): a game word anywhere - the main part, a TO body never called, a LAUNCH part - makes the
// whole program a game run, before its first motion. CAUGHT? is level 2 (the tank checks as v1).
// Plan G3 (Tank Logo LLD §27.2): FACE / ESCAPE / FOLLOW anywhere, SEE? / HOWFAR of a person - a game run; a person
// word is never a thing elsewhere (7053), and a game word's person must be one (7062).
Caps aiCaps() {
  Caps c;
  c.ai = true;
  return c;
}

void test_check_game_flag_from_the_game_words() {
  Caps c = aiCaps();
  TEST_ASSERT_TRUE(C("FACE \"baby", c).game);
  TEST_ASSERT_TRUE(C("TO NEVER ESCAPE \"kid 40 END FD 10", c).game);
  TEST_ASSERT_TRUE(C("LAUNCH [ FOLLOW \"person 5 ] FD 10", c).game);
  TEST_ASSERT_TRUE(C("IF SEE? \"Baby [ BEEP ]", c).game);
  TEST_ASSERT_TRUE(C("SAY HOWFAR \"baby", c).game);
  TEST_ASSERT_FALSE(C("TO LOOKAT :who IF SEE? :who [ BEEP ] END LOOKAT \"baby", c).game);  // computed: run time
}

void test_check_a_person_is_never_a_thing_and_a_thing_never_a_person() {
  Caps c = aiCaps();
  c.things = nullptr;  // no list from the helper yet: still refused, never looked up
  C("FIND \"baby", c);
  TEST_ASSERT_EQUAL(7053, first());
  C("FACE \"toy", c);
  TEST_ASSERT_EQUAL(7062, first());
  TEST_ASSERT_TRUE(C("TO LOOKAT :x FACE :x END LOOKAT \"baby", c).ok);  // computed: checked when run
  ThingNames t;
  C("FIND \"baby", withThings(t));  // with the helper's list too: a person is never a thing
  TEST_ASSERT_EQUAL(7053, first());
}

void test_check_game_flag_from_caught_anywhere() {
  Caps c;
  TEST_ASSERT_TRUE(C("FD 10 IF CAUGHT? [ BEEP ]", c).game);
  TEST_ASSERT_TRUE(C("TO NEVER IF CAUGHT? [ BEEP ] END FD 10", c).game);
  TEST_ASSERT_TRUE(C("LAUNCH [ FOREVER [ IF CAUGHT? [ BEEP ] WAIT 1 ] ] FD 10", c).game);
  TEST_ASSERT_FALSE(C("FD 10 IF BLOCKED? [ BEEP ]", c).game);
  TEST_ASSERT_FALSE(C("FD 10", c).game);
}

int main(int, char**) {
  UNITY_BEGIN();
  RUN_TEST(test_list_words_check_clean_by_default);
  RUN_TEST(test_check_scope);
  RUN_TEST(test_check_needs_before_level);
  RUN_TEST(test_check_ranges_and_arc);
  RUN_TEST(test_check_output_placeholder_blocked);
  RUN_TEST(test_check_tail_positions);
  RUN_TEST(test_check_long_program_checks_every_statement);
  RUN_TEST(test_check_too_deep_tree_is_7010);
  RUN_TEST(test_check_play_notes);
  RUN_TEST(test_find_known_name_ok);
  RUN_TEST(test_find_unknown_is_7053);
  RUN_TEST(test_unknown_long_literal_is_cut_visibly);
  RUN_TEST(test_find_without_server_is_7020);
  RUN_TEST(test_see_and_howfar_resolve_too);
  RUN_TEST(test_learning_gives_7056_for_ai_words);
  RUN_TEST(test_no_ai_beats_learning);
  RUN_TEST(test_computed_thing_not_checked);
  RUN_TEST(test_check_game_flag_from_caught_anywhere);
  RUN_TEST(test_check_game_flag_from_the_game_words);
  RUN_TEST(test_check_a_person_is_never_a_thing_and_a_thing_never_a_person);
  return UNITY_END();
}
