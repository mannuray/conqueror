// Page bodies off the httpd task (bridge LLD R40, design-notes §318). The httpd task receives every STOP, so it never
// sends a page body that could wait on a phone: a 304 has no body, a small body that a writable socket takes at once
// is sent in place, anything else goes to a page worker through an async request copy. Host-tested; the ports are
// net/web_routes.cpp's.
#pragma once

#include <stddef.h>
#include <stdint.h>

#include <atomic>

namespace cq {
namespace core {

// Header block + body under lwIP's "writable" guarantee (TCP_SNDLOWAT, 2873 B free): sent in place, never waits.
constexpr size_t kPageInlineMax = 2048;
constexpr size_t kPageHeaderMax = 256;
constexpr uint32_t kPageStallMs = 3000;   // no byte taken for this long: the phone stopped reading, give up
constexpr uint32_t kPageTotalMs = 15000;  // a whole page (38 KB) within this, or give up (a dribbling phone)
// Page jobs in flight (waiting + being sent). Each holds one of port 80's 6 sockets out of the LRU purge; with the
// one /logo job, 3 async sessions at most, so a purge always finds a socket to close (R40.3).
constexpr uint8_t kPageJobsMax = 2;

enum class PageRoute : uint8_t { kNotModified, kInPlace, kWorker };

// Decided on the httpd task: `unchanged` = If-None-Match names the asset's tag; `writable` = a zero-wait select()
// says the socket can take kPageInlineMax bytes now.
PageRoute routePage(bool unchanged, size_t body_len, bool writable);

// The admission bound: the httpd task takes a slot before the async copy, the worker gives it back when done
// (every path). Full: the request is answered 503 at once.
class PageSlots {
 public:
  explicit PageSlots(uint8_t cap) : m_cap(cap) {}
  bool take();
  void give();
  uint8_t used() const { return m_used.load(); }

 private:
  const uint8_t m_cap;
  std::atomic<uint8_t> m_used{0};
};

struct PageBody {
  const char* type = "";
  const char* etag = "";
  bool gzip = false;
  const uint8_t* data = nullptr;
  size_t len = 0;
};

// The 200 header block, as httpd_resp_send writes it (status, Content-Type, Content-Length, then our headers).
// Returns its length; 0 when it does not fit.
size_t pageHeader(char* out, size_t cap, const PageBody& body);

struct PageTxPort {
  int (*send)(void* ctx, const char* buf, size_t len);  // > 0: bytes taken; 0: none within the socket's timeout;
                                                        // < 0: the socket failed
  uint32_t (*now)(void* ctx);                           // ms
  void* ctx;
};

// One page body on the worker: header, then the body in as many partial sends as the phone takes, bounded by
// kPageStallMs without progress and kPageTotalMs in all.
class PageSender {
 public:
  enum class Result : uint8_t { kSent, kStalled, kTooSlow, kFailed };
  Result send(const PageTxPort& port, const PageBody& body);

 private:
  Result sendAll(const PageTxPort& port, const char* buf, size_t len);
  uint32_t m_start = 0;
  uint32_t m_progress = 0;  // the last time a byte was taken
};

const char* pageResultName(PageSender::Result r);

// How a worker ends a page (deep review 2026-12-26 I1). A body cut short: the socket is shut down while the worker
// still owns the session (not in httpd's select, not purgeable, its number not reusable), so httpd finds it dead and
// deletes it itself - no close queued by fd after the hand-back, which could land on a new client given the same
// number (a WebSocket carrying STOP) or be lost when the ctrl queue is full. The slot is freed before the hand-back,
// so a request httpd reads at once is not refused 503.
struct PageFinishPort {
  void (*shut)(void* ctx);      // shutdown(fd, SHUT_RDWR)
  void (*give)(void* ctx);      // the slot back
  void (*complete)(void* ctx);  // httpd_req_async_handler_complete (frees the request)
  void* ctx;
};
void finishPage(const PageFinishPort& port, PageSender::Result r);

}  // namespace core
}  // namespace cq
