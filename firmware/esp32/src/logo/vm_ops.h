// The Vm's instructions, one handler each in a table indexed by OpCode (internal to src/logo).
#pragma once

#include "logo/vm.h"

namespace cq {
namespace logo {

struct VmOps {
  static void run(Vm& vm, const Instr& in);
  static void listWord(Vm& vm, Builtin b);  // vm_lists.cpp (Tank Logo LLD §28.5)
  static void iterBegin(Vm& vm, const Instr& in);  // vm_iter.cpp (LLD §28.4)
  static void iterNext(Vm& vm, const Instr& in);
  static void iterPut(Vm& vm, const Instr& in);
  static void item(Vm& vm, const Instr& in);
  static bool appendTo(Vm& vm, Value v);  // MAP / FILTER: a new last item of the result; false: 7035
  struct In;  // vm_lists.cpp
  struct Build;
  // Cells walked by a list word or a list compare: counted, and charged to the slice (Vm::kWalkPerStep).
  static void charge(Vm& vm, uint32_t cells) {
    vm.m_walked += cells;
    vm.m_slice_walk += cells;
  }
  static bool listRun(Vm& vm, Builtin b, const In& in, Build& bd, Value& out);
  static bool listInputsOk(Vm& vm, Builtin b, const In& in);
  static bool listItem(Vm& vm, const In& in, Value& out);
  static bool listCount(Vm& vm, const In& in, Value& out);

  static void halt(Vm& vm, const Instr& in);
  static void line(Vm& vm, const Instr& in);
  static void pushN(Vm& vm, const Instr& in);
  static void pushB(Vm& vm, const Instr& in);
  static void pushC(Vm& vm, const Instr& in);
  static void arg(Vm& vm, const Instr& in);
  static void op(Vm& vm, const Instr& in);
  static void sensor(Vm& vm, const Instr& in);
  static void callB(Vm& vm, const Instr& in);
  static void jmp(Vm& vm, const Instr& in);
  static void jz(Vm& vm, const Instr& in);
  static void jnz(Vm& vm, const Instr& in);
  static void loopInit(Vm& vm, const Instr& in);
  static void loopNext(Vm& vm, const Instr& in);
  static void call(Vm& vm, const Instr& in);
  static void opaqueCall(Vm& vm, const Instr& in, int16_t word);
  static void tcall(Vm& vm, const Instr& in);
  static void ret(Vm& vm, const Instr& in);
  static void retV(Vm& vm, const Instr& in);
  static void effect(Vm& vm, const Instr& in);
  static bool popArgs(Vm& vm, Effect& e);
  static void stop(Vm& vm, const Instr& in);
  static void fail(Vm& vm, const Instr& in);
  static void untilOver(Vm& vm, const Instr& in);
  static void pop(Vm& vm, const Instr& in);
  static void resume(Vm& vm, const Instr& in);

  // helpers
  static bool popNumber(Vm& vm, const char* word, int32_t& out);
  static bool popBool(Vm& vm, const char* word, bool& out);
  static void binary(Vm& vm, Op o);
  static void equality(Vm& vm, Op o);
  static void logic(Vm& vm, Op o);
  static void unary(Vm& vm, Op o);
  static void builtin1(Vm& vm, Builtin b);
  static void calc(Vm& vm, Op o, int32_t a, int32_t b);
  static void random(Vm& vm);
};

// One list word's run: the cells it builds (its result so far in hold, a root while it builds).
struct VmOps::Build {
  const Program& p;
  ListPool* pool;
  RootVisitor* roots;
  Value& hold;  // the result so far (a root)
  Value& part;  // a copy being made, before it joins the result (a root)
  bool ok = true;  // false: the pool ran out (7035)
  uint32_t walk = 0;  // cells walked beyond the counted list (MEMBER?'s nested compares), charged by listWord

  ListView view(Value v) const { return ListView(p, pool, v); }

  // A free cell {head, next}, collecting once when the pool is full; kNoCell: out of lists.
  uint32_t fresh(Value head, Value next) {
    if (!ok || pool == nullptr) return ok = false, kNoCell;
    uint32_t c = pool->alloc(head, next);
    if (c == kNoCell && roots != nullptr) {
      pool->collect(*roots);
      c = pool->alloc(head, next);
    }
    if (c == kNoCell) ok = false;
    return c;
  }
  // A new cell {head, the result so far} in front of the result.
  void cons(Value head) {
    const uint32_t c = fresh(head, hold);
    if (c != kNoCell) hold = poolRef(c);
  }
  // Items from..to of a list, in order, in front of the result: one pass, a forward copy (N10 final review I2).
  void consAll(Value list, uint32_t from = 1, uint32_t to = 0xFFFFFFFFu) {
    part = kEmptyList;
    uint32_t tail = kNoCell;
    ListCursor cur = ListCursor::at(list);
    Value x;
    for (uint32_t i = 1; i <= to && ok && cur.step(p, pool, x); ++i) {
      if (i < from) continue;
      const uint32_t c = fresh(x, kEmptyList);
      if (c == kNoCell) break;
      if (tail == kNoCell) part = poolRef(c);
      else pool->setNext(tail, poolRef(c));
      tail = c;
    }
    if (ok && tail != kNoCell) {
      pool->setNext(tail, hold);
      hold = part;
    }
    part = kEmptyList;
  }
};

}  // namespace logo
}  // namespace cq
