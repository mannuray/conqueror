#include "core/ws_sender.h"

namespace cq {
namespace core {

bool WsSender::holding() const {
  for (const Held& h : m_held) {
    if (h.n > 0) return true;
  }
  return false;
}

bool WsSender::failed(int fd) const {
  for (size_t i = 0; i < m_n_failed; ++i) {
    if (m_failed[i] == fd) return true;
  }
  return false;
}

void WsSender::fail(const WsTxPort& port, int fd) {
  if (m_n_failed < kMaxWsClients) m_failed[m_n_failed++] = fd;
  port.close(port.ctx, fd);
}

void WsSender::drop(const WsTxPort& port, const WsOut& m) {
  ++m_dropped;
  port.done(port.ctx, m);
}

void WsSender::dropAll(const WsTxPort& port, Held& h) {
  for (uint8_t i = 0; i < h.n; ++i) drop(port, h.q[i]);
  h.n = 0;
  h.fd = -1;
}

WsSender::Held* WsSender::heldFor(int fd) {
  for (Held& h : m_held) {
    if (h.n > 0 && h.fd == fd) return &h;
  }
  return nullptr;
}

bool WsSender::sendOne(const WsTxPort& port, const WsOut& m) {
  if (!port.send(port.ctx, m)) {  // bounded by the socket's kWsSendTimeoutMs
    fail(port, m.fd);
    drop(port, m);
    return false;
  }
  port.done(port.ctx, m);
  return true;
}

// A full socket: the message joins that client's held ones (nothing waits); one more than kWsHeldPerClient, and the
// client is closed with every message it held.
void WsSender::hold(const WsTxPort& port, const WsOut& m, uint32_t now) {
  Held* h = heldFor(m.fd);
  if (h == nullptr) {
    for (Held& free : m_held) {
      if (free.n == 0) h = &free;
    }
    if (h == nullptr) return (void)(fail(port, m.fd), drop(port, m));  // more stuck clients than slots
    h->fd = m.fd;
    h->since = now;
  }
  if (h->n >= kWsHeldPerClient) {
    fail(port, m.fd);
    drop(port, m);
    dropAll(port, *h);
    return;
  }
  h->q[h->n++] = m;
}

// A held client: its messages go while its socket takes them; no progress for kWsStuckMs, and it is closed.
// The held messages the socket takes now, from the front; a failed send closes the client and drops the rest.
// Returns how many went; the rest move to the front.
uint8_t WsSender::sendHeld(const WsTxPort& port, Held& h) {
  uint8_t sent = 0;
  while (sent < h.n && port.writable(port.ctx, h.fd)) {
    if (!sendOne(port, h.q[sent])) {
      for (uint8_t i = sent + 1; i < h.n; ++i) drop(port, h.q[i]);
      h.n = 0;
      return 0;
    }
    ++sent;
  }
  for (uint8_t i = sent; i < h.n; ++i) h.q[i - sent] = h.q[i];
  h.n = static_cast<uint8_t>(h.n - sent);
  return sent;
}

void WsSender::retry(const WsTxPort& port, Held& h, uint32_t now) {
  if (failed(h.fd) || !port.live(port.ctx, h.fd)) return dropAll(port, h);  // closed meanwhile, or the fd reused
  if (sendHeld(port, h) > 0) h.since = now;
  if (h.n > 0 && now - h.since >= kWsStuckMs) {
    fail(port, h.fd);
    dropAll(port, h);
  }
}

void WsSender::route(const WsTxPort& port, const WsOut& m, uint32_t now) {
  if (failed(m.fd) || !port.live(port.ctx, m.fd)) return drop(port, m);  // review M6: closed, or another session's
  if (heldFor(m.fd) != nullptr || !port.writable(port.ctx, m.fd)) return hold(port, m, now);  // its order kept
  sendOne(port, m);
}

WsSender::Pass WsSender::pass(const WsTxPort& port, uint32_t now) {
  m_n_failed = 0;
  for (Held& h : m_held) {
    if (h.n > 0) retry(port, h, now);
  }
  size_t bytes = 0;
  for (int n = 0; n < kWsPassMessages && bytes < kWsPassBytes; ++n) {
    WsOut m;
    if (!port.take(port.ctx, m)) return holding() ? Pass::kHolding : Pass::kDrained;
    route(port, m, now);
    bytes += m.len;
  }
  return Pass::kMore;
}

}  // namespace core
}  // namespace cq
