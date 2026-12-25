// Plan N1 Task 1: the generated word table compiles and carries the spec's facts.
#include <string.h>
#include <unity.h>

#include "logo/generated/words.h"

using namespace cq::logo::gen;

void setUp() {}
void tearDown() {}

void test_forward_entry() {
  const WordSpec* fd = nullptr;
  for (uint8_t i = 0; i < kWordCount; ++i) if (strcmp(kWords[i].name, "FORWARD") == 0) fd = &kWords[i];
  TEST_ASSERT_NOT_NULL(fd);
  TEST_ASSERT_EQUAL(1, fd->n_inputs);
  TEST_ASSERT_EQUAL(1000, fd->inputs[0].min_milli);
  TEST_ASSERT_EQUAL(500000, fd->inputs[0].max_milli);
  TEST_ASSERT_TRUE(fd->needs & kNeedEncoders);
}

void test_presets_and_errors() {
  TEST_ASSERT_EQUAL(24, kSoundsCount);
  TEST_ASSERT_EQUAL_STRING("OFF", kColours[kColoursCount - 1]);
  bool has7029 = false;
  for (uint8_t i = 0; i < kErrorCount; ++i) has7029 |= kErrors[i].code == 7029;
  TEST_ASSERT_TRUE(has7029);
}

// Review 2026-12-25 F1 (Tank Logo LLD §27.10): the game flag is generated - every word with a person input, and
// CAUGHT? (game: true); never SEE? / HOWFAR (a person only when asked about one, the checker's personAsked).
void test_the_game_flag_is_every_person_word_and_caught() {
  uint8_t n = 0;
  for (uint8_t i = 0; i < kWordCount; ++i) {
    const WordSpec& w = kWords[i];
    bool person = false;
    for (uint8_t k = 0; k < w.n_inputs; ++k) person |= w.inputs[k].type == InType::kPerson;
    const bool caught = strcmp(w.name, "CAUGHT?") == 0;
    TEST_ASSERT_EQUAL_MESSAGE(person || caught, w.game, w.name);
    n += w.game ? 1 : 0;
  }
  TEST_ASSERT_EQUAL(4, n);  // FACE, ESCAPE, FOLLOW, CAUGHT?
}

// Tank Logo LLD §34: the skill ends' codes and skill_failed's reasons are generated - pinned to the values the
// hand tables had (run_controller's kBySkillEnd, ws_codec's kSkillReasons) before they were removed.
void test_the_skill_ends_codes_and_reasons() {
  const uint16_t codes[] = {0, 7050, 7051, 7054, 7055, 7024, 7053, 7052, 7056, 7064, 0, 7052, 7068};
  TEST_ASSERT_EQUAL(sizeof codes / sizeof codes[0], kSkillEndCount);
  for (uint8_t i = 0; i < kSkillEndCount; ++i) TEST_ASSERT_EQUAL_MESSAGE(codes[i], kSkillEndCodes[i], kSkillEndNames[i]);
  TEST_ASSERT_EQUAL(7064, kSkillEndCodes[static_cast<uint8_t>(SkillEnd::kRefused)]);
  const char* const reasons[] = {"not_found", "lost",  "outside_area", "no_way", "blocked", "unknown_thing",
                                 "learning",  "stale", "no_frame",     "no_place"};
  const SkillEnd ends[] = {SkillEnd::kNotFound, SkillEnd::kLost,     SkillEnd::kOutsideArea, SkillEnd::kNoWay,
                           SkillEnd::kBlocked,  SkillEnd::kUnknownThing, SkillEnd::kLearning, SkillEnd::kRefused,
                           SkillEnd::kNoFrame,  SkillEnd::kNoPlace};
  TEST_ASSERT_EQUAL(sizeof reasons / sizeof reasons[0], kSkillReasonCount);
  for (uint8_t i = 0; i < kSkillReasonCount; ++i) {
    TEST_ASSERT_EQUAL_STRING(reasons[i], kSkillReasons[i].reason);
    TEST_ASSERT_TRUE_MESSAGE(ends[i] == kSkillReasons[i].end, reasons[i]);
  }
}

int main(int, char**) {
  UNITY_BEGIN();
  RUN_TEST(test_forward_entry);
  RUN_TEST(test_presets_and_errors);
  RUN_TEST(test_the_game_flag_is_every_person_word_and_caught);
  RUN_TEST(test_the_skill_ends_codes_and_reasons);
  return UNITY_END();
}
