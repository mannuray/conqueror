// Plan S2 Task 5: the built-in library read in library mode and kept as a LibraryImage (Tank Logo LLD §31.2-§31.3).
#include <stdio.h>
#include <string.h>
#include <unity.h>

#include <initializer_list>
#include <string>
#include <vector>

#include "logo/check_job.h"
#include "logo/generated/library.h"
#include "logo/generated/words.h"
#include "logo/library_image.h"
#include "logo/run_controller.h"
#include "logo/words.h"

using namespace cq::logo;

namespace {
CheckSpace g_s;
LibraryImage g_img;

int16_t word(const char* name) {
  for (uint8_t i = 0; i < gen::kWordCount; ++i) {
    if (strcmp(gen::kWords[i].name, name) == 0) return i;
  }
  return -1;
}

bool build(const char* src) { return g_img.build(src, static_cast<uint16_t>(strlen(src)), g_s); }
}  // namespace

void setUp() {}
void tearDown() {}

void test_the_library_builds_within_its_limits() {
  TEST_ASSERT_TRUE(g_img.build(gen::kLibrarySource, gen::kLibrarySourceLen, g_s));
  TEST_ASSERT_TRUE(g_img.ok);
  printf("library image: code %u consts %u items %u text %u procs %u\n", g_img.n_code, g_img.n_consts,
         g_img.n_items, g_img.n_text, g_img.n_procs);
  TEST_ASSERT_LESS_OR_EQUAL(gen::kLibCode, g_img.n_code);
  TEST_ASSERT_LESS_OR_EQUAL(gen::kLibConsts, g_img.n_consts);
  TEST_ASSERT_LESS_OR_EQUAL(gen::kLibItems, g_img.n_items);
  TEST_ASSERT_LESS_OR_EQUAL(gen::kLibText, g_img.n_text);
  TEST_ASSERT_LESS_OR_EQUAL(gen::kLibProcs, g_img.n_procs);
}

void test_proc_of_maps_the_public_words() {
  TEST_ASSERT_TRUE(g_img.build(gen::kLibrarySource, gen::kLibrarySourceLen, g_s));
  for (const char* w : {"FIND", "FIND?", "WANDER", "EXPLORE"}) {
    const int8_t p = g_img.procOf(static_cast<uint8_t>(word(w)));
    TEST_ASSERT_TRUE_MESSAGE(p >= 0, w);
    TEST_ASSERT_EQUAL(word(w), g_img.procs[p].word);
  }
  TEST_ASSERT_EQUAL(-1, g_img.procOf(static_cast<uint8_t>(word("FORWARD"))));
}

void test_a_bad_library_reports_its_line() {
  TEST_ASSERT_FALSE(build("TO FIND :thing\n  FAIL 7041 :thing\nEND\nTO FIND? :thing\n  OUTPUT \"false\nEND\n"
                          "TO WANDER :s\nEND\nTO EXPLORE\nEND\n"));
  TEST_ASSERT_FALSE(g_img.ok);
  TEST_ASSERT_EQUAL(7069, g_img.err);
  TEST_ASSERT_EQUAL(2, g_img.err_line);
}

void test_a_statement_outside_a_definition_is_refused() {
  TEST_ASSERT_FALSE(build("TO FIND :thing\nEND\nFD 50\n"));
  TEST_ASSERT_EQUAL(3, g_img.err_line);
}

void test_a_library_word_needs_its_inputs() {
  TEST_ASSERT_FALSE(build("TO FIND\nEND\n"));
  TEST_ASSERT_EQUAL(7008, g_img.err);
  TEST_ASSERT_EQUAL(1, g_img.err_line);
}

