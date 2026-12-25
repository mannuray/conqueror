// WsSender (bridge LLD R39.3, review P2.7): the httpd task's send pass never waits on a stuck client - its message is
// held in order, the client is closed after kWsStuckMs, the others are served; a pass stays bounded.
#include <unity.h>

#include <string>
#include <vector>

#include "core/ws_sender.h"

using cq::core::WsOut;
using cq::core::WsSender;
using cq::core::WsTxPort;

namespace {

struct FakeNet {
  std::vector<WsOut> queue;  // the ring
  std::vector<std::string> sent;  // "fd:text"
  std::vector<int> closed;
  int stuck_fd = -1;  // its socket is full
  int broken_fd = -1;  // writable, but its send fails (a short write after the send timeout)
  int sends_to_stuck = 0;
  size_t done = 0;
};
FakeNet net;
std::vector<std::string> texts;  // keeps the messages' text alive

void put(int fd, const std::string& text) {
  texts.push_back(text);
  WsOut m;
  m.fd = fd;
  m.data = nullptr;
  m.len = static_cast<uint16_t>(text.size());
  m.item = reinterpret_cast<void*>(texts.size());  // index + 1
  net.queue.push_back(m);
}

const std::string& textOf(const WsOut& m) { return texts[reinterpret_cast<size_t>(m.item) - 1]; }

WsTxPort port() {
  WsTxPort p{};
  p.take = [](void*, WsOut& out) {
    if (net.queue.empty()) return false;
    out = net.queue.front();
    net.queue.erase(net.queue.begin());
    return true;
  };
  p.done = [](void*, const WsOut&) { ++net.done; };
  p.live = [](void*, int fd) {
    for (int c : net.closed) {
      if (c == fd) return false;
    }
    return true;
  };
  p.writable = [](void*, int fd) { return fd != net.stuck_fd; };
  p.send = [](void*, const WsOut& m) {
    if (m.fd == net.stuck_fd || m.fd == net.broken_fd) {
      ++net.sends_to_stuck;  // today: this send blocks up to 1 s, then fails
      return false;
    }
    net.sent.push_back(std::to_string(m.fd) + ":" + textOf(m));
    return true;
  };
  p.close = [](void*, int fd) { net.closed.push_back(fd); };
  p.ctx = nullptr;
  return p;
}

WsSender s;

}  // namespace

void setUp() {
  net = FakeNet();
  texts.clear();
  s = WsSender();
}
void tearDown() {}

void test_messages_go_out_in_order() {
  put(3, "a");
  put(4, "b");
  TEST_ASSERT_EQUAL(static_cast<int>(WsSender::Pass::kDrained), static_cast<int>(s.pass(port(), 0)));
  TEST_ASSERT_EQUAL(2, static_cast<int>(net.sent.size()));
  TEST_ASSERT_EQUAL_STRING("3:a", net.sent[0].c_str());
  TEST_ASSERT_EQUAL(2, static_cast<int>(net.done));
}

// The receive path (every STOP) is the same task: a full socket is never written to - its message waits.
void test_a_stuck_client_is_held_not_waited_on() {
  net.stuck_fd = 3;
  put(3, "a");
  put(4, "b");
  TEST_ASSERT_EQUAL(static_cast<int>(WsSender::Pass::kHolding), static_cast<int>(s.pass(port(), 0)));
  TEST_ASSERT_EQUAL(0, net.sends_to_stuck);  // no blocking send
  TEST_ASSERT_TRUE(s.holding());
  TEST_ASSERT_EQUAL(0, static_cast<int>(net.closed.size()));  // not closed on the first full socket
  // deep review 2026-12-25: only that client waits - the others (STOP answers, the engine's asks) go on
  TEST_ASSERT_EQUAL(1, static_cast<int>(net.sent.size()));
  TEST_ASSERT_EQUAL_STRING("4:b", net.sent[0].c_str());
}

void test_a_held_client_keeps_its_own_order() {
  net.stuck_fd = 3;
  put(3, "a");
  put(4, "b");
  put(3, "c");
  s.pass(port(), 0);
  net.stuck_fd = -1;
  s.pass(port(), 20);
  TEST_ASSERT_EQUAL(3, static_cast<int>(net.sent.size()));
  TEST_ASSERT_EQUAL_STRING("4:b", net.sent[0].c_str());
  TEST_ASSERT_EQUAL_STRING("3:a", net.sent[1].c_str());
  TEST_ASSERT_EQUAL_STRING("3:c", net.sent[2].c_str());
  TEST_ASSERT_FALSE(s.holding());
}

void test_a_client_holding_more_than_it_may_is_closed() {
  net.stuck_fd = 3;
  for (int i = 0; i <= cq::core::kWsHeldPerClient; ++i) put(3, "x");
  put(4, "b");
  s.pass(port(), 0);
  s.pass(port(), 0);  // more messages than one pass takes
  TEST_ASSERT_EQUAL(1, static_cast<int>(net.closed.size()));
  TEST_ASSERT_EQUAL(3, net.closed[0]);
  TEST_ASSERT_EQUAL(static_cast<unsigned>(cq::core::kWsHeldPerClient + 1), s.dropped());
  TEST_ASSERT_EQUAL_STRING("4:b", net.sent[0].c_str());
  TEST_ASSERT_EQUAL(cq::core::kWsHeldPerClient + 2, static_cast<int>(net.done));  // every ring item back
  TEST_ASSERT_FALSE(s.holding());
}

