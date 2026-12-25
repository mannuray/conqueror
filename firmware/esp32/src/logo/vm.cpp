#include "logo/vm.h"

#include <stdio.h>

#include "logo/vm_ops.h"

namespace cq {
namespace logo {

void Vm::load(const Program& p, uint32_t seed, uint16_t entry) {
  m_p = &p;
  m_pc = entry;
  m_line = 0;
  m_sensor_read = false;
  m_rng = seed != 0 ? seed : 1;
  m_executed = 0;
  m_walked = 0;
  m_slice_walk = 0;
  m_signal = m_done = VmStatus::kYield;
  m_sp = 0;
  m_nl = 0;
  m_ni = 0;
  m_nf = 1;
  m_max_nf = 1;
  m_frames[0] = Frame{0, 0, -1, 0};
  m_error = RunError();
  m_result = Value();
  m_hold = kEmptyList;
  m_part = kEmptyList;
  m_effect_live = false;
}

void Vm::markRoots(ListPool& pool) const {
  for (uint16_t i = 0; i < m_sp; ++i) pool.mark(m_stack[i]);
  for (uint8_t i = 0; m_effect_live && i < m_effect.n && i < 3; ++i) pool.mark(m_effect.args[i]);
  pool.mark(m_result);
  pool.mark(m_hold);
  pool.mark(m_part);
  for (uint8_t i = 0; i < m_ni; ++i) {
    pool.mark(m_iters[i].cur.list);
    pool.mark(m_iters[i].item);
    pool.mark(m_iters[i].acc);
  }
}

VmStatus Vm::run(uint16_t budget, const Sensors& s) {
  if (m_done != VmStatus::kYield || m_p == nullptr) return m_done;
  m_sensors = &s;
  m_effect_live = false;  // the host has taken the last effect's inputs (they were mapped when it was asked)
  m_slice_walk = 0;
  for (uint32_t i = 0; i < budget; ++i) {
    const Instr& in = m_p->code[m_pc++];
    ++m_executed;
    VmOps::run(*this, in);
    // review 2026-12-25: a list word's walk costs budget too (kWalkPerStep cells = one instruction)
    i += m_slice_walk / kWalkPerStep;
    m_slice_walk %= kWalkPerStep;
    if (m_signal == VmStatus::kYield) continue;
    const VmStatus out = m_signal;
    m_signal = VmStatus::kYield;
    return out;
  }
  return VmStatus::kYield;
}

int32_t Vm::round() const { return m_nl > 0 ? m_loops[m_nl - 1].round : 0; }

bool Vm::push(Value v) {
  if (m_sp >= kMaxValues) {
    error(7014);
    return false;
  }
  m_stack[m_sp++] = v;
  return true;
}

Value Vm::pop() {
  if (m_sp == 0) {
    error(7014);
    return Value();
  }
  return m_stack[--m_sp];
}

void Vm::error(uint16_t code, const DiagArg* a, uint8_t n) {
  m_error.code = code;
  m_error.line = m_line;
  renderMessage(errorTemplate(code), a, n, m_error.msg, sizeof m_error.msg);
  m_done = m_signal = VmStatus::kError;
}

void Vm::fail(uint16_t code, const DiagArg* a, uint8_t n) { error(code, a, n); }

// 7012: "{word} needs {type}, but got {value}."
void Vm::typeError(const char* word, const char* type, Value got) {
  char v[48];
  valueText(*m_p, got, true, v, sizeof v);
  const DiagArg a[] = {{"word", m_word != nullptr ? m_word : word}, {"type", type}, {"value", v}};
  error(7012, a, 3);
}

void Vm::inheritInputs(const Vm& from) {
  const Frame& f = from.m_frames[from.m_nf - 1];
  if (f.proc < 0) return;
  const uint8_t n = m_p->procs[f.proc].n_inputs;
  for (uint8_t i = 0; i < n; ++i) m_stack[i] = from.m_stack[f.args_base + i];
  m_sp = n;  // frame 0's args_base is 0: :input reads them
}

void Vm::leaveFrame() {
  const Frame& f = m_frames[--m_nf];
  m_sp = f.args_base;
  m_nl = f.loop_base;
  m_ni = f.iter_base;
  m_pc = f.ret_pc;
}

}  // namespace logo
}  // namespace cq