void test_public_procedures_have_no_tail_calls() {
  // FIND's last statement calls a $ word: a tail call in a child's program, a plain call in a public library
  // word (its kLibLeave must run, Task 6); a $ word keeps the tail rule.
  TEST_ASSERT_TRUE(build("TO FIND :thing\n  $A :thing\nEND\nTO $A :thing\n  $A :thing\nEND\n"
                         "TO FIND? :thing\n  OUTPUT $B :thing\nEND\nTO $B :thing\n  OUTPUT $B :thing\nEND\n"
                         "TO WANDER :s\nEND\nTO EXPLORE\nEND\n"));
  uint16_t tcalls = 0, calls = 0;
  for (uint16_t i = 0; i < g_img.n_code; ++i) {
    if (g_img.code[i].op == OpCode::kTCall) ++tcalls;
    if (g_img.code[i].op == OpCode::kCall) ++calls;
  }
  TEST_ASSERT_EQUAL(2, tcalls);  // $A in $A, $B in $B
  TEST_ASSERT_EQUAL(2, calls);   // $A in FIND, $B in FIND?
}

void test_no_line_markers_in_the_image() {
  TEST_ASSERT_TRUE(g_img.build(gen::kLibrarySource, gen::kLibrarySourceLen, g_s));
  for (uint16_t i = 0; i < g_img.n_code; ++i) TEST_ASSERT_TRUE(g_img.code[i].op != OpCode::kLine);
}

void test_a_dollar_name_in_library_mode() {
  const char* src = "$X.Y 1";
  lex(src, static_cast<uint16_t>(strlen(src)), g_s.toks, g_s.diags, LexMode::kLibrary);
  TEST_ASSERT_EQUAL(Tok::kName, g_s.toks.t[0].kind);
  TEST_ASSERT_EQUAL(4, g_s.toks.t[0].len);
  g_s.diags.clear();
  lex(src, static_cast<uint16_t>(strlen(src)), g_s.toks, g_s.diags);
  TEST_ASSERT_EQUAL(1, g_s.diags.errorCount());
}


// ---- Plan S2 Task 6: the compiler starts from the image (Tank Logo LLD §31.3)
namespace {
bool checkWith(const char* src, bool library, bool image = true) {
  TEST_ASSERT_TRUE(g_img.build(gen::kLibrarySource, gen::kLibrarySourceLen, g_s));
  Caps caps;
  caps.ai = true;
  caps.library = library;
  return checkProgram(src, static_cast<uint16_t>(strlen(src)), caps, g_s, image ? &g_img : nullptr);
}

uint16_t countOp(const Program& p, uint16_t from, uint16_t to, OpCode op) {
  uint16_t n = 0;
  for (uint16_t i = from; i < to; ++i) n += p.code[i].op == op ? 1 : 0;
  return n;
}

// "FD 1" statements until the child's own code is past `limit` instructions.
std::string many(uint16_t n) {
  std::string s;
  for (uint16_t i = 0; i < n; ++i) s += "FD 1\n";
  return s;
}
}  // namespace

void test_find_compiles_to_a_library_call() {
  TEST_ASSERT_TRUE(checkWith("FIND \"ball", true));
  const Program& p = g_s.program;
  const int8_t find = g_img.procOf(static_cast<uint8_t>(word("FIND")));
  bool called = false;
  for (uint16_t i = p.main_entry; i < p.n_code; ++i) {
    called = called || (p.code[i].op == OpCode::kCall && p.code[i].n == find && p.code[i].a == 1);
  }
  TEST_ASSERT_TRUE(called);
  TEST_ASSERT_TRUE(checkWith("FIND \"ball", false));
  TEST_ASSERT_EQUAL(0, g_s.program.lib_code);
  TEST_ASSERT_EQUAL(1, countOp(g_s.program, 0, g_s.program.n_code, OpCode::kEffect));  // today's skill
}

void test_the_child_starts_at_main_entry() {
  TEST_ASSERT_TRUE(checkWith("FD 10", true));
  const Program& p = g_s.program;
  TEST_ASSERT_EQUAL(g_img.n_code, p.lib_code);
  TEST_ASSERT_EQUAL(p.lib_code, p.main_entry);
  TEST_ASSERT_EQUAL(OpCode::kLine, p.code[p.main_entry].op);
  TEST_ASSERT_EQUAL(1, p.code[p.main_entry].n);
  TEST_ASSERT_EQUAL(p.n_code - p.lib_code, p.childCode());
}

