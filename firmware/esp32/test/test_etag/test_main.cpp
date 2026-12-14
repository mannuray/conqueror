// Review E-B3: If-None-Match against an asset's tag.
#include <unity.h>

#include "core/etag.h"

using cq::core::etagMatches;

void setUp() {}
void tearDown() {}

void test_same_tag_matches() { TEST_ASSERT_TRUE(etagMatches("\"ab12\"", "\"ab12\"")); }
void test_other_tag_does_not() {
  TEST_ASSERT_FALSE(etagMatches("\"ab13\"", "\"ab12\""));
  TEST_ASSERT_FALSE(etagMatches("\"ab12x\"", "\"ab12\""));
  TEST_ASSERT_FALSE(etagMatches("ab12", "\"ab12\""));
}
void test_list_weak_and_star() {
  TEST_ASSERT_TRUE(etagMatches("\"x\", \"ab12\"", "\"ab12\""));
  TEST_ASSERT_TRUE(etagMatches("\"x\",W/\"ab12\"", "\"ab12\""));
  TEST_ASSERT_TRUE(etagMatches("  W/\"ab12\"  ", "\"ab12\""));
  TEST_ASSERT_TRUE(etagMatches("*", "\"ab12\""));
}
void test_empty_never_matches() {
  TEST_ASSERT_FALSE(etagMatches("", "\"ab12\""));
  TEST_ASSERT_FALSE(etagMatches(nullptr, "\"ab12\""));
  TEST_ASSERT_FALSE(etagMatches("\"ab12\"", ""));
}

int main() {
  UNITY_BEGIN();
  RUN_TEST(test_same_tag_matches);
  RUN_TEST(test_other_tag_does_not);
  RUN_TEST(test_list_weak_and_star);
  RUN_TEST(test_empty_never_matches);
  return UNITY_END();
}
