// Review E-B3 (design-notes §288): a page asked again with the tag it already holds gets 304 Not Modified, not its
// 25-34 KB again. Pure, host-tested; the tags come from scripts/pack_web.py (one per asset, from its bytes).
#pragma once

#include <stddef.h>

namespace cq {
namespace core {

// True when an If-None-Match header value names `etag` (a quoted tag, e.g. "\"1a2b\""): a comma list of tags, each
// maybe weak (W/"..."), or "*". Empty / null header: false.
bool etagMatches(const char* if_none_match, const char* etag);

}  // namespace core
}  // namespace cq
