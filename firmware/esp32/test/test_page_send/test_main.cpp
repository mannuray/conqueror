// Page bodies off the httpd task (bridge LLD R40): the route the httpd task picks, the admission bound, the header
// block, and the worker's bounded send (partial sends, a stalled phone, a dribbling phone, a broken socket).
#include <unity.h>

#include <string.h>

#include <string>
#include <vector>

#include "core/page_send.h"

using cq::core::kPageInlineMax;
using cq::core::kPageJobsMax;
using cq::core::kPageStallMs;
using cq::core::kPageTotalMs;
using cq::core::PageBody;
using cq::core::pageHeader;
using cq::core::PageRoute;
using cq::core::PageSender;
using cq::core::PageSlots;
using cq::core::PageTxPort;
using cq::core::routePage;

namespace {

// A phone: each send call takes up to `take` bytes (from the script, then `rest`), and the clock moves `step` ms.
struct FakePhone {
  std::string got;
  std::vector<int> script;  // per call: bytes it takes (0 = none within the timeout, < 0 = the socket failed)
  size_t call = 0;
  int rest = 100000;
  uint32_t clock = 0;
  uint32_t step = 10;
};
FakePhone phone;

int fakeSend(void*, const char* buf, size_t len) {
  const int want = phone.call < phone.script.size() ? phone.script[phone.call] : phone.rest;
  ++phone.call;
  phone.clock += phone.step;
  if (want <= 0) return want;
  const size_t n = static_cast<size_t>(want) < len ? static_cast<size_t>(want) : len;
  phone.got.append(buf, n);
  return static_cast<int>(n);
}
uint32_t fakeNow(void*) { return phone.clock; }
const PageTxPort kPort{fakeSend, fakeNow, nullptr};

std::string body(size_t n) {
  std::string s;
  for (size_t i = 0; i < n; ++i) s.push_back(static_cast<char>('a' + i % 26));
  return s;
}

PageBody pageOf(const std::string& data) {
  PageBody b;
  b.type = "text/html";
  b.etag = "\"ab12\"";
  b.gzip = true;
  b.data = reinterpret_cast<const uint8_t*>(data.data());
  b.len = data.size();
  return b;
}

std::string headerOf(const PageBody& b) {
  char h[cq::core::kPageHeaderMax];
  const size_t n = pageHeader(h, sizeof h, b);
  return std::string(h, n);
}

}  // namespace

void setUp() { phone = FakePhone{}; }
void tearDown() {}

// ---- the route (httpd task) ----
void test_unchanged_is_304_whatever_the_size() {
  TEST_ASSERT_EQUAL(static_cast<int>(PageRoute::kNotModified), static_cast<int>(routePage(true, 38000, false)));
  TEST_ASSERT_EQUAL(static_cast<int>(PageRoute::kNotModified), static_cast<int>(routePage(true, 100, true)));
}
void test_small_body_on_a_writable_socket_in_place() {
  TEST_ASSERT_EQUAL(static_cast<int>(PageRoute::kInPlace), static_cast<int>(routePage(false, kPageInlineMax, true)));
}
void test_big_body_or_full_socket_to_the_worker() {
  TEST_ASSERT_EQUAL(static_cast<int>(PageRoute::kWorker), static_cast<int>(routePage(false, kPageInlineMax + 1, true)));
  TEST_ASSERT_EQUAL(static_cast<int>(PageRoute::kWorker), static_cast<int>(routePage(false, 100, false)));
}

// ---- the admission bound ----
void test_slots_refuse_past_the_cap_and_free_on_give() {
  PageSlots slots(kPageJobsMax);
  TEST_ASSERT_TRUE(slots.take());
  TEST_ASSERT_TRUE(slots.take());
  TEST_ASSERT_FALSE(slots.take());  // the third: 503 at once
  TEST_ASSERT_EQUAL_UINT8(2, slots.used());
  slots.give();
  TEST_ASSERT_TRUE(slots.take());
  slots.give();
  slots.give();
  slots.give();  // one too many never wraps
  TEST_ASSERT_EQUAL_UINT8(0, slots.used());
}

// ---- the header block ----
void test_header_as_httpd_writes_it() {
  const std::string data = body(1234);
  TEST_ASSERT_EQUAL_STRING(
      "HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Length: 1234\r\nCache-Control: no-cache\r\n"
      "ETag: \"ab12\"\r\nContent-Encoding: gzip\r\n\r\n",
      headerOf(pageOf(data)).c_str());
}
void test_header_without_gzip() {
  const std::string data = body(10);
  PageBody b = pageOf(data);
  b.gzip = false;
  b.type = "image/png";
  TEST_ASSERT_EQUAL_STRING(
      "HTTP/1.1 200 OK\r\nContent-Type: image/png\r\nContent-Length: 10\r\nCache-Control: no-cache\r\n"
      "ETag: \"ab12\"\r\n\r\n",
      headerOf(b).c_str());
}
void test_header_too_small_buffer_is_zero() {
  const std::string data = body(10);
  char h[20];
  TEST_ASSERT_EQUAL_UINT(0, pageHeader(h, sizeof h, pageOf(data)));
}

