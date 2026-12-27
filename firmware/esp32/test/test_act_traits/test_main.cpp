// Plan K7 Task 1 (review bridge-core F7): today's six lists of what each Logo action is, copied from the code as
// it stood at the base (effects.h waitsForMotion, logo_actions.cpp isMotion, motion_controller.cpp counted,
// run_parts.cpp mainOnly's list, host_bridge.cpp's sim body words, run_controller.cpp waits). Task 2's table must
// give the same row for every kind.
#include <unity.h>

#include "core/cam_angle.h"
#include "logo/ask_limits.h"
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

// Task 2: the table gives today's row for every kind.
void test_the_trait_table_is_today_s_six_lists() {
  for (const Row& r : kToday) {
    const logo::ActTraits& t = logo::traits(r.kind);
    TEST_ASSERT_EQUAL_MESSAGE(r.body, t.body, "body");
    TEST_ASSERT_EQUAL_MESSAGE(r.carried, t.carried, "carried");
    TEST_ASSERT_EQUAL_MESSAGE(r.counted, t.counted, "counted");
    TEST_ASSERT_EQUAL_MESSAGE(r.main_only, t.main_only, "main_only");
    TEST_ASSERT_EQUAL_MESSAGE(r.sim_body, t.sim_body, "sim_body");
    TEST_ASSERT_EQUAL_MESSAGE(r.timed, t.timed, "timed");
  }
}

// Review Focus 2: a skill sends a HOLD first; the sim must not refuse it as a body word.
void test_hold_is_carried_but_not_a_sim_body_word() {
  TEST_ASSERT_TRUE(logo::traits(ActKind::kHold).carried);
  TEST_ASSERT_FALSE(logo::traits(ActKind::kHold).sim_body);
  TEST_ASSERT_TRUE(logo::traits(ActKind::kGo).sim_body);
}

// F8: one set of question limits, the runner's and the hub's.
void test_the_question_limits_are_one() {
  TEST_ASSERT_EQUAL_UINT32(300, logo::kAskMs);
  TEST_ASSERT_EQUAL_UINT32(1000, logo::kMapAskMs);
}

// F11: one conversion - 900 at the centre, right and up the smaller angles, in 0.1 deg.
void test_cam_servo_conversion() {
  TEST_ASSERT_EQUAL_INT32(900, core::camServoDd(0));
  TEST_ASSERT_EQUAL_INT32(0, core::camServoDd(900));
  TEST_ASSERT_EQUAL_INT32(1100, core::camServoDd(-200));
  TEST_ASSERT_EQUAL_INT32(-50, core::camServoDd(950));  // the caller refuses (page) or clamps (Logo)
}

int main() {
  UNITY_BEGIN();
  RUN_TEST(test_the_rows_are_in_kind_order);
  RUN_TEST(test_waits_for_motion_is_today_s_body);
  RUN_TEST(test_the_trait_table_is_today_s_six_lists);
  RUN_TEST(test_hold_is_carried_but_not_a_sim_body_word);
  RUN_TEST(test_the_question_limits_are_one);
  RUN_TEST(test_cam_servo_conversion);
  return UNITY_END();
}
