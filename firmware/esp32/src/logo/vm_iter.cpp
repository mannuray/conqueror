// MAP / FILTER / REDUCE / FOREACH as iterator frames in the Vm (Tank Logo LLD §28.4): the template runs inline
// between ITER_NEXT and ITER_PUT, so a FOREACH step can move the tank, wait and be stopped like any statement.
#include <stdio.h>

#include "logo/vm_ops.h"

namespace cq {
namespace logo {
namespace {

const char* const kIterWords[] = {"MAP", "FILTER", "REDUCE", "FOREACH"};

void lineText(const Vm& vm, char* out, size_t cap) { snprintf(out, cap, "%u", static_cast<unsigned>(vm.line())); }

}  // namespace

// A new last item of the frame's result (built in order: acc and its tail; review M4); false: 7035.
bool VmOps::appendTo(Vm& vm, Value v) {
  Vm::Iter& it = vm.m_iters[vm.m_ni - 1];
  Build bd{*vm.m_p, vm.m_pool, vm.m_roots, vm.m_hold, vm.m_part};
  const uint32_t c = bd.fresh(v, kEmptyList);  // v is on the stack or the frame's item: a root while it collects
  if (c == kNoCell) {
    char line[8];
    lineText(vm, line, sizeof line);
    const DiagArg a[] = {{"line", line}};
    vm.error(7035, a, 1);
    return false;
  }
  if (it.tail == kNoCell) it.acc = poolRef(c);
  else vm.m_pool->setNext(it.tail, poolRef(c));
  it.tail = c;
  return true;
}

void VmOps::iterBegin(Vm& vm, const Instr& in) {
  const IterKind kind = static_cast<IterKind>(in.a);
  const char* word = kIterWords[in.a];
  const Value list = vm.pop();
  if (list.tag != VTag::kList) return vm.typeError(word, "a list", list);
  if (vm.m_ni >= Vm::kMaxIters) return vm.error(7014);
  Vm::Iter it{kind, ListCursor::at(list), Value(), kEmptyList, kNoCell};
  if (kind == IterKind::kReduce && !it.cur.step(*vm.m_p, vm.m_pool, it.acc)) {  // ?1 starts as the first item
    char line[8];
    lineText(vm, line, sizeof line);
    const DiagArg a[] = {{"word", word}, {"line", line}};
    return vm.error(7036, a, 2);
  }
  vm.m_iters[vm.m_ni++] = it;
}

// The next item, or the end: MAP / FILTER give their kept items, REDUCE its value; then past the loop.
void VmOps::iterNext(Vm& vm, const Instr& in) {
  Vm::Iter& it = vm.m_iters[vm.m_ni - 1];
  if (it.cur.step(*vm.m_p, vm.m_pool, it.item)) return;
  if (it.kind != IterKind::kForeach && !vm.push(it.acc)) return;
  --vm.m_ni;
  vm.m_pc = static_cast<uint16_t>(in.n);
}

// The template's value: MAP keeps it, FILTER keeps the item when it is TRUE, REDUCE carries it on as ?1.
void VmOps::iterPut(Vm& vm, const Instr& in) {
  Vm::Iter& it = vm.m_iters[vm.m_ni - 1];
  const IterKind kind = static_cast<IterKind>(in.a);
  if (vm.m_sp == 0) return vm.error(7014);
  const Value v = vm.m_stack[vm.m_sp - 1];  // stays on the stack (a root) until it is kept
  if (kind == IterKind::kReduce) {
    it.acc = v;
  } else if (kind == IterKind::kMap) {
    if (!appendTo(vm, v)) return;
  } else if (v.tag != VTag::kBool) {
    --vm.m_sp;
    return vm.typeError("FILTER", "TRUE or FALSE", v);
  } else if (v.n != 0 && !appendTo(vm, it.item)) {
    return;
  }
  --vm.m_sp;
}

// ? (the item), ?1 (REDUCE: the value so far), ?2 (REDUCE: the next item).
void VmOps::item(Vm& vm, const Instr& in) {
  if (vm.m_ni == 0) return vm.error(7014);
  const Vm::Iter& it = vm.m_iters[vm.m_ni - 1];
  vm.push(in.a == 1 ? it.acc : it.item);
}

}  // namespace logo
}  // namespace cq
