// Plan K7 Task 3 (bridge LLD R41, review F6): LeaseSession - the one code that starts and ends a skill lease, in
// today's order (the id cleared first, ESCAPE off, the hub, skill_end, then the drive and the holder).
#include <unity.h>

#include <string>

#include "app/lease_session.h"
#include "core/skill_hub.h"
#include "fakes/fake_ports.h"

using namespace cq;

namespace {
constexpr int kServer = 7;
core::WsClients ws;
app::Replies out(ws);
core::SkillHub hub;
app::LeaseSession* lease = nullptr;
std::string trace;
bool drive_ok = true;
bool call_back = false;  // end_drive calls end() again, as the motion layer's own end does

int skillEnds() { return fakes::countTo(kServer, "\"t\":\"skill_end\""); }

app::LeasePort port() {
  app::LeasePort p;
  p.start_drive = [](int, int32_t, uint32_t, core::BridgeReason& why) {
    trace += "D ";
    why = core::BridgeReason::kBodyOffline;
    return drive_ok;
  };
  p.end_drive = [](core::EndReason why, uint32_t now) {
    trace += "E" + std::to_string(static_cast<int>(why)) + "/" + std::to_string(skillEnds()) + " ";
    if (call_back) lease->end({true, core::LeaseEnd::kEnded, core::EndReason::kDone}, now);
  };
  p.escaping = [](bool on) { trace += on ? "X1 " : "X0 "; };
  return p;
}
logo::Action escape() {
  logo::Action a;
  a.kind = logo::ActKind::kSkill;
  a.skill = logo::SkillKind::kEscape;
  return a;
}
}  // namespace

void setUp() {
  fakes::reset();
  ws = core::WsClients();
  ws.add(kServer, 0);
  hub = core::SkillHub();
  hub.onHello(kServer);
  delete lease;
  lease = new app::LeaseSession(out);
  lease->setPort(port());
  lease->setHub(&hub);
  trace.clear();
  drive_ok = true;
  call_back = false;
}
void tearDown() {}

void test_lease_session_order() {
  const logo::Action a = escape();
  core::BridgeReason why = core::BridgeReason::kBodyOffline;
  TEST_ASSERT_TRUE(lease->start({3, &a, 1}, 1000, why));
  TEST_ASSERT_TRUE(lease->live());
  TEST_ASSERT_EQUAL(hub.leaseId(), lease->id());
  TEST_ASSERT_EQUAL(1, fakes::countTo(kServer, "\"t\":\"skill_start\""));
  lease->end({true, core::LeaseEnd::kStop, core::EndReason::kStop}, 1100);
  TEST_ASSERT_EQUAL_STRING("D X1 X0 E2/1 ", trace.c_str());  // skill_end before the drive ends
  TEST_ASSERT_FALSE(lease->live());
  TEST_ASSERT_EQUAL(-1, hub.leaseId());
}

// Review Focus 1: the drive's own end calls back in - the lease ends once, one skill_end, one end_drive.
void test_a_lease_ends_once_when_its_drive_calls_back() {
  const logo::Action a = escape();
  core::BridgeReason why = core::BridgeReason::kBodyOffline;
  TEST_ASSERT_TRUE(lease->start({3, &a, 1}, 1000, why));
  call_back = true;
  lease->end({true, core::LeaseEnd::kDeadman, core::EndReason::kDeadman}, 1400);
  TEST_ASSERT_EQUAL(1, skillEnds());
  TEST_ASSERT_EQUAL_STRING("D X1 X0 E7/1 ", trace.c_str());
}

void test_a_refused_drive_is_no_lease() {
  const logo::Action a = escape();
  drive_ok = false;
  core::BridgeReason why = core::BridgeReason::kBusy;
  TEST_ASSERT_FALSE(lease->start({3, &a, 1}, 1000, why));
  TEST_ASSERT_EQUAL(core::BridgeReason::kBodyOffline, why);
  TEST_ASSERT_FALSE(lease->live());
  TEST_ASSERT_EQUAL(-1, hub.leaseId());
  TEST_ASSERT_EQUAL(0, fakes::countTo(kServer, "skill_start"));
}

void test_end_without_a_lease_does_nothing() {
  lease->end({true, core::LeaseEnd::kStop, core::EndReason::kStop}, 1000);
  TEST_ASSERT_EQUAL_STRING("", trace.c_str());
  TEST_ASSERT_EQUAL(0, skillEnds());
}

int main() {
  UNITY_BEGIN();
  RUN_TEST(test_lease_session_order);
  RUN_TEST(test_a_lease_ends_once_when_its_drive_calls_back);
  RUN_TEST(test_a_refused_drive_is_no_lease);
  RUN_TEST(test_end_without_a_lease_does_nothing);
  return UNITY_END();
}
