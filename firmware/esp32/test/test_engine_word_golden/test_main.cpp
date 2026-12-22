// Review S-B4 groundwork: every engine word's wire JSON (skill_start / skill_ask) and its Logo text, byte for byte as
// the bridge sends them today. A generated descriptor table per word (logogen) must keep every line here unchanged.
#include <stdio.h>
#include <string.h>
#include <unity.h>

#include "core/ws_json_skill.h"
#include "logo/effects.h"

using cq::logo::Action;
using cq::logo::ActKind;
using cq::logo::AskQ;
using cq::logo::SkillKind;

namespace {
char buf[512];
char text[160];

Action skillOf(SkillKind k) {
  Action a;
  a.kind = ActKind::kSkill;
  a.skill = k;
  snprintf(a.thing, sizeof a.thing, "ball");
  a.seconds = 12;
  a.cm = 45;
  a.x_cm = -30;
  a.y_cm = 120;
  a.spin_deg = -90;
  a.pan_deg = 35;
  a.ms = 1500;
  return a;
}
Action askOf(AskQ q) {
  Action a;
  a.kind = ActKind::kAsk;
  a.ask_q = q;
  snprintf(a.thing, sizeof a.thing, "ball");
  a.x_cm = 40;
  a.y_cm = -60;
  return a;
}
struct Golden {
  SkillKind k;
  const char* look_for;
  bool by_place;
  const char* wire;
  const char* text;
};
// {id 7, run 3}
const Golden kSkills[] = {
    {SkillKind::kFind, "", false, R"({"t":"skill_start","id":7,"skill":"find","thing":"ball"})", "FIND ball"},
    {SkillKind::kWander, "", false, R"({"t":"skill_start","id":7,"skill":"wander","s":12})", "WANDER 12"},
    {SkillKind::kExplore, "", false, R"({"t":"skill_start","id":7,"skill":"explore"})", "EXPLORE"},
    {SkillKind::kSetxy, "", false, R"({"t":"skill_start","id":7,"run":3,"skill":"setxy","to":[-30,120]})",
     "SETXY -30 120"},
    {SkillKind::kGoto, "", false, R"({"t":"skill_start","id":7,"run":3,"skill":"goto","to":[-30,120]})",
     "GOTO -30 120"},
    {SkillKind::kGoto, "", true, R"({"t":"skill_start","id":7,"run":3,"skill":"goto","place":"ball"})", "GOTO ball"},
    {SkillKind::kGoto, "cup", false,
     R"({"t":"skill_start","id":7,"run":3,"skill":"goto","to":[-30,120],"look_for":"cup"})", "GOTO -30 120 LOOKFOR cup"},
    {SkillKind::kGotoNear, "", false, R"({"t":"skill_start","id":7,"run":3,"skill":"goto_near","to":[-30,120],"cm":45})",
     "GOTO.NEAR -30 120 45"},
    {SkillKind::kGotoFor, "cup", false,
     R"({"t":"skill_start","id":7,"run":3,"skill":"goto_for","to":[-30,120],"s":12,"look_for":"cup"})",
     "GOTO.FOR -30 120 12 LOOKFOR cup"},
    {SkillKind::kApproach, "", false, R"({"t":"skill_start","id":7,"run":3,"skill":"approach","thing":"ball","cm":45})",
     "APPROACH ball 45"},
    {SkillKind::kSpin, "", false, R"({"t":"skill_start","id":7,"run":3,"skill":"spin","deg":-90})", "SPIN -90"},
    {SkillKind::kLookStill, "", false, R"({"t":"skill_start","id":7,"run":3,"skill":"lookstill","pan":35,"ms":1500})",
     "LOOKSTILL 35 1500"},
    {SkillKind::kCheck, "cup", false,
     R"({"t":"skill_start","id":7,"run":3,"skill":"check","thing":"ball","at":[-30,120],"look_for":"cup"})",
     "CHECK ball -30 120 LOOKFOR cup"},
    {SkillKind::kFace, "", false, R"({"t":"skill_start","id":7,"skill":"face","thing":"ball"})", "FACE ball"},
    {SkillKind::kEscape, "", false, R"({"t":"skill_start","id":7,"skill":"escape","thing":"ball","cm":45})",
     "ESCAPE ball 45"},
    {SkillKind::kFollow, "", false, R"({"t":"skill_start","id":7,"skill":"follow","thing":"ball","s":12})",
     "FOLLOW ball 12"},
};
struct AskGolden {
  AskQ q;
  const char* wire;
  const char* text;
};
const AskGolden kAsks[] = {
    {AskQ::kSee, R"({"t":"skill_ask","id":7,"q":"see?","thing":"ball"})", "SEE? ball"},
    {AskQ::kHowfar, R"({"t":"skill_ask","id":7,"q":"howfar","thing":"ball"})", "HOWFAR ball"},
    {AskQ::kPos, R"({"t":"skill_ask","id":7,"run":3,"q":"pos"})", "POS"},
    {AskQ::kWhere, R"({"t":"skill_ask","id":7,"run":3,"q":"where","thing":"ball"})", "WHERE ball"},
    {AskQ::kInarea, R"({"t":"skill_ask","id":7,"run":3,"q":"inarea?","at":[40,-60]})", "INAREA? 40 -60"},
    {AskQ::kRemember, R"({"t":"skill_ask","id":7,"run":3,"q":"remember","thing":"ball"})", "REMEMBER ball"},
    {AskQ::kMaybes, R"({"t":"skill_ask","id":7,"run":3,"q":"maybes","thing":"ball"})", "MAYBES ball"},
    {AskQ::kGlimpses, R"({"t":"skill_ask","id":7,"run":3,"q":"glimpses","thing":"ball"})", "GLIMPSES ball"},
    {AskQ::kOutside, R"({"t":"skill_ask","id":7,"run":3,"q":"outside?","thing":"ball"})", "OUTSIDE? ball"},
    {AskQ::kUnseen, R"({"t":"skill_ask","id":7,"run":3,"q":"unseen"})", "UNSEEN"},
    {AskQ::kEdges, R"({"t":"skill_ask","id":7,"run":3,"q":"edges"})", "EDGES"},
    {AskQ::kFree, R"({"t":"skill_ask","id":7,"run":3,"q":"free?","at":[40,-60]})", "FREE? 40 -60"},
    {AskQ::kWanderspot, R"({"t":"skill_ask","id":7,"run":3,"q":"wanderspot"})", "WANDERSPOT"},
    {AskQ::kRuleout, R"({"t":"skill_ask","id":7,"run":3,"q":"ruleout","at":[40,-60]})", "RULEOUT 40 -60"},
    {AskQ::kMissed, R"({"t":"skill_ask","id":7,"run":3,"q":"missed","at":[40,-60]})", "MISSED 40 -60"},
};
}  // namespace