void test_child_procedure_indexes_are_offset() {
  TEST_ASSERT_TRUE(checkWith("TO SQ\n  FD 10\nEND\nSQ", true));
  const Program& p = g_s.program;
  TEST_ASSERT_EQUAL(g_img.n_procs + 1, p.n_procs);
  const ProcEntry& sq = p.procs[g_img.n_procs];
  TEST_ASSERT_TRUE(sq.entry >= p.main_entry);
  TEST_ASSERT_EQUAL(-1, sq.word);
  TEST_ASSERT_EQUAL(1, countOp(p, p.main_entry, p.n_code, OpCode::kCall));
  for (uint16_t i = p.main_entry; i < p.n_code; ++i) {
    if (p.code[i].op == OpCode::kCall) TEST_ASSERT_EQUAL(g_img.n_procs, p.code[i].n);
  }
}

void test_a_child_at_its_limits_still_fits() {  // Review Focus 4
  uint16_t n = 600;
  while (checkWith(many(n).c_str(), false, false)) ++n;  // the first that does not fit alone (7010)
  TEST_ASSERT_TRUE(checkWith(many(static_cast<uint16_t>(n - 1)).c_str(), true));
  TEST_ASSERT_FALSE(checkWith(many(n).c_str(), true));
  TEST_ASSERT_EQUAL(7010, g_s.diags.first()->code);
  std::string defs;
  for (int i = 0; i < 64; ++i) defs += "TO P" + std::to_string(i) + "\nEND\n";
  defs += "P63\nFIND \"ball";
  TEST_ASSERT_TRUE(checkWith(defs.c_str(), true));
  TEST_ASSERT_EQUAL(g_img.n_procs + 64, g_s.program.n_procs);
}

void test_a_child_line_marker_only() {
  TEST_ASSERT_TRUE(checkWith("FIND \"ball\nWANDER 5", true));
  const Program& p = g_s.program;
  TEST_ASSERT_EQUAL(0, countOp(p, 0, p.lib_code, OpCode::kLine));
  TEST_ASSERT_EQUAL(2, countOp(p, p.main_entry, p.n_code, OpCode::kLine));
}

void test_handles_obstacles_is_the_childs() {
  TEST_ASSERT_TRUE(checkWith("FIND \"ball", true));
  TEST_ASSERT_FALSE(g_s.program.handles_obstacles);
  TEST_ASSERT_TRUE(checkWith("FIND \"ball\nIF BLOCKED? [SAY \"oh]", true));
  TEST_ASSERT_TRUE(g_s.program.handles_obstacles);
}

void test_the_switch_without_an_image_is_off() {
  TEST_ASSERT_FALSE(checkWith("SAY FIND? \"ball", true, false));  // no image: FIND? is 7070
  TEST_ASSERT_EQUAL(7070, g_s.diags.first()->code);
}

