// A list answer from the skill server (bridge LLD R35.3): skill_answer's "value":[...] read into fixed tokens on the
// link task - never into the list pool here (the runner builds its list from the tokens, Tank Logo LLD §29.4). Pure.
#pragma once

#include <stddef.h>
#include <stdint.h>

namespace cq {
namespace core {

struct WireList {
  static constexpr uint8_t kMaxToks = 64;  // 8 spots = 34 tokens, 6 glimpses [[x,y],lo,hi] = 50
  static constexpr uint8_t kMaxDepth = 3;
  enum class K : uint8_t { kOpen, kNum, kClose };
  struct Tok {
    K k;
    int32_t n;
  };
  Tok toks[kMaxToks];
  uint8_t n = 0;
  bool push(K k, int32_t v = 0);  // false when full
};

// The "value" array of a skill_answer frame (`json`, `len` bytes) into `out`: whole numbers only, at most 64 tokens,
// depth <= 3. False (out unusable) for anything else - a bad answer is never half-read.
bool parseWireList(const char* json, size_t len, WireList& out);

}  // namespace core
}  // namespace cq
