// Every frame to the Uno that waits for its answer, in one queue (bridge LLD R15.5). STOP keeps BodyLink's urgent
// slot (resent until the Uno's ACK); its waiters are answered here. One request in flight at a time.
#pragma once

#include <stddef.h>
#include <stdint.h>

#include "app/replies.h"
#include "core/acked_ops.h"
#include "core/body_link.h"
#include "core/frame_tx.h"

namespace cq {
namespace app {

class UnoChannel {
 public:
  UnoChannel(core::BodyLink& link, core::FrameTx& tx, Replies& out) : m_link(link), m_tx(tx), m_out(out) {}
  bool request(const core::AckedOp& op) { return m_ops.push(op); }  // false: 8 queued - the caller nacks BUSY
  void waitStop(int fd, int32_t id, uint32_t now);  // the STOP already went (urgent slot): answer fd when the Uno acks it
  // R39.4: a socket's open (an answer kept for it is sent now) and its close (its waiters are dropped: a new socket on
  // the same fd never gets an old id's answer). An answer for a socket not yet open is kept kStopKeepMs from its STOP.
  void onClientOpen(int fd);
  void onClientClose(int fd);
  static constexpr uint32_t kStopKeepMs = core::kStopResendMs * core::kStopMaxSends;  // the STOP's resend window
  void onAck(uint8_t seq, uint8_t status);
  void onStopResult(uint8_t status);
  void onSettingValue(uint8_t id, int32_t value);
  void onBodyOffline();  // every queued / in-flight request with a client: BODY_OFFLINE, dropped
  void tick(uint32_t now);  // send the next request; the 600 ms backstop (BodyLink's 200 ms timeout comes as onAck)
  void stopForOta();        // R14: the link stops only for OTA; every waiter answered
  // Plan N3: the answer to a request of the running Logo program (fd core::kLogoClient): 0 = OK, else the Uno's
  // ack_status, or kLogoTimeout / kLogoOffline when no answer came.
  static constexpr uint8_t kLogoTimeout = 0xFE, kLogoOffline = 0xFD;
  void setLogoDone(void (*done)(uint8_t status)) { m_logo_done = done; }
  // R34: the answer to game mode's ENVELOPE, and whether it was the game's (CHILD_PLAY) or the clearing one (C2).
  void setGameDone(void (*done)(uint8_t status, bool on)) { m_game_done = done; }
  core::BodyLink& link() { return m_link; }
  const core::BodyLink& link() const { return m_link; }
  bool empty() const { return m_ops.empty(); }
  size_t freeSlots() const { return m_ops.freeSlots(); }

 private:
  struct Waiter {
    int fd;
    int32_t id;
    uint32_t at;     // when its STOP came
    uint8_t status;  // the Uno's answer, kept while `held` (the socket was not open yet)
    bool held;
  };
  static constexpr size_t kMaxStopWaiters = 2 * core::kMaxWsClients;  // review M8

  bool send(const core::AckedOp& op, uint32_t now, uint8_t& seq);
  bool sendUi(const core::AckedOp& op, uint32_t now, uint8_t& seq);
  void backstop(uint32_t now);
  void answerAll(core::BridgeReason r);  // the in-flight request and every queued one, then empty
  bool logo(const core::AckedOp& op, uint8_t status);  // true: the program's request, answered through its sink
  bool game(const core::AckedOp& op, uint8_t status);  // true: game mode's ENVELOPE, answered through its sink
  bool internal(const core::AckedOp& op, uint8_t status);  // the program's or the game's: answered, true
  void answerStop(const Waiter& w);
  void dropWaiter(size_t i);
  void expireKept(uint32_t now);

  core::BodyLink& m_link;
  core::FrameTx& m_tx;
  Replies& m_out;
  core::AckedOps m_ops;
  Waiter m_stop_waiters[kMaxStopWaiters] = {};
  size_t m_stop_n = 0;
  void (*m_logo_done)(uint8_t status) = nullptr;
  void (*m_game_done)(uint8_t status, bool on) = nullptr;
};

}  // namespace app
}  // namespace cq
