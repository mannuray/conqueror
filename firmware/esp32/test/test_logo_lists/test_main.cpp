// Plan N10 Task 1: the list pool (Tank Logo LLD §28.3) - cons cells, views over constant and pool lists, mark and
// sweep from the runner's roots.
#include <unity.h>

#include <initializer_list>

#include "logo/list_pool.h"

using namespace cq::logo;

namespace {
Cell g_cells[10];
ListPool g_pool(g_cells, 10);
Program g_p;

Value num(int32_t k) { return Value{VTag::kNum, k * 1000}; }

// [a b c ...] built from the end, as FPUT would.
Value build(std::initializer_list<int32_t> xs) {
  Value v = kEmptyList;
  const int32_t* p = xs.end();
  while (p != xs.begin()) {
    --p;
    const uint32_t c = g_pool.alloc(num(*p), v);
    TEST_ASSERT_NOT_EQUAL(kNoCell, c);
    v = poolRef(c);
  }
  return v;
}

struct Roots : RootVisitor {
  Value keep[4];
  uint8_t n = 0;
  void visit(ListPool& pool) override {
    for (uint8_t i = 0; i < n; ++i) pool.mark(keep[i]);
  }
};
}  // namespace

void setUp() {
  g_pool.reset();
  g_p.clear();
}
void tearDown() {}

void test_alloc_then_view_counts_and_items() {
  const Value l = build({1, 2, 3});
  ListView v(g_p, g_pool, l);
  TEST_ASSERT_EQUAL_UINT32(3, v.count());
  TEST_ASSERT_EQUAL_INT32(2000, v.item(2).n);
  TEST_ASSERT_EQUAL_INT32(1000, v.first().n);
  TEST_ASSERT_EQUAL_UINT32(2, ListView(g_p, g_pool, poolRef(g_pool.cell(cellOf(l)).next)).count());  // the rest shares cells
}

void test_collect_frees_what_no_root_holds() {
  const Value a = build({1, 2, 3});
  build({4, 5, 6});
  Roots r;
  r.keep[r.n++] = a;
  TEST_ASSERT_EQUAL_UINT32(4, g_pool.freeCells());
  TEST_ASSERT_EQUAL_UINT32(3, g_pool.collect(r));
  TEST_ASSERT_EQUAL_UINT32(7, g_pool.freeCells());
  ListView v(g_p, g_pool, a);
  TEST_ASSERT_EQUAL_UINT32(3, v.count());
  TEST_ASSERT_EQUAL_INT32(3000, v.item(3).n);
}

void test_collect_follows_nested_lists() {
  const Value inner = build({1, 2});
  const uint32_t c2 = g_pool.alloc(num(3), kEmptyList);
  const uint32_t c1 = g_pool.alloc(inner, poolRef(c2));
  Roots r;
  r.keep[r.n++] = poolRef(c1);  // [[1 2] 3]
  TEST_ASSERT_EQUAL_UINT32(0, g_pool.collect(r));
  ListView v(g_p, g_pool, poolRef(c1));
  TEST_ASSERT_EQUAL_UINT32(2, ListView(g_p, g_pool, v.first()).count());
}

void test_a_list_of_more_lists_than_the_mark_stack_still_survives() {
  static Cell big[700];
  ListPool pool(big, 700);
  Value v = kEmptyList;
  for (int i = 0; i < 300; ++i) {  // [[0] [1] ... [299]]: 300 nested heads wait at once
    const Value inner = poolRef(pool.alloc(num(i), kEmptyList));
    v = poolRef(pool.alloc(inner, v));
  }
  pool.alloc(num(9), kEmptyList);  // garbage
  struct One : RootVisitor {
    Value v;
    void visit(ListPool& p) override { p.mark(v); }
  } r;
  r.v = v;
  TEST_ASSERT_EQUAL_UINT32(1, pool.collect(r));
  TEST_ASSERT_EQUAL_UINT32(600, 700 - pool.freeCells());
}

void test_full_pool_alloc_returns_no_cell() {
  build({1, 2, 3, 4, 5, 6, 7, 8, 9, 10});
  TEST_ASSERT_EQUAL_UINT32(kNoCell, g_pool.alloc(num(1), kEmptyList));
}

void test_reset_empties_the_pool() {
  build({1, 2, 3});
  g_pool.reset();
  TEST_ASSERT_EQUAL_UINT32(10, g_pool.freeCells());
}

void test_constant_and_pool_lists_compare_equal() {
  const Value items[] = {num(1), num(2)};
  const Value k{VTag::kList, g_p.addList(items, 2)};
  const Value b = build({1, 2});
  TEST_ASSERT_TRUE(ListView(g_p, g_pool, k).equals(ListView(g_p, g_pool, b)));
  TEST_ASSERT_FALSE(ListView(g_p, g_pool, k).equals(ListView(g_p, g_pool, build({1}))));
  TEST_ASSERT_EQUAL_UINT32(2, ListView(g_p, g_pool, k).count());
  TEST_ASSERT_EQUAL_UINT32(0, ListView(g_p, g_pool, kEmptyList).count());
}

uint32_t g_fake_us = 0;
uint32_t fakeClock() { return g_fake_us += 700; }  // each reading 700 us later

void test_collections_are_counted_and_timed() {  // Plan N10 Task 5: the tank logs these after a run
  g_pool.setClock(fakeClock);
  Roots r;
  build({1, 2});
  g_pool.collect(r);
  g_pool.collect(r);
  TEST_ASSERT_EQUAL_UINT32(2, g_pool.collections());
  TEST_ASSERT_EQUAL_UINT32(700, g_pool.longestUs());
  g_pool.reset();
  TEST_ASSERT_EQUAL_UINT32(0, g_pool.collections());
  g_pool.setClock(nullptr);
}

int main(int, char**) {
  UNITY_BEGIN();
  RUN_TEST(test_alloc_then_view_counts_and_items);
  RUN_TEST(test_collect_frees_what_no_root_holds);
  RUN_TEST(test_collect_follows_nested_lists);
  RUN_TEST(test_a_list_of_more_lists_than_the_mark_stack_still_survives);
  RUN_TEST(test_full_pool_alloc_returns_no_cell);
  RUN_TEST(test_reset_empties_the_pool);
  RUN_TEST(test_constant_and_pool_lists_compare_equal);
  RUN_TEST(test_collections_are_counted_and_timed);
  return UNITY_END();
}
