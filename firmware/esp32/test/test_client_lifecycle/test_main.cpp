// Review S-B1: a socket's close reaches everyone in the order the composition root added them.
#include <unity.h>

#include <string>

#include "app/client_lifecycle.h"

using cq::app::ClientLifecycle;

namespace {
std::string calls;
}

void setUp() { calls.clear(); }
void tearDown() {}

void test_close_in_order_with_its_fd_and_time() {
  ClientLifecycle c;
  TEST_ASSERT_TRUE(c.onClose([](int fd, uint32_t now) { calls += "a" + std::to_string(fd) + "@" + std::to_string(now); }));
  TEST_ASSERT_TRUE(c.onClose([](int, uint32_t) { calls += ",b"; }));
  TEST_ASSERT_TRUE(c.onClose([](int, uint32_t) { calls += ",c"; }));
  c.closed(7, 120);
  TEST_ASSERT_EQUAL_STRING("a7@120,b,c", calls.c_str());
}

void test_full_or_null_is_refused() {
  ClientLifecycle c;
  TEST_ASSERT_FALSE(c.onClose(nullptr));
  for (uint8_t i = 0; i < ClientLifecycle::kMax; ++i) TEST_ASSERT_TRUE(c.onClose([](int, uint32_t) { calls += "x"; }));
  TEST_ASSERT_FALSE(c.onClose([](int, uint32_t) { calls += "y"; }));
  c.closed(1, 0);
  TEST_ASSERT_EQUAL(ClientLifecycle::kMax, calls.size());
}

int main() {
  UNITY_BEGIN();
  RUN_TEST(test_close_in_order_with_its_fd_and_time);
  RUN_TEST(test_full_or_null_is_refused);
  return UNITY_END();
}
