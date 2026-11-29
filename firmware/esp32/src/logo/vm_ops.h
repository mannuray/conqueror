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
  static bool consOnto(Vm& vm, Value head, Value& acc);  // false: 7035
  struct In;  // vm_lists.cpp
  struct Build;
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
  static void tcall(Vm& vm, const Instr& in);
  static void ret(Vm& vm, const Instr& in);
  static void retV(Vm& vm, const Instr& in);
  static void effect(Vm& vm, const Instr& in);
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
  Value& hold;
  bool ok = true;  // false: the pool ran out (7035)

  ListView view(Value v) const { return ListView(p, pool, v); }

  // A new cell {head, the result so far}.
  void cons(Value head) {
    if (!ok) return;
    if (pool == nullptr) {
      ok = false;
      return;
    }
    uint32_t c = pool->alloc(head, hold);
    if (c == kNoCell && roots != nullptr) {
      pool->collect(*roots);
      c = pool->alloc(head, hold);
    }
    if (c == kNoCell) {
      ok = false;
      return;
    }
    hold = poolRef(c);
  }
  // Items from..to of a list, last first, into the result.
  void consAll(Value list, uint32_t from = 1, uint32_t to = 0xFFFFFFFFu) {
    const ListView v = view(list);
    const uint32_t n = v.count() < to ? v.count() : to;
    for (uint32_t i = n; i >= from && i > 0 && ok; --i) cons(v.item(i));
  }
};

}  // namespace logo
}  // namespace cq
