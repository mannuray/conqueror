// The Uno for the laptop Logo runner (bridge LLD R37.2).
#include "host/host_body.h"

#include <math.h>
#include <stdlib.h>

#include "cq_protocol.h"

namespace cq {
namespace host {
namespace {

int32_t field(const std::string& json, const char* key, int32_t fallback) {
  const std::string k = std::string("\"") + key + "\":";
  const size_t at = json.find(k);
  return at == std::string::npos ? fallback : static_cast<int32_t>(strtol(json.c_str() + at + k.size(), nullptr, 10));
}

bool acked(proto::FrameType t) {  // the bridge's frames the Uno answers with an ACK (cq_protocol.h kAck)
  switch (t) {
    case proto::FrameType::kHeartbeat:
    case proto::FrameType::kHelloAck:
    case proto::FrameType::kHelloReq:
    case proto::FrameType::kEspAck:
    case proto::FrameType::kDrive:
    case proto::FrameType::kDriveRate: return false;
    default: return true;
  }
}

}  // namespace

void HostBody::onSimTelem(const std::string& json) {
  m_yaw_cdeg = field(json, "yaw_cdeg", m_yaw_cdeg);
  const int32_t d = field(json, "distance_mm", 0);
  m_dist_mm = d <= 0 ? 65535 : static_cast<uint16_t>(d > 65000 ? 65000 : d);
  const int32_t x = field(json, "x_mm", m_x_mm), y = field(json, "y_mm", m_y_mm);
  if (m_have_pos) {  // the forward part of the move, along the heading: both tracks' counts
    const double th = m_yaw_cdeg / 100.0 * M_PI / 180.0;
    m_enc += static_cast<float>(((x - m_x_mm) * cos(th) + (y - m_y_mm) * sin(th)) * kCountsPerMm);
  }
  m_have_pos = true;
  m_x_mm = x;
  m_y_mm = y;
}

template <class Msg>
void HostBody::send(const Msg& m, uint32_t now_ms) {
  uint8_t f[proto::kMaxPayload + 5];
  const uint8_t n = proto::encode(m, f + 4);
  f[0] = proto::kSync;
  f[1] = n;
  f[2] = static_cast<uint8_t>(Msg::kType);
  f[3] = m_seq++;
  f[4 + n] = proto::crc8(f + 1, static_cast<uint8_t>(n + 3));
  m_link.onUartBytes(f, n + 5u, now_ms);
}

void HostBody::hello(uint32_t now_ms) {
  // As the Uno Lite (lite_frames.cpp): encoders, audio / LED - the bridge does TURN / MOVE / DRIVE_RATE itself.
  const uint8_t caps = (1u << static_cast<unsigned>(proto::CapBit::kEncoders)) |
                       (1u << static_cast<unsigned>(proto::CapBit::kAudioLed));
  send(proto::HelloMsg{0x0100, proto::kProtocolVersion, caps, 1, 0x1UL}, now_ms);
  m_hello_sent = true;
}

void HostBody::watch(proto::FrameType t, const core::FrameView& f) {  // what the sim needs from the bridge's frames
  if (t == proto::FrameType::kDrive) {
    proto::DriveMsg m{};
    if (proto::decode(f.payload, f.len, m)) m_forward = m.v > 0;
  } else if (t == proto::FrameType::kDriveRate) {
    proto::DriveRateMsg m{};
    if (proto::decode(f.payload, f.len, m)) m_forward = m.v > 0;
  } else if (t == proto::FrameType::kTurn || t == proto::FrameType::kMove) {
    m_motion_word = true;
  } else if (t == proto::FrameType::kStop) {
    m_forward = false;
  } else if (t == proto::FrameType::kCamSet) {
    proto::CamSetMsg m{};
    if (!proto::decode(f.payload, f.len, m)) return;
    m_pan = (900 - m.pan) / 10.0f;  // the servo's angle (0.1°, 900 centre; right / up the smaller) → from centre
    m_tilt = (900 - m.tilt) / 10.0f;
    m_cam_new = true;
  }
}

void HostBody::onFrame(const core::FrameView& f, uint32_t now_ms) {
  const auto t = static_cast<proto::FrameType>(f.type);
  if (t == proto::FrameType::kHelloReq) return hello(now_ms);
  watch(t, f);
  if (acked(t)) send(proto::AckMsg{f.seq, 0}, now_ms);
}

void HostBody::fast(uint32_t now_ms) {
  proto::TelemFastMsg t{};
  t.uno_ms = now_ms;
  int32_t yaw = m_yaw_cdeg % 36000;
  if (yaw < 0) yaw += 36000;
  t.yaw = static_cast<uint16_t>(yaw);
  t.dist_mm = m_dist_mm;
  t.enc_l = static_cast<int32_t>(lroundf(m_enc));
  t.enc_r = t.enc_l;
  if (m_forward && m_dist_mm <= m_stop_mm) t.flags |= 1u << static_cast<unsigned>(proto::FastFlagBit::kBlocked);
  send(t, now_ms);
}

void HostBody::tick(uint32_t now_ms) {
  const uint8_t* p = nullptr;
  size_t len = 0;
  while ((len = m_tx.peek(p)) != 0) {
    m_parser.feed(p, len, [&](const core::FrameView& f) { onFrame(f, now_ms); });
    m_tx.pop();
  }
  if (m_hello_sent && now_ms - m_last_fast >= kFastMs) {
    m_last_fast = now_ms;
    fast(now_ms);
  }
}

bool HostBody::camChanged(float& pan_deg, float& tilt_deg) {
  if (!m_cam_new) return false;
  m_cam_new = false;
  pan_deg = m_pan;
  tilt_deg = m_tilt;
  return true;
}

}  // namespace host
}  // namespace cq