// ---- Plan S2 Task 7: running a library word (Tank Logo LLD §31.4-§31.5), with a small library of its own
namespace {
const char* kSmallLib =
    "TO FIND :thing\n"
    "  LOOKFOR :thing\n"
    "  GOTO [0 100]\n"
    "  IFELSE ENDED = \"blocked [FAIL 7024 :thing] [IF NOT LOOKSTILL 0 0.8 [FAIL 7050 :thing]]\n"
    "END\n"
    "TO FIND? :thing\n"
    "  OUTPUT $SEEN :thing\n"
    "END\n"
    "TO $SEEN :thing\n"
    "  LOOKFOR :thing\n"
    "  GOTO [0 100]\n"
    "  IFELSE ENDED = \"blocked [FAIL 7024 :thing  OUTPUT FALSE] [OUTPUT LOOKSTILL 0 0.8]\n"
    "END\n"
    "TO WANDER :seconds\nEND\nTO EXPLORE\nEND\n";

Vm g_vm, g_launched;
RunController g_rc(g_vm, g_launched);
Cell g_cells[2000];
ListPool g_pool(g_cells, 2000);
RunTelem g_tel;
uint32_t g_now = 1000;
std::vector<uint16_t> g_lines;   // the line events sent
std::vector<std::string> g_looks;  // LOOKFOR settings sent to the host (skill_look)
std::vector<SkillKind> g_skills;  // the skills asked for
std::vector<std::string> g_says;

// How the engine ends each skill, in order: a move's end word or a value.
struct Reply {
  SkillEnd e;
  MoveEnd m;
};
std::vector<Reply> g_replies;
size_t g_next = 0;

Reply moved(gen::EndWord w) { return Reply{SkillEnd::kDone, MoveEnd{w, false, false}}; }
Reply valued(bool v) { return Reply{SkillEnd::kDone, MoveEnd{gen::EndWord::kNone, true, v}}; }
Reply blockedMove() { return Reply{SkillEnd::kBlocked, MoveEnd{}}; }

bool startLib(const char* src) {
  TEST_ASSERT_TRUE(build(kSmallLib));
  Caps caps;
  caps.ai = true;
  caps.library = true;
  if (!checkProgram(src, static_cast<uint16_t>(strlen(src)), caps, g_s, &g_img)) return false;
  g_lines.clear();
  g_looks.clear();
  g_skills.clear();
  g_says.clear();
  g_next = 0;
  g_tel = RunTelem();
  g_now = 1000;
  g_rc.setPool(&g_pool);
  return g_rc.start(g_s.program, RunConfig(), g_tel, g_now);
}

void seeOut(const RunOut& o) {
  if (o.line) g_lines.push_back(o.line_no);
  if (o.act && o.action.kind == ActKind::kLookFor) g_looks.push_back(o.action.look_for);
  if (o.act && o.action.kind == ActKind::kSkill) g_skills.push_back(o.action.skill);
  if (o.act && o.action.kind == ActKind::kSay) g_says.push_back(o.action.text);
}

// Runs to the end: each skill gets the next reply (none left: the run is cut with a STOP key).
RunOut runLib(int stop_at_skill = -1) {
  for (int i = 0; i < 100000; ++i) {
    if (!g_rc.ready() && g_rc.wakeAt() > g_now) g_now = g_rc.wakeAt();
    RunOut o = g_rc.tick(g_tel, g_now);
    seeOut(o);
    if (o.ended) return o;
    if (o.act && o.action.kind == ActKind::kSkill) {
      if (static_cast<int>(g_skills.size()) == stop_at_skill) return g_rc.onMotionEvent(cq::core::MotionEvent::kStop);
      TEST_ASSERT_TRUE_MESSAGE(g_next < g_replies.size(), "a skill with no reply");
      const Reply r = g_replies[g_next++];
      g_now += 50;
      o = g_rc.onSkillEnd(r.e, g_now, r.m);
      seeOut(o);
      if (o.ended) return o;
    }
    g_now += 2;
  }
  TEST_FAIL_MESSAGE("the run did not end");
  return RunOut();
}
}  // namespace

void test_find_on_line_3_ends_7050_on_line_3() {
  g_replies = {moved(gen::EndWord::kDone), valued(false)};
  TEST_ASSERT_TRUE(startLib("SAY 1\nSAY 2\nFIND \"ball\nSAY 4"));
  const RunOut o = runLib();
  TEST_ASSERT_EQUAL(7050, o.code);
  TEST_ASSERT_EQUAL(3, o.end_line);
  TEST_ASSERT_NOT_NULL(strstr(o.msg, "couldn't find the ball"));
  TEST_ASSERT_TRUE(g_lines.size() >= 3);
  TEST_ASSERT_EQUAL(1, g_lines[0]);
  TEST_ASSERT_EQUAL(2, g_lines[1]);
  for (size_t i = 2; i < g_lines.size(); ++i) TEST_ASSERT_EQUAL(3, g_lines[i]);  // no line but 3 during FIND
}