// ---- the worker's send ----
void test_partial_sends_give_every_byte_in_order() {
  const std::string data = body(38000);
  const PageBody b = pageOf(data);
  phone.rest = 1460;  // one segment a call
  PageSender s;
  TEST_ASSERT_EQUAL(static_cast<int>(PageSender::Result::kSent), static_cast<int>(s.send(kPort, b)));
  TEST_ASSERT_TRUE(phone.got == headerOf(b) + data);
}
void test_timeouts_with_progress_between_go_on() {
  const std::string data = body(5000);
  phone.script = {0, 0, 500, 0, 0, 500};  // timeouts of 1 s each, but bytes move within kPageStallMs
  phone.step = 1000;
  phone.rest = 1000;
  PageSender s;
  TEST_ASSERT_EQUAL(static_cast<int>(PageSender::Result::kSent), static_cast<int>(s.send(kPort, pageOf(data))));
}
void test_a_phone_that_stops_reading_is_given_up() {
  const std::string data = body(38000);
  phone.script = {3000};  // the header and a little, then nothing
  phone.rest = 0;
  phone.step = 1000;  // each send waits its 1 s timeout
  PageSender s;
  TEST_ASSERT_EQUAL(static_cast<int>(PageSender::Result::kStalled), static_cast<int>(s.send(kPort, pageOf(data))));
  TEST_ASSERT_LESS_OR_EQUAL_UINT32(kPageStallMs + 1000, phone.clock);
}
void test_a_dribbling_phone_hits_the_total_limit() {
  const std::string data = body(38000);
  phone.rest = 100;  // 100 B a second: progress every call, never done in time
  phone.step = 1000;
  PageSender s;
  TEST_ASSERT_EQUAL(static_cast<int>(PageSender::Result::kTooSlow), static_cast<int>(s.send(kPort, pageOf(data))));
  TEST_ASSERT_LESS_OR_EQUAL_UINT32(kPageTotalMs + 1000, phone.clock);
}
void test_a_broken_socket_stops_at_once() {
  const std::string data = body(38000);
  phone.script = {500, -1};
  PageSender s;
  TEST_ASSERT_EQUAL(static_cast<int>(PageSender::Result::kFailed), static_cast<int>(s.send(kPort, pageOf(data))));
  TEST_ASSERT_EQUAL_UINT(2, phone.call);
}
void test_clock_wrap_is_not_a_timeout() {
  const std::string data = body(10000);
  phone.clock = 0xFFFFFFFFu - 50;  // millis() wraps during the send
  phone.rest = 1000;
  phone.step = 20;
  PageSender s;
  TEST_ASSERT_EQUAL(static_cast<int>(PageSender::Result::kSent), static_cast<int>(s.send(kPort, pageOf(data))));
}
void test_result_names() {
  TEST_ASSERT_EQUAL_STRING("sent", cq::core::pageResultName(PageSender::Result::kSent));
  TEST_ASSERT_EQUAL_STRING("stalled", cq::core::pageResultName(PageSender::Result::kStalled));
  TEST_ASSERT_EQUAL_STRING("too slow", cq::core::pageResultName(PageSender::Result::kTooSlow));
  TEST_ASSERT_EQUAL_STRING("failed", cq::core::pageResultName(PageSender::Result::kFailed));
}

std::string g_order;
void shutRec(void*) { g_order += "shut,"; }
void giveRec(void*) { g_order += "give,"; }
void completeRec(void*) { g_order += "complete,"; }

void test_a_sent_page_frees_its_slot_then_hands_back() {
  g_order.clear();
  cq::core::finishPage(cq::core::PageFinishPort{shutRec, giveRec, completeRec, nullptr},
                       cq::core::PageSender::Result::kSent);
  TEST_ASSERT_EQUAL_STRING("give,complete,", g_order.c_str());
}

void test_a_page_cut_short_is_shut_down_before_the_hand_back() {
  const cq::core::PageSender::Result cut[] = {cq::core::PageSender::Result::kStalled,
                                              cq::core::PageSender::Result::kTooSlow,
                                              cq::core::PageSender::Result::kFailed};
  for (cq::core::PageSender::Result r : cut) {
    g_order.clear();
    cq::core::finishPage(cq::core::PageFinishPort{shutRec, giveRec, completeRec, nullptr}, r);
    TEST_ASSERT_EQUAL_STRING("shut,give,complete,", g_order.c_str());
  }
}

int main() {
  UNITY_BEGIN();
  RUN_TEST(test_unchanged_is_304_whatever_the_size);
  RUN_TEST(test_small_body_on_a_writable_socket_in_place);
  RUN_TEST(test_big_body_or_full_socket_to_the_worker);
  RUN_TEST(test_slots_refuse_past_the_cap_and_free_on_give);
  RUN_TEST(test_header_as_httpd_writes_it);
  RUN_TEST(test_header_without_gzip);
  RUN_TEST(test_header_too_small_buffer_is_zero);
  RUN_TEST(test_partial_sends_give_every_byte_in_order);
  RUN_TEST(test_timeouts_with_progress_between_go_on);
  RUN_TEST(test_a_phone_that_stops_reading_is_given_up);
  RUN_TEST(test_a_dribbling_phone_hits_the_total_limit);
  RUN_TEST(test_a_broken_socket_stops_at_once);
  RUN_TEST(test_clock_wrap_is_not_a_timeout);
  RUN_TEST(test_result_names);
  RUN_TEST(test_a_sent_page_frees_its_slot_then_hands_back);
  RUN_TEST(test_a_page_cut_short_is_shut_down_before_the_hand_back);
  return UNITY_END();
}
