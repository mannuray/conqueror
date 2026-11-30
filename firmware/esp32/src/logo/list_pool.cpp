// Tank Logo LLD §28.3: the list pool (see list_pool.h).
#include "logo/list_pool.h"

namespace cq {
namespace logo {

void ListPool::reset() {
  m_free = kNoCell;
  for (uint32_t i = m_n; i > 0; --i) {
    m_cells[i - 1].head = Value{};
    m_cells[i - 1].next = m_free;
    m_free = i - 1;
  }
  m_free_n = m_n;
  m_sp = 0;
  m_overflow = false;
  m_collections = 0;
  m_longest_us = 0;
}

uint32_t ListPool::alloc(Value head, Value next) {
  if (m_free == kNoCell) return kNoCell;
  const uint32_t c = m_free;
  m_free = m_cells[c].next & ~kMarkBit;
  --m_free_n;
  m_cells[c].head = head;
  m_cells[c].next = isPool(next) ? cellOf(next) : kNoCell;
  return c;
}

void ListPool::push(uint32_t c) {
  if (m_sp < kStack) m_stack[m_sp++] = c;
  else m_overflow = true;
}

// A list's cells along `next`, marked in a loop; a nested pool list in a head waits on the stack.
void ListPool::mark(Value v) {
  if (!isPool(v)) return;
  push(cellOf(v));
  drain();
}

void ListPool::drain() {
  while (m_sp > 0) {
    uint32_t c = m_stack[--m_sp];
    while (c != kNoCell && !marked(c)) {
      m_cells[c].next |= kMarkBit;
      if (isPool(m_cells[c].head)) push(cellOf(m_cells[c].head));
      c = m_cells[c].next & ~kMarkBit;
    }
  }
}

uint32_t ListPool::collect(RootVisitor& roots) {
  const uint32_t t0 = m_clock != nullptr ? m_clock() : 0;
  const uint32_t freed = sweepAfter(roots);
  if (m_clock != nullptr) {
    const uint32_t dt = m_clock() - t0;
    if (dt > m_longest_us) m_longest_us = dt;
  }
  ++m_collections;
  return freed;
}

uint32_t ListPool::sweepAfter(RootVisitor& roots) {
  const uint32_t was_free = m_free_n;
  m_sp = 0;
  m_overflow = false;
  roots.visit(*this);
  while (m_overflow) {  // the stack filled: every marked cell's children again, until nothing new is pushed
    m_overflow = false;
    for (uint32_t c = 0; c < m_n; ++c) {
      if (!marked(c)) continue;
      const uint32_t next = m_cells[c].next & ~kMarkBit;
      if (next != kNoCell && !marked(next)) push(next);
      if (isPool(m_cells[c].head) && !marked(cellOf(m_cells[c].head))) push(cellOf(m_cells[c].head));
      drain();
    }
  }
  m_free = kNoCell;
  m_free_n = 0;
  for (uint32_t i = m_n; i > 0; --i) {
    Cell& cell = m_cells[i - 1];
    if ((cell.next & kMarkBit) != 0) {
      cell.next &= ~kMarkBit;
      continue;
    }
    cell.next = m_free;  // its head is never read again until alloc writes it (one PSRAM write less per cell)
    m_free = i - 1;
    ++m_free_n;
  }
  return m_free_n - was_free;
}

uint32_t ListView::count() const {
  if (isEmptyList(m_v)) return 0;
  if (!isPool(m_v)) return m_p.consts[m_v.n].len;
  uint32_t n = 0;
  for (uint32_t c = cellOf(m_v); c != kNoCell; c = m_pool->cell(c).next) ++n;
  return n;
}

Value ListView::item(uint32_t n) const {
  if (!isPool(m_v)) return m_p.items[m_p.consts[m_v.n].start + n - 1];
  uint32_t c = cellOf(m_v);
  for (uint32_t i = 1; i < n; ++i) c = m_pool->cell(c).next;
  return m_pool->cell(c).head;
}

Value ListView::rest(ListPool& pool) const {
  if (isPool(m_v)) {
    const uint32_t next = m_pool->cell(cellOf(m_v)).next;
    return next == kNoCell ? kEmptyList : poolRef(next);
  }
  const uint32_t n = count();
  Value v = kEmptyList;
  for (uint32_t i = n; i > 1; --i) {
    const uint32_t c = pool.alloc(item(i), v);
    if (c == kNoCell) {
      const_cast<ListView*>(this)->rest_failed = true;
      return kEmptyList;
    }
    v = poolRef(c);
  }
  return v;
}

bool ListView::equals(const ListView& o) const {
  const uint32_t n = count();
  if (n != o.count()) return false;
  for (uint32_t i = 1; i <= n; ++i) {
    if (!sameAny(m_p, m_pool, item(i), o.item(i))) return false;
  }
  return true;
}

bool sameAny(const Program& p, const ListPool* pool, Value a, Value b) {
  if (a.tag == VTag::kList && b.tag == VTag::kList) {
    if (!isPool(a) && !isPool(b) && !isEmptyList(a) && !isEmptyList(b)) return sameValue(p, a, b);  // constants
    return ListView(p, pool, a).equals(ListView(p, pool, b));
  }
  return sameValue(p, a, b);
}

}  // namespace logo
}  // namespace cq
