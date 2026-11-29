// MAP / FILTER / REDUCE / FOREACH as iterator frames in the Vm (Tank Logo LLD §28.4): the template runs inline
// between ITER_NEXT and ITER_PUT, so a FOREACH step can move the tank, wait and be stopped like any statement.
#include <stdio.h>

#include "logo/vm_ops.h"

namespace cq {
namespace logo {
namespace {

const char* const kIterWords[] = {"MAP", "FILTER", "REDUCE", "FOREACH"};

// The next item of the frame's list, false at the end.
bool advance(Value list, const Program& p, const ListPool* pool, uint32_t& pos, Value& out) {
  if (isEmptyList(list)) return false;
  if (isPool(list)) {
    if (pos == kNoCell || pool == nullptr) return false;
    out = pool->cell(pos).head;
    pos = pool->cell(pos).next;
    return true;
  }
  const Const& k = p.consts[list.n];
  if (pos >= k.len) return false;
  out = p.items[k.start + pos++];
  return true;
}

void lineText(const Vm& vm, char* out, size_t cap) { snprintf(out, cap, "%u", static_cast<unsigned>(vm.line())); }

}  // namespace

// A new cell {head, acc} (acc is a root in its frame); collects once when the pool is full; false: 7035.
bool VmOps::consOnto(Vm& vm, Value head, Value& acc) {
  vm.m_hold = acc;
  Build bd{*vm.m_p, vm.m_pool, vm.m_roots, vm.m_hold};
  bd.cons(head);
  acc = vm.m_hold;
  vm.m_hold = kEmptyList;
  if (bd.ok) return true;
  char line[8];
  lineText(vm, line, sizeof line);
  const DiagArg a[] = {{"line", line}};
  vm.error(7035, a, 1);
  return false;
}

void VmOps::iterBegin(Vm& vm, const Instr& in) {
  const IterKind kind = static_cast<IterKind>(in.a);
  const char* word = kIterWords[in.a];
  const Value list = vm.pop();
  if (list.tag != VTag::kList) return vm.typeError(word, "a list", list);
  if (vm.m_ni >= Vm::kMaxIters) return vm.error(7014);
  Vm::Iter it{kind, list, isPool(list) ? cellOf(list) : 0u, Value(), kEmptyList};
  if (kind == IterKind::kReduce && !advance(it.list, *vm.m_p, vm.m_pool, it.pos, it.acc)) {  // ?1 starts as the first
    char line[8];
    lineText(vm, line, sizeof line);
    const DiagArg a[] = {{"word", word}, {"line", line}};
    return vm.error(7036, a, 2);
  }
  vm.m_iters[vm.m_ni++] = it;
}

// The next item, or the end: MAP / FILTER give their kept items in order, REDUCE its value; then past the loop.
void VmOps::iterNext(Vm& vm, const Instr& in) {
  Vm::Iter& it = vm.m_iters[vm.m_ni - 1];
  if (advance(it.list, *vm.m_p, vm.m_pool, it.pos, it.item)) return;
  if (it.kind == IterKind::kReduce) {
    if (!vm.push(it.acc)) return;
  } else if (it.kind != IterKind::kForeach) {
    Value out = kEmptyList;  // acc holds the items last first: turn it round
    for (uint32_t c = isPool(it.acc) ? cellOf(it.acc) : kNoCell; c != kNoCell; c = vm.m_pool->cell(c).next) {
      if (!consOnto(vm, vm.m_pool->cell(c).head, out)) return;
      vm.m_hold = out;  // the turned list so far stays a root (consOnto clears hold)
    }
    vm.m_hold = kEmptyList;
    if (!vm.push(out)) return;
  }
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
    if (!consOnto(vm, v, it.acc)) return;
  } else if (v.tag != VTag::kBool) {
    --vm.m_sp;
    return vm.typeError("FILTER", "TRUE or FALSE", v);
  } else if (v.n != 0 && !consOnto(vm, it.item, it.acc)) {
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
