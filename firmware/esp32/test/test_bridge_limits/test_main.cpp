// The bridge's limits the AI engine works inside (protocol generator LLD: Bridge limits, Tank Logo LLD §34): generated from
// protocol/defs/limits.yaml. Each bridge constant is the generated one, with the value its hand copy had.
#include <unity.h>

#include "app/skill_server_controller.h"
#include "core/game_mode.h"
#include "core/keep_out.h"
#include "core/motion_config.h"
#include "core/thing_list.h"
#include "logo/thing_names.h"
#include "core/ws_clients.h"
#include "core/ws_codec.h"
#include "generated/bridge_limits.h"

void setUp() {}
void tearDown() {}

void test_the_values_did_not_change() {
  TEST_ASSERT_EQUAL(300, cq::limits::kRateDeadmanMs);
  TEST_ASSERT_EQUAL(25, cq::limits::kStreamPerS);
  TEST_ASSERT_EQUAL(200, cq::limits::kWsMessageBytes);
  TEST_ASSERT_EQUAL(24, cq::limits::kSkillThingBytes);
  TEST_ASSERT_EQUAL(48, cq::limits::kSkillThingsParts);
  TEST_ASSERT_EQUAL(30, cq::limits::kGameBlindTurnCm);
  TEST_ASSERT_EQUAL(15, cq::limits::kGameTurnCm);
  TEST_ASSERT_EQUAL(3000, cq::limits::kGameRunAwayMs);
  TEST_ASSERT_EQUAL(2, cq::limits::kGameConfirmPics);
}

void test_the_bridge_uses_them() {
  TEST_ASSERT_EQUAL(cq::limits::kRateDeadmanMs, cq::core::motion::kRateDeadmanMs);
  TEST_ASSERT_EQUAL(cq::limits::kRateDeadmanMs, cq::core::GameMode::kRunGapMs);  // the run gap is the deadman
  TEST_ASSERT_EQUAL(cq::limits::kStreamPerS, cq::core::kStreamLimitPerS);
  TEST_ASSERT_EQUAL(cq::limits::kGameBlindTurnCm, cq::core::GameMode::kBlindTurnCm);
  TEST_ASSERT_EQUAL(cq::limits::kGameRunAwayMs, cq::core::GameMode::kRunAwayMs);
  TEST_ASSERT_EQUAL(cq::limits::kGameTurnCm, cq::core::KeepOut::kTurnCm);
  TEST_ASSERT_EQUAL(cq::limits::kGameConfirmPics, cq::core::kConfirmPics);
  cq::core::WsCommand c;
  TEST_ASSERT_EQUAL(cq::limits::kSkillThingBytes + 1, sizeof c.thing);
  // the AI words and their loose names (review nit 2026-12-25)
  TEST_ASSERT_EQUAL(cq::limits::kThingWordsItems, cq::core::ThingList::kMaxWords);
  TEST_ASSERT_EQUAL(cq::limits::kThingNamesItems, cq::core::ThingList::kNameStride);
  TEST_ASSERT_EQUAL(cq::limits::kThingWordsItems, cq::logo::ThingNames::kMaxWords);
  TEST_ASSERT_EQUAL(cq::limits::kThingNamesItems, cq::logo::ThingNames::kMaxNames);
  TEST_ASSERT_EQUAL(cq::limits::kThingNameBytes, cq::logo::ThingNames::kMaxLen);
}

int main(int, char**) {
  UNITY_BEGIN();
  RUN_TEST(test_the_values_did_not_change);
  RUN_TEST(test_the_bridge_uses_them);
  return UNITY_END();
}
