// The WebSocket send pass (bridge LLD R39.3, review P2.7): the httpd task sends the link task's messages, and the same
// task receives every STOP, so a pass must never wait on a client. A client whose socket cannot take a frame now has
// its messages held (in its own order; the other clients go on) and tried again on the next pass; still stuck
// after kWsStuckMs, or holding more than kWsHeldPerClient, the client is closed. Host-tested; the ports are http_server.cpp's.
#pragma once

#include <stddef.h>
#include <stdint.h>

#include "core/ws_clients.h"

namespace cq {
namespace core {

constexpr uint32_t kWsStuckMs = 1000;       // today's limit (send_wait_timeout 1 s), now without waiting
constexpr uint32_t kWsSendTimeoutMs = 100;  // a WS socket's send timeout: the longest a frame bigger than the socket's
                                            // free space at "writable" (TCP_SNDLOWAT, 2873 B) can wait
constexpr int kWsHeldPerClient = 16;        // a stuck client may hold this many; one more and it is closed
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
  enum class Pass : uint8_t { kDrained, kMore, kHolding };  // kMore: bounds reached; kHolding: a stuck client's messages
  Pass pass(const WsTxPort& port, uint32_t now);
  bool holding() const;
  uint32_t dropped() const { return m_dropped; }

 private:
  // One stuck client's messages, in its order (deep review 2026-12-25: only that client waits, the others go on).
  struct Held {
    int fd = -1;
    WsOut q[kWsHeldPerClient];
    uint8_t n = 0;
    uint32_t since = 0;  // when it last made no progress
  };
  void retry(const WsTxPort& port, Held& h, uint32_t now);
  uint8_t sendHeld(const WsTxPort& port, Held& h);
  void route(const WsTxPort& port, const WsOut& m, uint32_t now);
  bool sendOne(const WsTxPort& port, const WsOut& m);  // false: failed, the client closed and m dropped
  Held* heldFor(int fd);
  void hold(const WsTxPort& port, const WsOut& m, uint32_t now);
  void dropAll(const WsTxPort& port, Held& h);
  bool failed(int fd) const;
  void fail(const WsTxPort& port, int fd);
  void drop(const WsTxPort& port, const WsOut& m);

  Held m_held[kMaxWsClients];
  int m_failed[kMaxWsClients] = {};  // this pass's closed clients: their other messages are dropped
  size_t m_n_failed = 0;
  uint32_t m_dropped = 0;
};

}  // namespace core
}  // namespace cq
