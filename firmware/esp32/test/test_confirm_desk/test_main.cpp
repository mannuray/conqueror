// Plan K7 Task 5 (bridge LLD R41, review F9): ConfirmDesk - the one desk a change waits at for the tank's button,
// shared by the WiFi, calibration and settings controllers.
#include <unity.h>

#include "app/confirm_desk.h"
#include "fakes/fake_ports.h"

using namespace cq;

namespace {
core::WsClients ws;
app::Replies out(ws);
app::ConfirmDesk* desk = nullptr;

core::PendingChange change(int fd, core::ChangeKind k) {
  core::PendingChange c;
  c.fd = fd;
  c.id = 5;
  c.kind = k;
  return c;
}
bool has(int fd, const char* needle) { return fakes::countTo(fd, needle) > 0; }
}  // namespace

void setUp() {
  fakes::reset();
  ws = core::WsClients();
  ws.add(3, 0);
  ws.add(4, 0);
  delete desk;
  desk = new app::ConfirmDesk(out);
}
void tearDown() {}

void test_a_change_waits_and_one_press_takes_it() {
  desk->ask(change(3, core::ChangeKind::kWifiMode), 1000);
  TEST_ASSERT_TRUE(has(3, "\"t\":\"confirm\""));
  TEST_ASSERT_EQUAL(core::ButtonAction::kConfirm, desk->press(1100));
  core::PendingChange got;
  TEST_ASSERT_TRUE(desk->take(got));
  TEST_ASSERT_EQUAL(core::ChangeKind::kWifiMode, got.kind);
  TEST_ASSERT_FALSE(desk->take(got));
}

void test_another_clients_change_is_refused_busy() {
  desk->ask(change(3, core::ChangeKind::kWifiMode), 1000);
  desk->ask(change(4, core::ChangeKind::kSetting), 1001);
  TEST_ASSERT_TRUE(has(4, "BUSY"));
  core::PendingChange got;
  desk->press(1100);
  TEST_ASSERT_TRUE(desk->take(got));
  TEST_ASSERT_EQUAL(3, got.fd);
}

void test_a_double_press_with_nothing_waiting_toggles() {
  TEST_ASSERT_EQUAL(core::ButtonAction::kNone, desk->press(1000));
  TEST_ASSERT_EQUAL(core::ButtonAction::kToggleWifi, desk->press(1500));
}

void test_a_closed_client_drops_its_change() {
  desk->ask(change(3, core::ChangeKind::kSetting), 1000);
  desk->dropClient(3);
  core::PendingChange got;
  TEST_ASSERT_FALSE(desk->take(got));
}

void test_a_change_expires_after_30_s() {
  desk->ask(change(3, core::ChangeKind::kSetting), 1000);
  desk->tick(1000 + 29999);
  TEST_ASSERT_FALSE(has(3, "confirm_expired"));
  desk->tick(1000 + 30001);
  TEST_ASSERT_TRUE(has(3, "confirm_expired"));
  core::PendingChange got;
  TEST_ASSERT_FALSE(desk->take(got));
}

int main() {
  UNITY_BEGIN();
  RUN_TEST(test_a_change_waits_and_one_press_takes_it);
  RUN_TEST(test_another_clients_change_is_refused_busy);
  RUN_TEST(test_a_double_press_with_nothing_waiting_toggles);
  RUN_TEST(test_a_closed_client_drops_its_change);
  RUN_TEST(test_a_change_expires_after_30_s);
  return UNITY_END();
}
