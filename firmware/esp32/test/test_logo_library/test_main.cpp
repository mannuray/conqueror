// Plan S2 Task 5: the built-in library read in library mode and kept as a LibraryImage (Tank Logo LLD §31.2-§31.3).
#include <stdio.h>
#include <string.h>
#include <unity.h>

#include <initializer_list>
#include <string>

#include "logo/check_job.h"
#include "logo/generated/library.h"
#include "logo/generated/words.h"
#include "logo/library_image.h"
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
  return UNITY_END();
}
