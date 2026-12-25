#include "core/ws_sender.h"

namespace cq {
namespace core {

bool WsSender::next(const WsTxPort& port, WsOut& m) {
  if (m_held) {
    m = m_msg;
    return true;
  }
  return port.take(port.ctx, m);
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
  m_held = false;
  port.done(port.ctx, m);
}

// A full socket: hold the message (the pass ends, nothing waits); still full kWsStuckMs after the hold began, the
// client is closed and the pass goes on with the others.
bool WsSender::stuck(const WsTxPort& port, const WsOut& m, uint32_t now) {
  if (!m_held) {
    m_msg = m;
    m_held = true;
    m_since = now;
    return false;
  }
  if (now - m_since < kWsStuckMs) return false;
  fail(port, m.fd);
  drop(port, m);
  return true;
}

WsSender::Step WsSender::one(const WsTxPort& port, const WsOut& m, uint32_t now) {
  if (failed(m.fd) || !port.live(port.ctx, m.fd)) {  // review M6: closed meanwhile, or the fd is another session's
    drop(port, m);
    return Step::kDropped;
  }
  if (!port.writable(port.ctx, m.fd)) return stuck(port, m, now) ? Step::kDropped : Step::kHold;
  m_held = false;
  if (!port.send(port.ctx, m)) {  // bounded by the socket's kWsSendTimeoutMs
    fail(port, m.fd);
    drop(port, m);
    return Step::kDropped;
  }
  port.done(port.ctx, m);
  return Step::kSent;
}

WsSender::Pass WsSender::pass(const WsTxPort& port, uint32_t now) {
  m_n_failed = 0;
  size_t bytes = 0;
  for (int n = 0; n < kWsPassMessages && bytes < kWsPassBytes; ++n) {
    WsOut m;
    if (!next(port, m)) return Pass::kDrained;
    if (one(port, m, now) == Step::kHold) return Pass::kHolding;
    bytes += m.len;
  }
  return Pass::kMore;
}

}  // namespace core
}  // namespace cq
