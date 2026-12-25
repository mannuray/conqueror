#include "app/uno_channel.h"

namespace cq {
namespace app {

// Any fd may wait (review 2026-12-25): its open may still be queued behind the STOP; Replies only sends to a client.
void UnoChannel::waitStop(int fd, int32_t id, uint32_t now) {
  if (m_stop_n < kMaxStopWaiters) {
    m_stop_waiters[m_stop_n++] = Waiter{fd, id, now, 0, false};
  } else {
    m_out.nack(fd, id, core::BridgeReason::kBusy);  // review M8: answered; the STOP was still applied
  }
}

void UnoChannel::answerStop(const Waiter& w) {
  if (w.status == 0) {
    m_out.ack(w.fd, w.id);
  } else {
    m_out.nackStatus(w.fd, w.id, w.status);
  }
}

void UnoChannel::dropWaiter(size_t i) { m_stop_waiters[i] = m_stop_waiters[--m_stop_n]; }

// R39.4: a socket that is not open yet keeps its answer (held) until its open or the end of the resend window.
void UnoChannel::onStopResult(uint8_t status) {
  for (size_t i = 0; i < m_stop_n;) {
    Waiter& w = m_stop_waiters[i];
    if (w.held) {  // answered by an earlier result: kept as it was
      ++i;
      continue;
    }
    w.status = status;
    if (!m_out.clients().contains(w.fd)) {
      w.held = true;
      ++i;
      continue;
    }
    answerStop(w);
    dropWaiter(i);
  }
}

void UnoChannel::onClientOpen(int fd) {
  for (size_t i = 0; i < m_stop_n;) {
    if (m_stop_waiters[i].fd == fd && m_stop_waiters[i].held) {
      answerStop(m_stop_waiters[i]);
      dropWaiter(i);
    } else {
      ++i;
    }
  }
}

void UnoChannel::onClientClose(int fd) {
  for (size_t i = 0; i < m_stop_n;) {
    if (m_stop_waiters[i].fd == fd) {
      dropWaiter(i);
    } else {
      ++i;
    }
  }
}

bool UnoChannel::logo(const core::AckedOp& op, uint8_t status) {
  if (op.fd != core::kLogoClient) return false;
  if (m_logo_done != nullptr) m_logo_done(status == core::kStatusTimeout ? kLogoTimeout : status);
  return true;
}

bool UnoChannel::game(const core::AckedOp& op, uint8_t status) {
  if (op.fd != core::kGameClient) return false;
  const bool on = (op.g & (1u << static_cast<uint8_t>(proto::EnvelopeFlagBit::kChildPlay))) != 0;
  if (m_game_done != nullptr) m_game_done(status == core::kStatusTimeout ? kLogoTimeout : status, on);
  return true;
}

bool UnoChannel::internal(const core::AckedOp& op, uint8_t status) { return logo(op, status) || game(op, status); }

void UnoChannel::onAck(uint8_t seq, uint8_t status) {
  core::AckedOp op;
  if (!m_ops.isCurrent(seq) || !m_ops.front(op)) return;
  if (internal(op, status)) return m_ops.done();
  if (status == 0 && op.kind == core::AckedOp::Kind::kSettingGet) return;  // review I5: answered by its VALUE
  if (op.fd >= 0 && status == 0) m_out.ack(op.fd, op.id);  // the self-test result follows as EVENT SELFTEST
  if (op.fd >= 0 && status != 0) m_out.nackStatus(op.fd, op.id, status);
  m_ops.done();
}

void UnoChannel::onSettingValue(uint8_t id, int32_t value) {
  core::AckedOp op;
  if (!m_ops.busy() || !m_ops.front(op) || op.kind != core::AckedOp::Kind::kSettingGet || op.a != id) return;
  if (op.fd >= 0) m_out.to(op.fd, core::jsonSetting(m_out.buf(), m_out.cap(), id, value));
  m_ops.done();
}

void UnoChannel::answerAll(core::BridgeReason r) {
  core::AckedOp op;
  while (m_ops.front(op)) {
    if (!internal(op, kLogoOffline) && op.fd >= 0) m_out.nack(op.fd, op.id, r);
    m_ops.done();
  }
}

void UnoChannel::onBodyOffline() { answerAll(core::BridgeReason::kBodyOffline); }

bool UnoChannel::send(const core::AckedOp& op, uint32_t now, uint8_t& seq) {
  switch (op.kind) {  // VARIANT POINT: settings requests; the page's / program's in sendUi
    case core::AckedOp::Kind::kSettingGet: return m_link.sendSettingGet(op.a, now, seq);
    case core::AckedOp::Kind::kSettingSet: return m_link.sendSettingSet(op.a, op.value, now, seq);
    case core::AckedOp::Kind::kSettingsSave: return m_link.sendSettingsSave(now, seq);
    case core::AckedOp::Kind::kSelfTest:
      return m_link.sendCalibrate(static_cast<uint8_t>(proto::CalOp::kStart),
                                  static_cast<uint8_t>(proto::CalScript::kSelfTest), now, seq);
    default: return sendUi(op, now, seq);
  }
}

bool UnoChannel::sendUi(const core::AckedOp& op, uint32_t now, uint8_t& seq) {
  switch (op.kind) {  // VARIANT POINT: light, sound, camera (the drive page's and a Logo program's)
    case core::AckedOp::Kind::kSound: return m_link.sendSound(op.a, now, seq);
    case core::AckedOp::Kind::kLed: return m_link.sendLed(op.a, op.r, op.g, op.b, op.period_ms, op.duration_ms, now, seq);
    case core::AckedOp::Kind::kCamHome: return m_link.sendCamHome(now, seq);
    case core::AckedOp::Kind::kCamLock: return m_link.sendCamLock(op.a != 0, now, seq);
    case core::AckedOp::Kind::kAudioMode: return m_link.sendAudioMode(op.a, now, seq);
    case core::AckedOp::Kind::kTone: return m_link.sendTone(op.hz, op.ms, op.n_notes, now, seq);
    case core::AckedOp::Kind::kCamSet: return m_link.sendCamSet(op.pan_dd, op.tilt_dd, now, seq);
    case core::AckedOp::Kind::kEnvelope: return m_link.sendEnvelope(op.a, op.r, op.g, now, seq);
    default: return false;
  }
}

void UnoChannel::backstop(uint32_t now) {  // the slot was reset without an answer: never stuck
  core::AckedOp op;
  if (!m_ops.busy() || !m_ops.timedOut(now)) return;
  if (m_ops.front(op) && !internal(op, kLogoTimeout) && op.fd >= 0) {
    m_out.nack(op.fd, op.id, core::BridgeReason::kTimeout);
  }
  m_ops.done();
}

void UnoChannel::expireKept(uint32_t now) {  // R39.4: a kept answer whose socket never opened
  for (size_t i = 0; i < m_stop_n;) {
    if (m_stop_waiters[i].held && now - m_stop_waiters[i].at > kStopKeepMs) {
      dropWaiter(i);
    } else {
      ++i;
    }
  }
}

void UnoChannel::tick(uint32_t now) {
  backstop(now);
  expireKept(now);
  core::AckedOp op;
  if (m_ops.busy() || m_link.ackPending() || !m_ops.front(op)) return;
  uint8_t seq = 0;
  if (send(op, now, seq)) {
    m_ops.markSent(seq, now);
  } else if (!m_link.synced()) {  // body offline: answer and drop it
    if (!internal(op, kLogoOffline) && op.fd >= 0) {
      m_out.nack(op.fd, op.id, core::BridgeReason::kBodyOffline);
    }
    m_ops.done();
  }  // synced but the frame queue is full: next tick
}

void UnoChannel::stopForOta() {
  m_link.stopMaster();
  m_tx.clear();  // drop queued ESP32 frames; a pending STOP (urgent slot) is kept
  answerAll(core::BridgeReason::kBusy);
  for (size_t i = 0; i < m_stop_n; ++i) m_out.nack(m_stop_waiters[i].fd, m_stop_waiters[i].id, core::BridgeReason::kTimeout);
  m_stop_n = 0;
}

}  // namespace app
}  // namespace cq
