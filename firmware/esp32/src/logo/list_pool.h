// Tank Logo v1.1 lists (LLD §28.3): cons cells in one pool, shared by the main program and a LAUNCH part, collected
// by mark and sweep from the runner's roots when an allocation finds no free cell. ListView reads constant lists
// (the program's) and pool lists alike.
#pragma once

#include <stdint.h>

#include "logo/program.h"

namespace cq {
namespace logo {

constexpr uint32_t kNoCell = 0x3FFFFFFFu;  // alloc: the pool is full; a cell's next: the end of the list

struct Cell {
  Value head;
  uint32_t next = kNoCell;  // the next cell, kNoCell at the end; bit 31 the mark while collecting
};

inline Value poolRef(uint32_t cell) { return Value{VTag::kList, kPoolBase + static_cast<int32_t>(cell)}; }
inline uint32_t cellOf(Value v) { return static_cast<uint32_t>(v.n - kPoolBase); }

class ListPool;

// The runner's roots: every value a running part still holds (its stack, inputs, iterator frames).
class RootVisitor {
 public:
  virtual void visit(ListPool& pool) = 0;

 protected:
  ~RootVisitor() = default;
};

class ListPool {
 public:
  ListPool(Cell* cells, uint32_t n) : m_cells(cells), m_n(n) { reset(); }

  // A new cell {head, next}; next is a list value (kEmptyList or a pool list). kNoCell when full.
  uint32_t alloc(Value head, Value next);
  // Mark from the roots, sweep the rest into the free list; returns the cells freed.
  uint32_t collect(RootVisitor& roots);
  void mark(Value v);  // for RootVisitor::visit
  uint32_t freeCells() const { return m_free_n; }
  uint32_t size() const { return m_n; }
  void reset();  // a run starts: nothing outlives its run (the counts below too)
  // How often the run collected and its longest collection (the tank logs them after a run, Plan N10 Task 5).
  void setClock(uint32_t (*now_us)()) { m_clock = now_us; }
  uint32_t collections() const { return m_collections; }
  uint32_t longestUs() const { return m_longest_us; }
  const Cell& cell(uint32_t c) const { return m_cells[c]; }
  // A cell this run just allocated and still builds (a list is only ever changed while it is being made).
  void setNext(uint32_t c, Value next) { m_cells[c].next = isPool(next) ? cellOf(next) : kNoCell; }

 private:
  static constexpr uint32_t kMarkBit = 0x80000000u;
  static constexpr uint16_t kStack = 128;  // pending nested heads; on overflow the whole pool is scanned again
  void push(uint32_t c);
  void drain();
  uint32_t sweepAfter(RootVisitor& roots);  // mark from the roots, sweep; the cells freed
  bool marked(uint32_t c) const { return (m_cells[c].next & kMarkBit) != 0; }

  Cell* m_cells;
  uint32_t m_n;
  uint32_t m_free = kNoCell;
  uint32_t m_free_n = 0;
  uint32_t m_stack[kStack];
  uint16_t m_sp = 0;
  bool m_overflow = false;
  uint32_t (*m_clock)() = nullptr;
  uint32_t m_collections = 0;
  uint32_t m_longest_us = 0;
};

// One list, constant or in the pool, read the same way.
class ListView {
 public:
  ListView(const Program& p, const ListPool& pool, Value list) : m_p(p), m_pool(&pool), m_v(list) {}
  ListView(const Program& p, const ListPool* pool, Value list) : m_p(p), m_pool(pool), m_v(list) {}  // pool: null
                                                                         // when no pool list can be met
  uint32_t count() const;
  Value item(uint32_t n) const;  // 1-based; n must be 1..count()
  Value first() const { return item(1); }
  bool equals(const ListView& o) const;  // item by item, nested lists too (deeper than kMaxCompareDepth: unequal)

 private:
  const Program& m_p;
  const ListPool* m_pool;
  Value m_v;
};

// One pass along a list, constant or in the pool: step() gives each item in order (O(1) each). 12 bytes, so an
// iterator frame or a compare stack can hold many (Tank Logo LLD §28.4; N10 final review I1-I2).
struct ListCursor {
  Value list;
  uint32_t pos = 0;  // constant: the next index; pool: the next cell (kNoCell at the end)

  static ListCursor at(Value v) { return ListCursor{v, isPool(v) ? cellOf(v) : 0u}; }
  bool step(const Program& p, const ListPool* pool, Value& out);
};

constexpr uint8_t kMaxCompareDepth = 32;  // = on lists nested deeper than this: unequal (no overflow, review I1)

// = for any two values: numbers, words case-insensitive, lists item by item (constant or pool), without recursion.
bool sameAny(const Program& p, const ListPool* pool, Value a, Value b);

// One comparison that counts its work: `steps` gains one per pair of items compared, which the VM charges to its
// slice (review 2026-12-25: comparing two big lists walks both).
struct ListCompare {
  const Program& p;
  const ListPool* pool;
  uint32_t steps = 0;
  bool same(Value a, Value b);
};

}  // namespace logo
}  // namespace cq
