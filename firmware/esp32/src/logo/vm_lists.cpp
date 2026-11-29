// Tank Logo v1.1 list words (LLD §28.5), built-in reporters run by the Vm. A word's inputs stay on the stack while
// it builds (they are roots), its half-built result in Vm::m_hold; the stack's inputs are dropped at the end.
#include <stdio.h>

#include "logo/vm_ops.h"

namespace cq {
namespace logo {
namespace {

const char* const kNames[] = {"FIRST", "LAST",  "BUTFIRST", "BUTLAST",  "ITEM",  "COUNT",  "EMPTY?", "MEMBER?",
                              "LIST",  "FPUT",  "LPUT",     "SENTENCE", "WORD?", "NUMBER?", "LIST?"};
const char* nameOf(Builtin b) { return kNames[static_cast<uint8_t>(b) - static_cast<uint8_t>(Builtin::kFirst)]; }
uint8_t inputsOf(Builtin b) {
  switch (b) {
    case Builtin::kItem: case Builtin::kMemberP: case Builtin::kList: case Builtin::kFput: case Builtin::kLput:
    case Builtin::kSentence: return 2;
    default: return 1;
  }
}

Value num(int32_t n) { return Value{VTag::kNum, n}; }
Value boolean(bool b) { return Value{VTag::kBool, b ? 1 : 0}; }

}  // namespace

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

namespace {
using Build = VmOps::Build;

bool isList(Value v) { return v.tag == VTag::kList; }

// The word's list input must be a list (7012), and a word that takes an item needs one (7036).
bool needsList(Builtin b) {
  return b != Builtin::kList && b != Builtin::kSentence && b != Builtin::kWordP && b != Builtin::kNumberP &&
         b != Builtin::kListP && b != Builtin::kCount;
}
bool builds(Builtin b) {
  return b == Builtin::kList || b == Builtin::kFput || b == Builtin::kLput || b == Builtin::kSentence;
}
bool takesItem(Builtin b) {
  return b == Builtin::kFirst || b == Builtin::kLast || b == Builtin::kButFirst || b == Builtin::kButLast;
}

}  // namespace

// The inputs, as the word sees them: x the first, y the second, list the one it reads as a list.
struct VmOps::In {
  Value x, y, list;
  uint32_t count;
};

namespace {
using In = VmOps::In;

// FIRST LAST BUTFIRST BUTLAST: taking a list apart.
Value takeApart(Build& bd, Builtin b, const In& in) {
  switch (b) {
    case Builtin::kFirst: return bd.view(in.list).item(1);
    case Builtin::kLast: return bd.view(in.list).item(in.count);
    case Builtin::kButFirst:
      if (isPool(in.list)) {
        const uint32_t next = bd.pool->cell(cellOf(in.list)).next;
        return next == kNoCell ? kEmptyList : poolRef(next);
      }
      bd.consAll(in.list, 2);
      return bd.hold;
    default: bd.consAll(in.list, 1, in.count - 1); return bd.hold;  // BUTLAST
  }
}

// LIST FPUT LPUT SENTENCE: building a new list (the last item first).
Value build(Build& bd, Builtin b, const In& in) {
  switch (b) {
    case Builtin::kList: bd.cons(in.y); bd.cons(in.x); break;
    case Builtin::kFput:
      if (isPool(in.list)) bd.hold = in.list;
      else bd.consAll(in.list);
      bd.cons(in.x);
      break;
    case Builtin::kLput: bd.cons(in.x); bd.consAll(in.list); break;
    default:  // SENTENCE: the two values joined into one flat list
      if (isList(in.y)) bd.consAll(in.y);
      else bd.cons(in.y);
      if (isList(in.x)) bd.consAll(in.x);
      else bd.cons(in.x);
  }
  return bd.hold;
}

// EMPTY? MEMBER? WORD? NUMBER? LIST?: questions.
Value ask(const Build& bd, Builtin b, const In& in) {
  switch (b) {
    case Builtin::kEmptyP: return boolean(in.count == 0);
    case Builtin::kWordP: return boolean(in.x.tag == VTag::kWord);
    case Builtin::kNumberP: return boolean(in.x.tag == VTag::kNum);
    case Builtin::kListP: return boolean(isList(in.x));
    default: {  // MEMBER?
      const ListView v = bd.view(in.list);
      for (uint32_t i = 1; i <= in.count; ++i) {
        if (sameAny(bd.p, bd.pool, in.x, v.item(i))) return boolean(true);
      }
      return boolean(false);
    }
  }
}

void lineArg(const Vm& vm, char* out, size_t cap) { snprintf(out, cap, "%u", static_cast<unsigned>(vm.line())); }

}  // namespace

// ITEM n list: 7012 for a non-number, 7037 beyond the end; false when it ended the run.
bool VmOps::listItem(Vm& vm, const In& in, Value& out) {
  if (in.x.tag != VTag::kNum) return vm.typeError("ITEM", "a number", in.x), false;
  const int32_t k = in.x.n / 1000;
  if (k < 1 || static_cast<uint32_t>(k) > in.count) {
    char ks[12], cs[12];
    snprintf(ks, sizeof ks, "%ld", static_cast<long>(k));
    snprintf(cs, sizeof cs, "%lu", static_cast<unsigned long>(in.count));
    const DiagArg a[] = {{"n", ks}, {"count", cs}};
    return vm.error(7037, a, 2), false;
  }
  out = ListView(*vm.m_p, vm.m_pool, in.list).item(static_cast<uint32_t>(k));
  return true;
}

// COUNT: a list's items, a word's letters (7012 otherwise); false when it ended the run.
bool VmOps::listCount(Vm& vm, const In& in, Value& out) {
  if (in.x.tag == VTag::kWord) {
    uint16_t len = 0;
    vm.m_p->wordText(static_cast<uint16_t>(in.x.n), len);
    out = num(len * 1000);
    return true;
  }
  if (!isList(in.x)) return vm.typeError("COUNT", "a list", in.x), false;
  out = num(static_cast<int32_t>(in.count) * 1000);
  return true;
}

// The inputs' checks before the word runs (7012 / 7036); false when it ended the run.
bool VmOps::listInputsOk(Vm& vm, Builtin b, const In& in) {
  if (needsList(b) && !isList(in.list)) return vm.typeError(nameOf(b), "a list", in.list), false;
  if (!takesItem(b) || in.count > 0) return true;
  char line[8];
  lineArg(vm, line, sizeof line);
  const DiagArg a[] = {{"word", nameOf(b)}, {"line", line}};
  return vm.error(7036, a, 2), false;
}

// One list word, its inputs checked; false when it ended the run.
bool VmOps::listRun(Vm& vm, Builtin b, const In& in, Build& bd, Value& out) {
  if (!listInputsOk(vm, b, in)) return false;
  if (takesItem(b)) out = takeApart(bd, b, in);
  else if (b == Builtin::kItem) return listItem(vm, in, out);
  else if (b == Builtin::kCount) return listCount(vm, in, out);
  else if (builds(b)) out = build(bd, b, in);
  else out = ask(bd, b, in);
  return true;
}

void VmOps::listWord(Vm& vm, Builtin b) {
  const uint8_t n = inputsOf(b);
  if (vm.m_sp < n) return (void)vm.pop();  // 7014, as any word
  In in;
  in.x = vm.m_stack[vm.m_sp - n];  // the inputs stay on the stack (roots) until the word is done
  in.y = n == 2 ? vm.m_stack[vm.m_sp - 1] : Value();
  const bool joins = b == Builtin::kList || b == Builtin::kSentence;  // they read no list input
  in.list = n == 2 && !joins ? in.y : in.x;                             // the others' list is the last input
  in.count = isList(in.list) ? ListView(*vm.m_p, vm.m_pool, in.list).count() : 0;
  vm.m_hold = kEmptyList;
  Build bd{*vm.m_p, vm.m_pool, vm.m_roots, vm.m_hold};
  Value out;
  const bool ok = listRun(vm, b, in, bd, out);
  vm.m_hold = kEmptyList;
  vm.m_sp = static_cast<uint16_t>(vm.m_sp - n);
  if (!ok) return;
  if (!bd.ok) {
    char line[8];
    lineArg(vm, line, sizeof line);
    const DiagArg a[] = {{"line", line}};
    return vm.error(7035, a, 1);
  }
  vm.push(out);
}

}  // namespace logo
}  // namespace cq