void setUp() {}
void tearDown() {}

void test_every_skill_word_wire_and_text() {
  bool seen[static_cast<size_t>(SkillKind::kFollow) + 1] = {};
  for (const Golden& g : kSkills) {
    Action a = skillOf(g.k);
    a.by_place = g.by_place;
    snprintf(a.look_for, sizeof a.look_for, "%s", g.look_for);
    cq::core::jsonSkillStart(buf, sizeof buf, 7, a, 3);
    TEST_ASSERT_EQUAL_STRING(g.wire, buf);
    cq::logo::actionText(a, text, sizeof text);
    TEST_ASSERT_EQUAL_STRING(g.text, text);
    seen[static_cast<size_t>(g.k)] = true;
  }
  for (bool s : seen) TEST_ASSERT_TRUE_MESSAGE(s, "every SkillKind has a golden line");
}

void test_every_question_wire_and_text() {
  bool seen[static_cast<size_t>(AskQ::kMissed) + 1] = {};
  for (const AskGolden& g : kAsks) {
    Action a = askOf(g.q);
    cq::core::jsonSkillAsk(buf, sizeof buf, 7, a, 3, false);
    TEST_ASSERT_EQUAL_STRING(g.wire, buf);
    cq::logo::actionText(a, text, sizeof text);
    TEST_ASSERT_EQUAL_STRING(g.text, text);
    seen[static_cast<size_t>(g.q)] = true;
  }
  for (bool s : seen) TEST_ASSERT_TRUE_MESSAGE(s, "every AskQ has a golden line");
}

// A thing that needs escaping on the wire: escaped there, as typed in the text.
void test_a_quoted_thing_is_escaped_on_the_wire_only() {
  Action a = skillOf(SkillKind::kFind);
  snprintf(a.thing, sizeof a.thing, "red \"ball\"");
  cq::core::jsonSkillStart(buf, sizeof buf, 7, a, 3);
  TEST_ASSERT_EQUAL_STRING(R"({"t":"skill_start","id":7,"skill":"find","thing":"red \"ball\""})", buf);
}

int main(int, char**) {
  UNITY_BEGIN();
  RUN_TEST(test_every_skill_word_wire_and_text);
  RUN_TEST(test_every_question_wire_and_text);
  RUN_TEST(test_a_quoted_thing_is_escaped_on_the_wire_only);
  return UNITY_END();
}
