// Plan K7 Task 1 (review bridge-core F7): today's six lists of what each Logo action is, copied from the code as
// it stood at the base (effects.h waitsForMotion, logo_actions.cpp isMotion, motion_controller.cpp counted,
// run_parts.cpp mainOnly's list, host_bridge.cpp's sim body words, run_controller.cpp waits). Task 2's table must
// give the same row for every kind.
#include <unity.h>

#include "logo/effects.h"

using namespace cq;
using logo::ActKind;

namespace {
struct Row {
  ActKind kind;
  bool body, carried, counted, main_only, sim_body, timed;
};
// body: waitsForMotion; carried: isMotion (+ GO / HOLD); counted: needs the encoders (MOVE / ARC / PIVOT / GO);
// main_only: RunController::mainOnly's list + body (ASK RULEOUT / MISSED stays a code case); sim_body: the sim's
// refusal (body + GO, not HOLD); timed: the runner's clock waits (WAIT / TONE / TICK).
constexpr Row kToday[] = {
    {ActKind::kNone, false, false, false, false, false, false},
    {ActKind::kMove, true, true, true, true, true, false},
    {ActKind::kTurn, true, true, false, true, true, false},
    {ActKind::kArc, true, true, true, true, true, false},
    {ActKind::kPivot, true, true, true, true, true, false},
    {ActKind::kHome, true, true, false, true, true, false},
    {ActKind::kSpeed, false, false, false, true, false, false},
    {ActKind::kWait, false, false, false, false, false, true},
    {ActKind::kLed, false, false, false, false, false, false},
    {ActKind::kBeep, false, false, false, false, false, false},
    {ActKind::kSound, false, false, false, false, false, false},
    {ActKind::kTone, false, false, false, false, false, true},
    {ActKind::kLook, false, false, false, true, false, false},
    {ActKind::kLookHome, false, false, false, true, false, false},
    {ActKind::kSay, false, false, false, false, false, false},
    {ActKind::kUntilStart, false, false, false, false, false, false},
    {ActKind::kTick, false, false, false, false, false, true},
    {ActKind::kGo, false, true, true, true, true, false},
    {ActKind::kHold, false, true, false, true, false, false},
    {ActKind::kAsk, false, false, false, false, false, false},
    {ActKind::kSkill, false, false, false, true, false, false},
    {ActKind::kArea, false, false, false, true, false, false},
    {ActKind::kLaunch, false, false, false, false, false, false},
    {ActKind::kLookFor, false, false, false, true, false, false},
    {ActKind::kLibEnter, false, false, false, false, false, false},
    {ActKind::kLibLeave, false, false, false, false, false, false},
};
}  // namespace

void setUp() {}
void tearDown() {}

void test_the_rows_are_in_kind_order() {
  for (size_t i = 0; i < sizeof(kToday) / sizeof(kToday[0]); ++i) TEST_ASSERT_EQUAL(i, static_cast<size_t>(kToday[i].kind));
  TEST_ASSERT_EQUAL(static_cast<size_t>(ActKind::kLibLeave) + 1, sizeof(kToday) / sizeof(kToday[0]));
}

void test_waits_for_motion_is_today_s_body() {
  for (const Row& r : kToday) TEST_ASSERT_EQUAL_MESSAGE(r.body, logo::waitsForMotion(r.kind), "body");
}

int main() {
  UNITY_BEGIN();
  RUN_TEST(test_the_rows_are_in_kind_order);
  RUN_TEST(test_waits_for_motion_is_today_s_body);
  return UNITY_END();
}