void test_fail_7024_with_blocked_goes_on() {
  g_replies = {blockedMove(), blockedMove()};
  TEST_ASSERT_TRUE(startLib("FIND \"ball\nIF BLOCKED? [SAY FIND? \"ball]"));
  const RunOut o = runLib();
  TEST_ASSERT_EQUAL(0, o.code);  // FIND's FAIL 7024 went on; FIND? gave FALSE (its own 7024 too)
  TEST_ASSERT_EQUAL(2, g_skills.size());
  TEST_ASSERT_EQUAL(1, g_says.size());
  TEST_ASSERT_EQUAL_STRING("FALSE", g_says[0].c_str());
}

void test_fail_7024_without_blocked_ends_the_run() {
  g_replies = {blockedMove()};
  TEST_ASSERT_TRUE(startLib("FIND \"ball\nSAY 2"));
  const RunOut o = runLib();
  TEST_ASSERT_EQUAL(7024, o.code);
  TEST_ASSERT_EQUAL(1, o.end_line);
}

void test_ended_and_lookfor_are_restored() {  // Review Focus 2
  g_replies = {moved(gen::EndWord::kNoRoute), moved(gen::EndWord::kDone), valued(true)};
  TEST_ASSERT_TRUE(startLib("LOOKFOR \"cup\nGOTO [0 50]\nFIND \"ball\nSAY ENDED"));
  const RunOut o = runLib();
  TEST_ASSERT_EQUAL(0, o.code);
  TEST_ASSERT_EQUAL(1, g_says.size());
  TEST_ASSERT_EQUAL_STRING("no_route", g_says[0].c_str());  // the child's GOTO's end, not FIND's own
  TEST_ASSERT_EQUAL(3, g_looks.size());
  TEST_ASSERT_EQUAL_STRING("cup", g_looks[0].c_str());
  TEST_ASSERT_EQUAL_STRING("ball", g_looks[1].c_str());
  TEST_ASSERT_EQUAL_STRING("cup", g_looks[2].c_str());  // sent back after FIND
}

void test_stop_inside_the_library_ends_with_the_childs_line() {
  g_replies = {moved(gen::EndWord::kDone), valued(false)};
  TEST_ASSERT_TRUE(startLib("SAY 1\nFIND \"ball"));
  const RunOut o = runLib(1);  // STOP while FIND's GOTO runs
  TEST_ASSERT_EQUAL(7040, o.code);
  TEST_ASSERT_EQUAL(2, o.end_line);
  g_replies = {Reply{SkillEnd::kStale, MoveEnd{}}};
  TEST_ASSERT_TRUE(startLib("SAY 1\nFIND \"ball"));
  const RunOut s = runLib();
  TEST_ASSERT_EQUAL(7052, s.code);
  TEST_ASSERT_EQUAL(2, s.end_line);
}

void test_launch_of_find_is_7057() {
  TEST_ASSERT_TRUE(build(kSmallLib));
  Caps caps;
  caps.ai = true;
  caps.library = true;
  const char* src = "LAUNCH [FIND \"ball]\nWAIT 1";
  TEST_ASSERT_FALSE(checkProgram(src, static_cast<uint16_t>(strlen(src)), caps, g_s, &g_img));
  TEST_ASSERT_EQUAL(7057, g_s.diags.first()->code);
}

void test_the_preview_shows_todays_find_guess() {
  TEST_ASSERT_TRUE(build(kSmallLib));
  Caps caps;
  caps.ai = true;
  const char* src = "FD 20\nFIND \"ball\nFD 20";
  TEST_ASSERT_TRUE(checkProgram(src, static_cast<uint16_t>(strlen(src)), caps, g_s, &g_img));
  const uint16_t off_points = g_s.path.n;
  const uint32_t off_ms = g_s.sim.sim_ms;
  caps.library = true;
  TEST_ASSERT_TRUE(checkProgram(src, static_cast<uint16_t>(strlen(src)), caps, g_s, &g_img));
  TEST_ASSERT_EQUAL(off_points, g_s.path.n);
  TEST_ASSERT_EQUAL(off_ms, g_s.sim.sim_ms);
}

