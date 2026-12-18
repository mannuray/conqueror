#pragma once
#include <stdint.h>

#include "domain/comms/frame_writer.h"
#include "generated/cq_protocol.h"

namespace cq {

// The TX side of both Uno firmwares (review U7b): one buffer, a frame encoded straight into it, and the link's room
// checked before a sequence number is spent - a refused frame leaves the writer as it was, so the next try (the
// same item, kept queued by the caller) goes out with the same seq. Link is a type with
//   static uint8_t txFree();  static bool write(const uint8_t* data, uint8_t len);
// (port::link::Port on the board, a fake in host tests): a template, so no virtual and no pointer call.
template <typename Link>
class FrameTx {
 public:
  static constexpr uint8_t kOverhead = 5;  // sync, len, type, seq ... crc
  // The payload goes here (encode in place), then send().
  uint8_t* payload() { return m_buf + 4; }

  // Frames the n bytes at payload(); false (and ++dropped) when the link has no room for the whole frame.
  bool send(FrameWriter& w, uint8_t type, uint8_t n, uint16_t& dropped) {
    const uint8_t total = static_cast<uint8_t>(n + kOverhead);
    if (Link::txFree() < total) {
      ++dropped;
      return false;
    }
    w.build(type, payload(), n, m_buf);  // copies the payload onto itself: no second buffer
    return Link::write(m_buf, total);
  }

  template <typename Msg>
  bool sendMsg(FrameWriter& w, const Msg& m, uint16_t& dropped) {
    const uint8_t n = proto::encode(m, payload());
    if (n == proto::kEncodeError) return false;
    return send(w, static_cast<uint8_t>(Msg::kType), n, dropped);
  }

 private:
  uint8_t m_buf[proto::kMaxPayload + kOverhead];
};

}  // namespace cq
