// Plan S2 Task 5: the built-in library read in library mode and kept as a LibraryImage (Tank Logo LLD §31.2-§31.3).
#include <stdio.h>
#include <string.h>
#include <unity.h>

#include <initializer_list>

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
  return UNITY_END();
}
