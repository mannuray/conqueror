// The WebSocket send pass (bridge LLD R39.3, review P2.7): the httpd task sends the link task's messages, and the same
// task receives every STOP, so a pass must never wait on a client. A client whose socket cannot take a frame now has
// its message held (in order, nothing else sent before it) and tried again on the next pass; still stuck after
// kWsStuckMs, the client is closed and the others go on. Host-tested; the ports are http_server.cpp's.
#pragma once

#include <stddef.h>
#include <stdint.h>

#include "core/ws_clients.h"

namespace cq {
namespace core {

constexpr uint32_t kWsStuckMs = 1000;       // today's limit (send_wait_timeout 1 s), now without waiting
constexpr uint32_t kWsSendTimeoutMs = 100;  // a WS socket's send timeout: the longest a frame bigger than the socket's
                                            // free space at "writable" (TCP_SNDLOWAT, 2873 B) can wait
constexpr int kWsPassMessages = 16;         // a pass's bounds (review I2)
constexpr size_t kWsPassBytes = 8 * 1024;

struct WsOut {
  int fd = -1;
  const char* data = nullptr;
  uint16_t len = 0;
  void* item = nullptr;  // the ring item it lives in
};

struct WsTxPort {
  bool (*take)(void* ctx, WsOut& out);      // the next message, without waiting; false: none
  void (*done)(void* ctx, const WsOut& m);  // the message's ring item can go (sent or dropped)
  bool (*live)(void* ctx, int fd);          // still a WebSocket session (not closed, not reused)
  bool (*writable)(void* ctx, int fd);      // the socket can take a frame now (select, no wait)
  bool (*send)(void* ctx, const WsOut& m);  // false: failed
  void (*close)(void* ctx, int fd);         // the client is closed (its kWsClose follows)
  void* ctx;
};

class WsSender {
 public:
  enum class Pass : uint8_t { kDrained, kMore, kHolding };  // kMore: bounds reached; kHolding: a stuck client's message
  Pass pass(const WsTxPort& port, uint32_t now);
  bool holding() const { return m_held; }
  uint32_t dropped() const { return m_dropped; }

 private:
  enum class Step : uint8_t { kSent, kHold, kDropped };
  bool next(const WsTxPort& port, WsOut& m);
  Step one(const WsTxPort& port, const WsOut& m, uint32_t now);
  bool stuck(const WsTxPort& port, const WsOut& m, uint32_t now);  // true: closed, the message dropped
  bool failed(int fd) const;
  void fail(const WsTxPort& port, int fd);
  void drop(const WsTxPort& port, const WsOut& m);

  WsOut m_msg;  // the held message (m_held)
  bool m_held = false;
  uint32_t m_since = 0;
  int m_failed[kMaxWsClients] = {};  // this pass's closed clients: their other messages are dropped
  size_t m_n_failed = 0;
  uint32_t m_dropped = 0;
};

}  // namespace core
}  // namespace cq
