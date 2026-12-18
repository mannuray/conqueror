#include "core/etag.h"

#include <string.h>

namespace cq {
namespace core {
namespace {

const char* skipSpace(const char* p) {
  while (*p == ' ' || *p == '\t') ++p;
  return p;
}

bool endsTag(char c) { return c == '\0' || c == ',' || c == ' ' || c == '\t'; }

// One list entry at p: "*", or the tag (a weak W/ prefix compares the same - RFC 9110 weak comparison).
bool entryMatches(const char* p, const char* etag, size_t n) {
  if (*p == '*') return true;
  if (p[0] == 'W' && p[1] == '/') p += 2;
  return strncmp(p, etag, n) == 0 && endsTag(p[n]);
}

}  // namespace

bool etagMatches(const char* h, const char* etag) {
  if (h == nullptr || etag == nullptr || etag[0] == '\0') return false;
  const size_t n = strlen(etag);
  for (const char* p = skipSpace(h); *p != '\0';) {
    if (entryMatches(p, etag, n)) return true;
    const char* comma = strchr(p, ',');
    if (comma == nullptr) return false;
    p = skipSpace(comma + 1);
  }
  return false;
}

}  // namespace core
}  // namespace cq
