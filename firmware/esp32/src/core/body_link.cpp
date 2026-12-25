#include "core/body_link.h"

namespace cq {
namespace core {

template <class Msg>
bool BodyLink::emit(const Msg& m, uint8_t seq, Lane lane) {
  uint8_t frame[proto::kMaxPayload + 5];
  const uint8_t n = proto::encode(m, frame + 4);
  if (n == proto::kEncodeError || n > proto::kMaxPayload) return false;
  frame[0] = proto::kSync;
  frame[1] = n;
  frame[2] = static_cast<uint8_t>(Msg::kType);
  frame[3] = seq;
  frame[4 + n] = proto::crc8(frame + 1, static_cast<uint8_t>(n + 3));
  const bool ok = lane == Lane::kUrgent ? m_tx.pushUrgent(frame, n + 5u)
                 : lane == Lane::kMotion ? m_tx.push(frame, n + 5u, ChunkClass::kMotion)
                                         : m_tx.push(frame, n + 5u);
  if (ok) ++m_stats.frames_tx;
  return ok;
}

template <class Msg>
bool BodyLink::decodeCounted(const FrameView& f, Msg& m) {
  if (proto::decode(f.payload, f.len, m)) return true;
  ++m_stats.bad_decode;
  return false;
}

void BodyLink::startMaster(uint32_t now_ms) {
  m_master = true;
  m_hs = HandshakeState::kWaitHello;
  m_incompatible_reported = false;
  m_last_hb_ms = now_ms;
  m_last_req_ms = now_ms;
  emitNext(proto::HeartbeatMsg{now_ms});
  emitNext(proto::HelloReqMsg{});
}

// A deliberate stop (last web client gone, OTA): not a lost body, so no kBodyOffline (review M11).
void BodyLink::stopMaster() {
  m_master = false;
  m_hs = HandshakeState::kIdle;
  m_cam_pending = false;
}

// Master duties: heartbeat, an Uno gone silent, HELLO_REQ until synced.
void BodyLink::masterStep(uint32_t now_ms) {
  if (now_ms - m_last_hb_ms >= kHeartbeatMs) {
    m_last_hb_ms = now_ms;
    emitNext(proto::HeartbeatMsg{now_ms});
  }
  if (m_hs == HandshakeState::kSynced && now_ms - m_last_rx_ms >= kUnoSilentMs) {
    m_hs = HandshakeState::kWaitHello;  // Uno gone or rebooting: start over with HELLO_REQ
    pushEvent({LinkEventKind::kBodyOffline, 0, 0, 0, 0, 0});
    m_last_req_ms = now_ms - kHelloRetryMs;
  }
  if (m_hs != HandshakeState::kSynced && now_ms - m_last_req_ms >= kHelloRetryMs) {
    m_last_req_ms = now_ms;
    emitNext(proto::HelloReqMsg{});
  }
}

// STOP is resent until the Uno's ACK, kStopMaxSends times at most.
void BodyLink::stopResend(uint32_t now_ms) {
  if (m_stop_sends == 0 || now_ms - m_stop_last_ms < kStopResendMs) return;
  if (m_stop_sends >= kStopMaxSends) {
    m_stop_sends = 0;
    pushEvent({LinkEventKind::kStopResult, 0, m_stop_seq, kStatusTimeout, 0, 0});
    return;
  }
  m_stop_last_ms = now_ms;
  sendStopFrame();
}

void BodyLink::step(uint32_t now_ms) {
  if (m_master) masterStep(now_ms);
  stopResend(now_ms);
  if (m_cam_pending && now_ms - m_cam_sent_ms >= kAckTimeoutMs) {
    m_cam_pending = false;
    pushEvent({LinkEventKind::kAckResult, 0, m_cam_seq, kStatusTimeout, 0, 0});
  }
}

void BodyLink::onUartBytes(const uint8_t* data, size_t len, uint32_t now_ms, uint64_t now_us) {
  m_rx_us = now_us;
  m_parser.feed(data, len, [this, now_ms](const FrameView& f) { onFrame(f, now_ms); });
}

void BodyLink::onAckFrame(const FrameView& f) {
  proto::AckMsg a{};
  if (!decodeCounted(f, a)) return;
  if (m_stop_sends != 0 && a.ack_seq == m_stop_seq) {
    m_stop_sends = 0;
    pushEvent({LinkEventKind::kStopResult, 0, a.ack_seq, a.status, 0, 0});
  } else if (m_cam_pending && a.ack_seq == m_cam_seq) {
    m_cam_pending = false;
    pushEvent({LinkEventKind::kAckResult, 0, a.ack_seq, a.status, 0, 0});
  }
}

void BodyLink::onTelemFrame(const FrameView& f) {
  if (f.type == static_cast<uint8_t>(proto::FrameType::kTelemFast)) {
    const uint32_t last_uno_ms = m_snap.fast.uno_ms;
    if (!decodeCounted(f, m_snap.fast)) return;
    // R19: a real Uno restart (its clock went back) starts its heading again - anchor there. A HELLO alone does
    // not: the Uno also sends one after a link hiccup, with its heading running on (final review I1).
    if (m_snap.fast_valid && m_snap.fast.uno_ms < last_uno_ms) m_heading.reset();
    m_snap.yaw_raw = m_snap.fast.yaw;  // R19: everyone downstream reads the corrected heading
    m_heading.apply(m_snap.yaw_raw, m_snap.fast.yaw_rate, m_snap.fast.yaw, m_snap.fast.yaw_rate);
    m_snap.fast_valid = true;
    m_snap.fast_bus_us = m_rx_us;
    ++m_snap.fast_count;
    return;
  }
  if (!decodeCounted(f, m_snap.slow)) return;
  m_snap.slow_valid = true;
  ++m_snap.slow_count;
}

void BodyLink::onEventFrame(const FrameView& f, uint32_t now_ms) {
  proto::EventMsg e{};
  if (!decodeCounted(f, e)) return;
  pushEvent({LinkEventKind::kUnoEvent, e.kind, f.seq, 0, e.a, e.b});
  if (e.kind != static_cast<uint8_t>(proto::EventKind::kSelftest)) return;
  m_self_test.seen = true;  // Plan O
  m_self_test.mask = static_cast<uint8_t>(e.a);
  m_self_test.locked = e.b != 0;
  m_self_test.at_ms = now_ms;
}

void BodyLink::onSettingValueFrame(const FrameView& f) {  // Plan M: the settings page asked (SETTING_GET)
  proto::SettingValueMsg m{};
  if (!decodeCounted(f, m)) return;
  const uint32_t u = static_cast<uint32_t>(m.value);
  pushEvent({LinkEventKind::kSettingValue, m.id, f.seq, 0, static_cast<int16_t>(u & 0xFFFFu), static_cast<int16_t>(u >> 16)});
}

void BodyLink::onResetRequest(const FrameView& f) {
  if (!m_master) return;
  const proto::EspAckMsg ack{f.seq, static_cast<uint8_t>(proto::AckStatus::kUnavailable)};
  emitNext(ack);
  pushEvent({LinkEventKind::kResetRequest, f.type, f.seq, 0, 0, 0});
}

void BodyLink::onFrame(const FrameView& f, uint32_t now_ms) {
  m_last_rx_ms = now_ms;
  ++m_stats.frames_rx;
  switch (static_cast<proto::FrameType>(f.type)) {
    case proto::FrameType::kHello: {
      proto::HelloMsg h{};
      if (decodeCounted(f, h)) onHello(h);
      break;
    }
    case proto::FrameType::kAck: onAckFrame(f); break;
    case proto::FrameType::kTelemFast:
    case proto::FrameType::kTelemSlow: onTelemFrame(f); break;
    case proto::FrameType::kEvent: onEventFrame(f, now_ms); break;
    case proto::FrameType::kSettingValue: onSettingValueFrame(f); break;
    case proto::FrameType::kWifiResetReq:
    case proto::FrameType::kAdminResetReq: onResetRequest(f); break;
    default: break;  // CAL_*: unused (the bench tool was retired, design-notes §74)
  }
}

void BodyLink::onHello(const proto::HelloMsg& h) {
  m_hello = HelloInfo{true, h.fw, h.proto, h.caps, h.reset_reason, h.commit};
  if (!m_master) return;  // idle (no web client): the bridge stays silent
  if (h.proto != proto::kProtocolVersion) {
    m_hs = HandshakeState::kIncompatible;
    if (!m_incompatible_reported) {
      m_incompatible_reported = true;
      pushEvent({LinkEventKind::kBodyOffline, 1, 0, 0, h.proto, 0});
    }
    return;
  }
  const bool was_synced = m_hs == HandshakeState::kSynced;
  emitNext(proto::HelloAckMsg{proto::kProtocolVersion});
  emitNext(proto::OwnerHintMsg{static_cast<uint8_t>(m_hint)});
  m_hs = HandshakeState::kSynced;
  m_incompatible_reported = false;
  pushEvent({was_synced ? LinkEventKind::kBodyRestarted : LinkEventKind::kBodyOnline, 0, 0, 0, 0, 0});
}

bool BodyLink::sendDrive(int8_t v, int8_t w, proto::Source src) {
  if (!synced()) return false;
  if (m_gate != nullptr && !m_gate(m_gate_ctx, v, w, src)) v = w = 0;  // R34: held / clamped by game mode
  return emitNext(proto::DriveMsg{static_cast<uint8_t>(src), v, w}, Lane::kMotion);
}

bool BodyLink::sendEnvelope(uint8_t speed_cap, uint8_t accel_cap, uint8_t lock_bits, uint32_t now_ms,
                            uint8_t& seq_out) {
  return sendAcked(proto::EnvelopeMsg{speed_cap, accel_cap, lock_bits}, now_ms, seq_out);
}

bool BodyLink::sendCamJoy(int8_t x, int8_t y, bool active) {
  if (!synced()) return false;
  return emitNext(proto::CamJoyMsg{x, y, static_cast<uint8_t>(active ? 1 : 0)}, Lane::kMotion);
}

bool BodyLink::sendCamHome(uint32_t now_ms, uint8_t& seq_out) { return sendAcked(proto::CamHomeMsg{}, now_ms, seq_out); }

bool BodyLink::sendSound(uint8_t sound_id, uint32_t now_ms, uint8_t& seq_out) {
  return sendAcked(proto::SoundMsg{sound_id}, now_ms, seq_out);
}

bool BodyLink::sendCamLock(bool on, uint32_t now_ms, uint8_t& seq_out) {
  return sendAcked(proto::CamLockMsg{static_cast<uint8_t>(on ? 1 : 0)}, now_ms, seq_out);
}

bool BodyLink::sendAudioMode(uint8_t mode, uint32_t now_ms, uint8_t& seq_out) {
  return sendAcked(proto::AudioModeMsg{mode}, now_ms, seq_out);
}

bool BodyLink::sendLed(uint8_t mode, uint8_t r, uint8_t g, uint8_t b, uint16_t period_ms, uint16_t duration_ms,
                       uint32_t now_ms, uint8_t& seq_out) {
  return sendAcked(proto::LedMsg{mode, r, g, b, period_ms, duration_ms}, now_ms, seq_out);
}

bool BodyLink::sendTone(const uint16_t* hz, const uint16_t* ms, uint8_t n, uint32_t now_ms, uint8_t& seq_out) {
  proto::ToneMsg m{};
  m.n = n > 10 ? 10 : n;
  for (uint8_t i = 0; i < m.n; ++i) m.notes[i] = proto::ToneNotesItem{hz[i], ms[i]};
  return sendAcked(m, now_ms, seq_out);
}

bool BodyLink::sendCamSet(int16_t pan_dd, int16_t tilt_dd, uint32_t now_ms, uint8_t& seq_out) {
  return sendAcked(proto::CamSetMsg{pan_dd, tilt_dd, 60}, now_ms, seq_out);  // speed 60 = 120 °/s (Lite: its own)
}

bool BodyLink::sendSettingGet(uint8_t id, uint32_t now_ms, uint8_t& seq_out) {
  return sendAcked(proto::SettingGetMsg{id}, now_ms, seq_out);
}

bool BodyLink::sendSettingSet(uint8_t id, int32_t value, uint32_t now_ms, uint8_t& seq_out) {
  return sendAcked(proto::SettingSetMsg{id, value}, now_ms, seq_out);
}

bool BodyLink::sendCalibrate(uint8_t op, uint8_t script, uint32_t now_ms, uint8_t& seq_out) {
  return sendAcked(proto::CalibrateMsg{op, script, 0, 0}, now_ms, seq_out);
}

bool BodyLink::sendSettingsSave(uint32_t now_ms, uint8_t& seq_out) {
  return sendAcked(proto::SettingsSaveMsg{}, now_ms, seq_out);
}

void BodyLink::setOwnerHint(proto::OwnerHintValue hint) {
  m_hint = hint;
  if (synced()) emitNext(proto::OwnerHintMsg{static_cast<uint8_t>(hint)});
}

uint8_t BodyLink::sendStop(uint32_t now_ms) {
  m_stop_seq = m_next_seq++;
  m_stop_sends = 0;
  m_stop_last_ms = now_ms;
  sendStopFrame();
  return m_stop_seq;
}

void BodyLink::sendStopFrame() {
  // STOP is accepted by the Uno from any source in any state, so it goes out even before sync.
  // A full urgent slot (previous STOP still being written) also counts as an attempt.
  emit(proto::StopMsg{static_cast<uint8_t>(proto::Source::kHuman)}, m_stop_seq, Lane::kUrgent);
  ++m_stop_sends;
}

void BodyLink::pushEvent(const LinkEvent& ev) {
  if (m_ev_count == kEventSlots) {  // full: drop the oldest
    m_ev_head = (m_ev_head + 1) % kEventSlots;
    --m_ev_count;
  }
  m_events[(m_ev_head + m_ev_count) % kEventSlots] = ev;
  ++m_ev_count;
}

bool BodyLink::popEvent(LinkEvent& ev) {
  if (m_ev_count == 0) return false;
  ev = m_events[m_ev_head];
  m_ev_head = (m_ev_head + 1) % kEventSlots;
  --m_ev_count;
  return true;
}

}  // namespace core
}  // namespace cq
