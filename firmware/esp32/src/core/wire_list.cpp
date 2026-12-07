// A list answer from the skill server (bridge LLD R35.3).
#include "core/wire_list.h"

#include <string.h>

namespace cq {
namespace core {

bool WireList::push(K k, int32_t v) {
  if (n >= kMaxToks) return false;
  toks[n++] = {k, v};
  return true;
}

namespace {

// The first '[' after the key "value": (the frame is one flat object; only `value` holds an array).
const char* valueArray(const char* s, const char* end) {
  static const char kKey[] = "\"value\"";
  const size_t kl = sizeof kKey - 1;
  for (const char* p = s; p + kl <= end; ++p) {
    if (memcmp(p, kKey, kl) != 0) continue;
    p += kl;
    while (p < end && (*p == ' ' || *p == ':')) ++p;
    return p < end && *p == '[' ? p : nullptr;
  }
  return nullptr;
}

// Digits at p into x (at most 10); p moves past them. False for none or too many.
bool digits(const char*& p, const char* end, int64_t& x) {
  int n = 0;
  for (; p < end && *p >= '0' && *p <= '9'; ++p, ++n) x = x * 10 + (*p - '0');
  return n > 0 && n <= 10;
}

// A whole number at p (an optional '-', digits, not followed by '.', 'e' or 'E'); p moves past it.
bool wholeNumber(const char*& p, const char* end, int32_t& v) {
  const bool neg = p < end && *p == '-';
  if (neg) ++p;
  int64_t x = 0;
  if (!digits(p, end, x)) return false;
  if (p < end && (*p == '.' || *p == 'e' || *p == 'E')) return false;  // whole numbers only
  x = neg ? -x : x;
  v = static_cast<int32_t>(x);
  return x >= INT32_MIN && x <= INT32_MAX;
}

// One token at p (after spaces and commas) into out; depth follows the brackets. False: a bad answer.
bool token(const char*& p, const char* end, uint8_t& depth, WireList& out) {
  while (p < end && (*p == ' ' || *p == ',')) ++p;
  if (p >= end) return false;
  if (*p == '[') {
    ++p;
    return ++depth <= WireList::kMaxDepth && out.push(WireList::K::kOpen);
  }
  if (*p == ']') {
    ++p;
    if (depth == 0) return false;
    --depth;
    return out.push(WireList::K::kClose);
  }
  int32_t v = 0;
  return wholeNumber(p, end, v) && out.push(WireList::K::kNum, v);
}

}  // namespace

bool parseWireList(const char* json, size_t len, WireList& out) {
  out.n = 0;
  const char* end = json + len;
  const char* p = valueArray(json, end);
  if (p == nullptr) return false;
  uint8_t depth = 0;
  do {
    if (!token(p, end, depth, out)) return false;
  } while (depth > 0);
  return true;
}

}  // namespace core
}  // namespace cq