void test_the_preview_answers_find_false() {
  TEST_ASSERT_TRUE(build(kSmallLib));
  Caps caps;
  caps.ai = true;
  caps.library = true;
  const char* src = "IFELSE FIND? \"ball [FD 10] [BK 30]";
  TEST_ASSERT_TRUE(checkProgram(src, static_cast<uint16_t>(strlen(src)), caps, g_s, &g_img));
  TEST_ASSERT_TRUE(g_s.path.n >= 2);
  TEST_ASSERT_TRUE(g_s.path.pts[g_s.path.n - 1].y_mm < 0);  // FALSE: BACK 30
}

// Plan S2 follow-up (final review minor, Review Focus 4): 7011 counts the child's nesting plus the library's frames
// - with the switch on, FIND from a child word nested to the limit ends 7011, where today's skill (no frame) runs.
std::string deepFind(int n) {
  return "TO D :n\n  IFELSE :n = 0 [FIND \"ball] [D :n - 1  BEEP]\nEND\nD " + std::to_string(n);
}

void test_find_at_the_nesting_limit() {
  g_replies = {moved(gen::EndWord::kDone), valued(true)};
  TEST_ASSERT_TRUE(startLib(deepFind(98).c_str()));  // 1 + 99 child frames + FIND = 101: fits
  TEST_ASSERT_EQUAL(0, runLib().code);
  g_replies = {moved(gen::EndWord::kDone), valued(true)};
  TEST_ASSERT_TRUE(startLib(deepFind(99).c_str()));  // 1 + 100 + FIND: one too many
  const RunOut o = runLib();
  TEST_ASSERT_EQUAL(7011, o.code);
  TEST_ASSERT_EQUAL(2, o.end_line);
}

// Plan S2 follow-up (final review minor, Review Focus 2): a run error inside the library names the child's word -
// FIND, not the library's LOOKFOR or a $ word.
void test_an_error_inside_the_library_names_the_childs_word() {
  g_replies = {};
  TEST_ASSERT_TRUE(startLib("SAY 1\nFIND FIRST [5]"));
  const RunOut o = runLib();
  TEST_ASSERT_EQUAL(7012, o.code);
  TEST_ASSERT_EQUAL(2, o.end_line);
  TEST_ASSERT_NOT_NULL_MESSAGE(strstr(o.msg, "FIND needs"), o.msg);
  TEST_ASSERT_NULL_MESSAGE(strstr(o.msg, "LOOKFOR"), o.msg);
}

int main() {
  UNITY_BEGIN();
  RUN_TEST(test_the_library_builds_within_its_limits);
  RUN_TEST(test_proc_of_maps_the_public_words);
  RUN_TEST(test_a_bad_library_reports_its_line);
  RUN_TEST(test_a_statement_outside_a_definition_is_refused);
  RUN_TEST(test_a_library_word_needs_its_inputs);
  RUN_TEST(test_public_procedures_have_no_tail_calls);
  RUN_TEST(test_no_line_markers_in_the_image);
  RUN_TEST(test_a_dollar_name_in_library_mode);
  RUN_TEST(test_find_compiles_to_a_library_call);
  RUN_TEST(test_the_child_starts_at_main_entry);
  RUN_TEST(test_child_procedure_indexes_are_offset);
  RUN_TEST(test_a_child_at_its_limits_still_fits);
  RUN_TEST(test_a_child_line_marker_only);
  RUN_TEST(test_handles_obstacles_is_the_childs);
  RUN_TEST(test_the_switch_without_an_image_is_off);
  RUN_TEST(test_find_on_line_3_ends_7050_on_line_3);
  RUN_TEST(test_fail_7024_with_blocked_goes_on);
  RUN_TEST(test_fail_7024_without_blocked_ends_the_run);
  RUN_TEST(test_ended_and_lookfor_are_restored);
  RUN_TEST(test_stop_inside_the_library_ends_with_the_childs_line);
  RUN_TEST(test_launch_of_find_is_7057);
  RUN_TEST(test_the_preview_shows_todays_find_guess);
  RUN_TEST(test_the_preview_answers_find_false);
  RUN_TEST(test_find_at_the_nesting_limit);
  RUN_TEST(test_an_error_inside_the_library_names_the_childs_word);
  return UNITY_END();
}
