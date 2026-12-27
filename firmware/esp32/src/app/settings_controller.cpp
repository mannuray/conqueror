#include "app/settings_controller.h"

#include <stdio.h>
#include <string.h>

#include "ports/log_out.h"
#include "ports/system_control.h"

namespace cq {
namespace app {
namespace {

bool settingReadable(uint8_t id) { return id == 1 || id == 11 || id == 12 || id == 66 || id == 27 || id == 28; }
constexpr uint8_t kTrackBalanceId = 66;  // spec 02 §F5
bool isCameraTrim(uint8_t id) { return id == 27 || id == 28; }  // pan_trim / tilt_trim (R23)
// The settings a page may change (with the tank's button), each in its range.
bool settingWritable(uint8_t id, int32_t v) {
  if (id == kTrackBalanceId) return v >= -100 && v <= 100;
  return isCameraTrim(id) && v >= -300 && v <= 300;
}

}  // namespace

uint32_t SettingsController::tankMs() const {
  return m_link.snapshot().fast_valid ? m_link.snapshot().fast.uno_ms : 0;
}

void SettingsController::onSetting(int fd, int32_t id, const core::WsCommand& c, uint32_t now) {
  if (!settingReadable(c.setting_id)) {
    m_out.nack(fd, id, core::BridgeReason::kInvalidCommand);
    return;
  }
  if (!c.has_value) {  // read: SETTING_GET -> SETTING_VALUE
    core::AckedOp op;
    op.kind = core::AckedOp::Kind::kSettingGet;
    op.a = c.setting_id;
    op.fd = fd;
    op.id = id;
    if (!m_h.queue_op(op)) m_out.nack(fd, id, core::BridgeReason::kBusy);
    return;
  }
  if (c.try_only) return onTry(fd, id, c);
  if (!settingWritable(c.setting_id, c.value)) {
    m_out.nack(fd, id, core::BridgeReason::kInvalidCommand);
    return;
  }
  core::PendingChange ch;
  ch.kind = core::ChangeKind::kSetting;
  ch.fd = fd;
  ch.id = id;
  ch.setting_id = c.setting_id;
  ch.value = c.value;
  m_desk.ask(ch, now);
}

// R23: a camera trim tried live - SETTING_SET alone (the Uno's RAM, a restart forgets it), no button; the camera
// stick's rule: only the driver while someone drives. Acked after the Uno's ACK.
void SettingsController::onTry(int fd, int32_t id, const core::WsCommand& c) {
  if (!isCameraTrim(c.setting_id) || !settingWritable(c.setting_id, c.value)) {
    m_out.nack(fd, id, core::BridgeReason::kInvalidCommand);
    return;
  }
  if (m_h.ota()) {
    m_out.nack(fd, id, core::BridgeReason::kBusy);
    return;
  }
  const int driver = m_h.driver_fd();
  if (driver >= 0 && driver != fd) {
    m_out.nack(fd, id, core::BridgeReason::kNotOwner);
    return;
  }
  core::AckedOp op;
  op.kind = core::AckedOp::Kind::kSettingSet;
  op.a = c.setting_id;
  op.value = c.value;
  op.fd = fd;
  op.id = id;
  if (!m_h.queue_op(op)) m_out.nack(fd, id, core::BridgeReason::kBusy);
}

void SettingsController::onRestart(int fd, int32_t id, uint32_t now) {
  if (m_h.ota() || m_h.motion_active()) {
    m_out.nack(fd, id, core::BridgeReason::kBusy);
    return;
  }
  m_out.ack(fd, id);
  m_restart_at = now + 500;
  ports::logLine("bridge: restart asked by %s", m_out.clients().name(fd));
  m_log.add(core::LogKind::kRestart, 0, 0, m_out.clients().name(fd), tankMs(), now);
}

void SettingsController::onCommand(int fd, int32_t id, const core::WsCommand& c, uint32_t now) {
  if (c.kind == core::WsCmdKind::kSetting) return onSetting(fd, id, c, now);
  if (c.kind == core::WsCmdKind::kRestart) return onRestart(fd, id, now);
}

// R37.1: the developer switch - set at once (a test setting, no button), the driver only, never under a running
// program, never without the library's image.
void SettingsController::onLogoLib(int fd, int32_t id, bool on) {
  if (m_h.driver_fd() != fd) return m_out.nack(fd, id, core::BridgeReason::kNotOwner);
  if (m_h.logo_running != nullptr && m_h.logo_running()) return m_out.nack(fd, id, core::BridgeReason::kBusy);
  if (m_h.set_logo_lib == nullptr || !m_h.set_logo_lib(on)) {
    return m_out.nack(fd, id, core::BridgeReason::kUnavailable);
  }
  m_out.to(fd, core::jsonConfirmed(m_out.buf(), m_out.cap(), "logo_lib"));
  const core::WsClients& ws = m_out.clients();  // every open page shows the switch as it now is
  for (size_t i = 0; i < ws.count(); ++i) m_h.send_calib(ws.fdAt(i));
}

void SettingsController::applySetting(const core::PendingChange& ch) {
  if (m_h.free_slots() < 3) {  // final review I1: SET + SAVE + GET go together or not at all
    m_out.nack(ch.fd, ch.id, core::BridgeReason::kBusy);
    return;
  }
  core::AckedOp set;
  set.kind = core::AckedOp::Kind::kSettingSet;
  set.a = ch.setting_id;
  set.value = ch.value;
  core::AckedOp save;
  save.kind = core::AckedOp::Kind::kSettingsSave;
  core::AckedOp get;  // the reply shows what the Uno stored
  get.kind = core::AckedOp::Kind::kSettingGet;
  get.a = ch.setting_id;
  get.fd = ch.fd;
  get.id = ch.id;
  // Review 2: a guard - today every push runs on the link task right after the free_slots check above, so none can
  // be refused. Should one ever be, the page hears BUSY, never "confirmed"; a SET already queued then holds in the
  // Uno's RAM until it restarts (not saved), and a refused GET leaves a saved value unread - re-read the settings.
  if (!m_h.queue_op(set) || !m_h.queue_op(save) || !m_h.queue_op(get)) {
    m_out.nack(ch.fd, ch.id, core::BridgeReason::kBusy);
    return;
  }
  m_out.to(ch.fd, core::jsonConfirmed(m_out.buf(), m_out.cap(), core::changeName(ch.kind)));
}

void SettingsController::applyChange(core::PendingChange& ch) {
  switch (ch.kind) {
    case core::ChangeKind::kCalibSet: case core::ChangeKind::kCalibReset: m_calib.apply(ch); break;
    case core::ChangeKind::kSetting: applySetting(ch); break;
    case core::ChangeKind::kNone: break;
    default: m_wifi.apply(ch); break;
  }
  memset(ch.pass, 0, sizeof(ch.pass));
}

void SettingsController::onButtonPress(uint32_t now) {
  core::PendingChange ch;
  switch (m_desk.press(now)) {
    case core::ButtonAction::kConfirm:
      if (!m_desk.take(ch)) break;
      ports::logLine("settings: %s confirmed on the tank", core::changeName(ch.kind));
      applyChange(ch);
      break;
    case core::ButtonAction::kToggleWifi: m_wifi.toggle(); break;
    default: break;
  }
}

void SettingsController::tick(uint32_t now) {
  m_desk.tick(now);
  m_wifi.tick(now);
  if (m_restart_at != 0 && static_cast<int32_t>(now - m_restart_at) >= 0) {
    m_restart_at = 0;
    ports::systemRestart();  // does not return on the tank
  }
}

}  // namespace app
}  // namespace cq
