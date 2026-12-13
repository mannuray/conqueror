// Tank Logo compiled program (LLD §7): instructions, constants (words and lists), your words. Filled by the
// Compiler, run by the Vm. Fixed capacities; the caller owns the storage (N3 puts it in PSRAM).
#pragma once

#include <stddef.h>
#include <stdint.h>

#include "logo/ast.h"
#include "logo/generated/words.h"

namespace cq {
namespace logo {

enum class VTag : uint8_t { kNum, kBool, kWord, kList };
struct Value {
  VTag tag = VTag::kNum;
  int32_t n = 0;  // kNum: 1/1000; kBool: 0 / 1; kWord: constant index; kList: constant index or a pool list (LLD §28.2)
};
// A kList's n (Tank Logo LLD §28.2): below kPoolBase a constant list, kPoolBase + cell a list in the pool, kEmptyN [].
constexpr int32_t kPoolBase = 0x40000000;
constexpr int32_t kEmptyN = kPoolBase - 1;
constexpr Value kEmptyList{VTag::kList, kEmptyN};
inline bool isPool(Value v) { return v.tag == VTag::kList && v.n >= kPoolBase; }
inline bool isEmptyList(Value v) { return v.tag == VTag::kList && v.n == kEmptyN; }
// A kWord's n (Tank Logo LLD §29.3): below kEndWordBase a word constant, kEndWordBase + i the generated end word i
// (ENDED's "done", "seen" …), read through Program::wordText like any word.
constexpr int32_t kEndWordBase = 0x30000000;
constexpr Value endWordValue(gen::EndWord w) { return Value{VTag::kWord, kEndWordBase + static_cast<int32_t>(w)}; }

enum class OpCode : uint8_t {
  kHalt, kLine, kPushN, kPushB, kPushC, kArg, kOp, kSensor, kCallB, kJmp, kJz, kJnz,
  kLoopInit, kLoopNext, kCall, kTCall, kRet, kRetV, kEffect, kStop, kFail, kUntilOver, kPop,
  kResume,  // pushes the result of the effect before it (kAsk: the laptop's answer)
  kIterBegin, kIterNext, kIterPut, kItem,  // MAP / FILTER / REDUCE / FOREACH (Tank Logo LLD §28.4)
  kCount
};
enum class Sensor : uint8_t { kDistance, kObstacle, kBlocked, kHeading, kTilted, kBattery, kTimer, kCaught, kEnded };
enum class Builtin : uint8_t {
  kRandom, kRemainder, kAbs, kRound, kRepcount,
  // v1.1 lists (Tank Logo LLD §28.5), run by VmLists
  kFirst, kLast, kButFirst, kButLast, kItem, kCount, kEmptyP, kMemberP, kList, kFput, kLput, kSentence, kWordP,
  kNumberP, kListP
};
constexpr bool isListWord(Builtin b) { return b >= Builtin::kFirst; }
// The template words (LLD §28.4): Instr::a of kIterBegin / kIterNext / kIterPut.
enum class IterKind : uint8_t { kMap, kFilter, kReduce, kForeach };
enum class EffectKind : uint8_t {
  kForward, kBack, kRight, kLeft, kSpeed, kWait, kLed, kBeep, kSound, kLook, kHome,
  kArc, kPivot, kPlay, kSay, kUntilStart, kTick, kGo, kHold,  // GO / HOLD: Spec 5 Revision 3
  kAsk, kSkill, kArea,  // the AI words (Tank Logo LLD §24.2); kAsk / kSkill carry AskQ / SkillKind in Effect::sub
  kLaunch,              // LAUNCH (Tank Logo LLD §26): Effect::entry is where its block's code starts
  kLookFor,             // LOOKFOR: a setting, like AREA (Tank Logo LLD §29.6)
  kCount
};
// SEE? / HOWFAR, then the engine words' questions (Tank Logo LLD §29.2); kMapFirst on: a 1 s answer, a list or an ack
enum class AskQ : uint8_t {
  kSee, kHowfar,
  kPos, kWhere, kInarea, kRemember, kMaybes, kGlimpses, kUnseen, kEdges, kFree, kWanderspot, kRuleout, kMissed
};
constexpr bool isMapAsk(AskQ q) { return q >= AskQ::kPos; }
// The game words come last (isGameWord), kFollow the last; the engine words' moves (Tank Logo LLD §29.2) before them.
enum class SkillKind : uint8_t {
  kFind, kWander, kExplore, kSetxy,
  kGoto, kGotoNear, kGotoFor, kApproach, kSpin, kLookStill, kCheck,
  kFace, kEscape, kFollow
};
constexpr bool isGameWord(SkillKind k) { return k >= SkillKind::kFace; }
// The new moves end through ENDED, never the program for not getting there (Tank Logo LLD §29.3)
constexpr bool isNewMove(SkillKind k) { return k >= SkillKind::kGoto && k <= SkillKind::kSpin; }
// "FORWARD" … ("WAIT UNTIL" for kUntilStart / kTick); `sub` picks the word of kAsk / kSkill ("SEE?", "FIND" …).
const char* effectWord(EffectKind k, uint8_t sub = 0);

// a: Op / Sensor / Builtin / EffectKind / argument count / 1 = FOREVER; n: number, constant, jump target, line,
// procedure or error code (see compiler.cpp for each instruction's use).
struct Instr {
  OpCode op = OpCode::kHalt;
  uint8_t a = 0;
  int32_t n = 0;
};

struct Const {
  VTag tag = VTag::kWord;
  uint16_t start = 0;  // kWord: text[start..+len); kList: items[start..+len)
  uint16_t len = 0;
};

struct ProcEntry {
  uint16_t entry = 0;
  uint8_t n_inputs = 0;
  bool gives_value = false;
  uint16_t name = 0;  // word constant with the name (messages)
};

class ListPool;

struct Program {
  static constexpr uint16_t kMaxCode = 2048;
  static constexpr uint16_t kMaxConsts = 256;
  static constexpr uint16_t kMaxItems = 512;
  static constexpr uint16_t kTextBytes = 4096;

  Instr code[kMaxCode];
  uint16_t n_code = 0;
  Const consts[kMaxConsts];
  uint16_t n_consts = 0;
  Value items[kMaxItems];
  uint16_t n_items = 0;
  char text[kTextBytes];
  uint16_t n_text = 0;
  ProcEntry procs[gen::kMaxProcs];
  uint8_t n_procs = 0;
  bool handles_obstacles = false;
  bool game = false;  // a game run (Tank Logo LLD §27.2): game mode on before its first motion (bridge LLD R34)
  bool ok = false;  // compiled completely (Plan N3: a failed compile is never run)
  // The pool the running program's built lists live in (LLD §28.2): set by the runner that runs it; printing and =
  // read pool lists through it. Not part of the compiled program (mutable: the runner sets it on a const program).
  mutable const ListPool* pool = nullptr;

  void clear();
  int16_t addWord(const char* s, uint16_t len);  // -1 when full
  int16_t addList(const Value* items, uint16_t n);  // -1 when full
  const char* wordText(int32_t c, uint16_t& len) const;  // a word constant or an end word (kEndWordBase)
};

// Values as text: numbers like the reads printer (2.5, -30), words as written, lists in [ ] (the outer brackets
// only when `brackets`). Bounded by cap; nested lists deeper than 8 are shown as [...].
void formatMilli(int32_t milli, char* out, size_t cap);
void valueText(const Program& p, Value v, bool brackets, char* out, size_t cap);
bool sameValue(const Program& p, Value a, Value b);  // = (words case-insensitive, lists by contents)

}  // namespace logo
}  // namespace cq
