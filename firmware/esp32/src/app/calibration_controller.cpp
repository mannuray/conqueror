// The calibration controller (bridge LLD R41): today's calibration code, moved from SettingsController unchanged.
#include "app/calibration_controller.h"

#include "core/heading_scale.h"
#include "ports/motion_store.h"

namespace cq {
namespace app {

void CalibrationController::onCalib(int fd, int32_t id, const core::WsCommand& c, uint32_t now) {
  core::PendingChange ch;
  ch.fd = fd;
  ch.id = id;
  if (c.calib_reset >= 0) {  // Plan M: reset to the default - confirmed by the tank's button
    ch.kind = core::ChangeKind::kCalibReset;
    ch.calib_what = static_cast<uint8_t>(c.calib_reset);
    return m_desk.ask(ch, now);
  }
  if (!c.has_cpm && !c.has_gyro_scale && !c.has_game_cap) return m_h.send_calib(fd);
  if (m_h.driver_fd() != fd) return m_out.nack(fd, id, core::BridgeReason::kNotOwner);  // Plan O (§91)
  if (m_h.motion_active()) return m_out.nack(fd, id, core::BridgeReason::kBusy);
  ch.kind = core::ChangeKind::kCalibSet;
  ch.calib_what = c.has_game_cap ? 3 : (c.has_gyro_scale ? 2 : 0);  // one value per message (R34, R19 first)
  ch.cpm = c.cpm;
  ch.gyro = c.gyro_scale;
  ch.game_cap = c.game_cap;
  m_desk.ask(ch, now);
}

void CalibrationController::apply(const core::PendingChange& ch) {
  if (ch.kind == core::ChangeKind::kCalibSet) applySet(ch);
  if (ch.kind == core::ChangeKind::kCalibReset) applyReset(ch);
}

// Plan O: checked again now - no primitive may be running (the save itself is not motion).
void CalibrationController::applySet(const core::PendingChange& ch) {
  if (ch.calib_what == 2) return applyGyroScale(ch, ch.gyro);
  if (ch.calib_what == 3) return applyGameCap(ch);
  if (m_h.motion_active() || m_h.set_cpm == nullptr || !m_h.set_cpm(ch.cpm)) {
    m_out.nack(ch.fd, ch.id, core::BridgeReason::kBusy);
    return;
  }
  m_out.to(ch.fd, core::jsonConfirmed(m_out.buf(), m_out.cap(), core::changeName(ch.kind)));
  m_h.send_calib(ch.fd);
}

// R34: save the game's speed cap (the track % measured for ~25 cm/s) and hand it to game mode.
void CalibrationController::applyGameCap(const core::PendingChange& ch) {
  if (m_h.motion_active() || !ports::saveGameCap(ch.game_cap)) {
    m_out.nack(ch.fd, ch.id, core::BridgeReason::kBusy);
    return;
  }
  if (m_h.set_game_cap != nullptr) m_h.set_game_cap(ch.game_cap);
  m_out.to(ch.fd, core::jsonConfirmed(m_out.buf(), m_out.cap(), core::changeName(ch.kind)));
  m_h.send_calib(ch.fd);
}

// R19: the gyro scale saved and handed to the heading correction (set, or reset to no correction).
void CalibrationController::applyGyroScale(const core::PendingChange& ch, uint16_t scale_e4) {
  if (m_h.motion_active() || m_h.set_gyro_scale == nullptr || !m_h.set_gyro_scale(scale_e4)) {
    m_out.nack(ch.fd, ch.id, core::BridgeReason::kBusy);
    return;
  }
  m_out.to(ch.fd, core::jsonConfirmed(m_out.buf(), m_out.cap(), core::changeName(ch.kind)));
  m_h.send_calib(ch.fd);
}

void CalibrationController::applyReset(const core::PendingChange& ch) {
  if (ch.calib_what == 2) return applyGyroScale(ch, core::kGyroScaleDefault);
  if (ch.calib_what == 0 && m_h.reset_cpm != nullptr) m_h.reset_cpm();
  if (ch.calib_what != 0 && m_h.reset_roll != nullptr) m_h.reset_roll();  // R18.2: the turn coast with it
  m_out.to(ch.fd, core::jsonConfirmed(m_out.buf(), m_out.cap(), core::changeName(ch.kind)));
  m_h.send_calib(ch.fd);
}

}  // namespace app
}  // namespace cq
