// The bridge's calibration from the Settings page (bridge LLD R13, R19, R34, R41): counts per metre, the learned
// roll-on and turn coast, the gyro scale, the game's speed cap - read at once, a change or a reset waits at the
// confirm desk. MotionController owns and saves its own values (review S-B3); this only asks it.
#pragma once

#include <stdint.h>

#include "app/confirm_desk.h"
#include "app/replies.h"
#include "core/ws_codec.h"

namespace cq {
namespace app {

class CalibrationController {
 public:
  struct Hooks {
    bool (*motion_active)() = nullptr;
    int (*driver_fd)() = nullptr;
    void (*send_calib)(int fd) = nullptr;
    bool (*set_cpm)(uint16_t cpm) = nullptr;     // counts per metre: saved and in use; false = not saved
    void (*reset_cpm)() = nullptr;               // counts per metre back to the default (saved)
    void (*reset_roll)() = nullptr;              // the learned roll-on and turn coast (R18.2) back to the defaults
    bool (*set_gyro_scale)(uint16_t) = nullptr;  // R19: saved and handed to the heading correction; false = not saved
    void (*set_game_cap)(uint8_t) = nullptr;     // R34: hand a saved game speed cap to game mode
  };

  CalibrationController(Replies& out, ConfirmDesk& desk) : m_out(out), m_desk(desk) {}
  void setHooks(const Hooks& h) { m_h = h; }
  const Hooks& hooks() const { return m_h; }  // R39.2: the wiring pin test
  void onCalib(int fd, int32_t id, const core::WsCommand& c, uint32_t now);  // read / set / reset
  void apply(const core::PendingChange& ch);  // a confirmed kCalibSet / kCalibReset

 private:
  void applySet(const core::PendingChange& ch);
  void applyReset(const core::PendingChange& ch);
  void applyGyroScale(const core::PendingChange& ch, uint16_t scale_e4);
  void applyGameCap(const core::PendingChange& ch);

  Replies& m_out;
  ConfirmDesk& m_desk;
  Hooks m_h{};
};

}  // namespace app
}  // namespace cq
