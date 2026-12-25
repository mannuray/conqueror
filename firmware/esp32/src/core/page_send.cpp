#include "core/page_send.h"

#include <stdio.h>

namespace cq {
namespace core {

PageRoute routePage(bool unchanged, size_t body_len, bool writable) {
  if (unchanged) return PageRoute::kNotModified;
  return body_len <= kPageInlineMax && writable ? PageRoute::kInPlace : PageRoute::kWorker;
}

bool PageSlots::take() {
  uint8_t n = m_used.load();
  do {
    if (n >= m_cap) return false;
  } while (!m_used.compare_exchange_weak(n, static_cast<uint8_t>(n + 1)));
  return true;
}

void PageSlots::give() {
  uint8_t n = m_used.load();
  do {
    if (n == 0) return;  // a give without a take never wraps
  } while (!m_used.compare_exchange_weak(n, static_cast<uint8_t>(n - 1)));
}

size_t pageHeader(char* out, size_t cap, const PageBody& body) {
  const int n = snprintf(out, cap,
                         "HTTP/1.1 200 OK\r\nContent-Type: %s\r\nContent-Length: %u\r\nCache-Control: no-cache\r\n"
                         "ETag: %s\r\n%s\r\n",
                         body.type, static_cast<unsigned>(body.len), body.etag,
                         body.gzip ? "Content-Encoding: gzip\r\n" : "");
  return n > 0 && static_cast<size_t>(n) < cap ? static_cast<size_t>(n) : 0;
}

PageSender::Result PageSender::send(const PageTxPort& port, const PageBody& body) {
  char header[kPageHeaderMax];
  const size_t n = pageHeader(header, sizeof header, body);
  if (n == 0) return Result::kFailed;
  m_start = m_progress = port.now(port.ctx);
  const Result r = sendAll(port, header, n);
  if (r != Result::kSent) return r;
  return sendAll(port, reinterpret_cast<const char*>(body.data), body.len);
}

// Each send call waits at most the socket's send timeout (1 s): a partial count is progress, a timeout is not.
// Unsigned differences, so a millis() wrap is no timeout.
PageSender::Result PageSender::sendAll(const PageTxPort& port, const char* buf, size_t len) {
  size_t off = 0;
  while (off < len) {
    const int n = port.send(port.ctx, buf + off, len - off);
    const uint32_t now = port.now(port.ctx);
    if (n < 0) return Result::kFailed;
    if (n > 0) {
      off += static_cast<size_t>(n);
      m_progress = now;
    }
    if (off >= len) break;
    if (now - m_progress >= kPageStallMs) return Result::kStalled;
    if (now - m_start >= kPageTotalMs) return Result::kTooSlow;
  }
  return Result::kSent;
}

void finishPage(const PageFinishPort& port, PageSender::Result r) {
  if (r != PageSender::Result::kSent) port.shut(port.ctx);
  port.give(port.ctx);
  port.complete(port.ctx);
}

const char* pageResultName(PageSender::Result r) {
  switch (r) {
    case PageSender::Result::kSent:
      return "sent";
    case PageSender::Result::kStalled:
      return "stalled";
    case PageSender::Result::kTooSlow:
      return "too slow";
    case PageSender::Result::kFailed:
      return "failed";
  }
  return "?";
}

}  // namespace core
}  // namespace cq