void test_a_held_message_goes_first_when_the_client_recovers() {
  net.stuck_fd = 3;
  put(3, "a");
  put(4, "b");
  s.pass(port(), 0);
  net.stuck_fd = -1;
  TEST_ASSERT_EQUAL(static_cast<int>(WsSender::Pass::kDrained), static_cast<int>(s.pass(port(), 40)));
  TEST_ASSERT_EQUAL(2, static_cast<int>(net.sent.size()));
  TEST_ASSERT_EQUAL_STRING("4:b", net.sent[0].c_str());  // went in the first pass
  TEST_ASSERT_EQUAL_STRING("3:a", net.sent[1].c_str());
  TEST_ASSERT_FALSE(s.holding());
}

void test_a_client_stuck_past_the_limit_is_closed_and_the_others_are_served() {
  net.stuck_fd = 3;
  put(3, "a");
  put(4, "b");
  put(3, "c");
  put(4, "d");
  s.pass(port(), 1000);
  TEST_ASSERT_EQUAL(static_cast<int>(WsSender::Pass::kHolding),
                    static_cast<int>(s.pass(port(), 1000 + cq::core::kWsStuckMs - 1)));
  TEST_ASSERT_EQUAL(0, static_cast<int>(net.closed.size()));
  TEST_ASSERT_EQUAL(static_cast<int>(WsSender::Pass::kDrained),
                    static_cast<int>(s.pass(port(), 1000 + cq::core::kWsStuckMs)));
  TEST_ASSERT_EQUAL(1, static_cast<int>(net.closed.size()));
  TEST_ASSERT_EQUAL(3, net.closed[0]);
  TEST_ASSERT_EQUAL(0, net.sends_to_stuck);
  TEST_ASSERT_EQUAL(2, static_cast<int>(net.sent.size()));  // fd 4's two, in order (in the first pass)
  TEST_ASSERT_EQUAL_STRING("4:d", net.sent[1].c_str());
  TEST_ASSERT_EQUAL(2u, s.dropped());  // fd 3's two
  TEST_ASSERT_EQUAL(4, static_cast<int>(net.done));  // every ring item given back
}

void test_a_closed_client_s_held_message_is_dropped() {
  net.stuck_fd = 3;
  put(3, "a");
  s.pass(port(), 0);
  net.closed.push_back(3);  // the phone went away meanwhile
  TEST_ASSERT_EQUAL(static_cast<int>(WsSender::Pass::kDrained), static_cast<int>(s.pass(port(), 10)));
  TEST_ASSERT_FALSE(s.holding());
  TEST_ASSERT_EQUAL(1u, s.dropped());
}

// A send that fails on a writable socket (a big frame cut by the 100 ms send timeout): the client is closed at once,
// its later messages are dropped, the others are served, every ring item goes back.
void test_a_failed_send_closes_the_client_and_the_others_are_served() {
  net.broken_fd = 3;
  put(3, "a");
  put(4, "b");
  put(3, "c");
  TEST_ASSERT_EQUAL(static_cast<int>(WsSender::Pass::kDrained), static_cast<int>(s.pass(port(), 0)));
  TEST_ASSERT_EQUAL(1, static_cast<int>(net.closed.size()));
  TEST_ASSERT_EQUAL(3, net.closed[0]);
  TEST_ASSERT_EQUAL(1, net.sends_to_stuck);  // tried once; "c" never written
  TEST_ASSERT_EQUAL(1, static_cast<int>(net.sent.size()));
  TEST_ASSERT_EQUAL_STRING("4:b", net.sent[0].c_str());
  TEST_ASSERT_EQUAL(2u, s.dropped());
  TEST_ASSERT_EQUAL(3, static_cast<int>(net.done));
  TEST_ASSERT_FALSE(s.holding());
}

void test_a_pass_is_bounded() {
  for (int i = 0; i < 20; ++i) put(3, "x");
  TEST_ASSERT_EQUAL(static_cast<int>(WsSender::Pass::kMore), static_cast<int>(s.pass(port(), 0)));
  TEST_ASSERT_EQUAL(cq::core::kWsPassMessages, static_cast<int>(net.sent.size()));
}

int main() {
  UNITY_BEGIN();
  RUN_TEST(test_messages_go_out_in_order);
  RUN_TEST(test_a_stuck_client_is_held_not_waited_on);
  RUN_TEST(test_a_held_message_goes_first_when_the_client_recovers);
  RUN_TEST(test_a_held_client_keeps_its_own_order);
  RUN_TEST(test_a_client_holding_more_than_it_may_is_closed);
  RUN_TEST(test_a_client_stuck_past_the_limit_is_closed_and_the_others_are_served);
  RUN_TEST(test_a_closed_client_s_held_message_is_dropped);
  RUN_TEST(test_a_failed_send_closes_the_client_and_the_others_are_served);
  RUN_TEST(test_a_pass_is_bounded);
  return UNITY_END();
}
