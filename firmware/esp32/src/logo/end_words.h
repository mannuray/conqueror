// The end words of a move (ENDED, Tank Logo LLD §29.3): the generated table gen::kEndWords, read both ways.
#pragma once

#include <string.h>

#include "logo/generated/words.h"

namespace cq {
namespace logo {

inline const char* endWordName(gen::EndWord w) {
  const uint8_t i = static_cast<uint8_t>(w);
  return i < gen::kEndWordCount ? gen::kEndWords[i] : "";
}

// True when `text` is one of the end words ("" is kNone).
inline bool endWordFrom(const char* text, gen::EndWord& out) {
  for (uint8_t i = 0; i < gen::kEndWordCount; ++i) {
    if (strcmp(text, gen::kEndWords[i]) == 0) {
      out = static_cast<gen::EndWord>(i);
      return true;
    }
  }
  return false;
}

}  // namespace logo
}  // namespace cq
