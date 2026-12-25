// The Uno for the laptop Logo runner (bridge LLD R37.2, Plan S1): the sim's telemetry (`sim_telem` from the engine)
// becomes the Uno's fast telemetry every 20 ms; every frame the bridge sends it is answered as the Uno would - HELLO,
// ACKs - and the camera's newest angles are kept for the sim. Host only.
#pragma once

#include <stdint.h>
#include "core/sonar_codes.h"

#include <string>

#include "core/body_link.h"
#include "cq_protocol.h"
#include "core/frame_parser.h"
#include "core/frame_tx.h"

namespace cq {
namespace host {

class HostBody {
 public:
  static constexpr uint32_t kFastMs = 20;
  static constexpr float kCountsPerMm = 7.514f;  // counts_per_m 7514 (design-notes §69)
  static constexpr float kHalfTrackMm = 95.0f;   // the tracks 0.19 m apart (the engine's track_m)

  HostBody(core::BodyLink& link, core::FrameTx& tx, uint16_t stop_mm) : m_link(link), m_tx(tx), m_stop_mm(stop_mm) {}
  // {"t":"sim_telem","yaw_cdeg":..,"distance_mm":..,"x_mm":..,"y_mm":..} at now_ms: the pose, the sonar, the turn
  // rate and both tracks' counts as the Uno would measure them.
  void onSimTelem(const std::string& json, uint32_t now_ms);
  void tick(uint32_t now_ms);                // the bridge's frames answered; the fast telemetry when due
  bool camChanged(float& pan_deg, float& tilt_deg);  // a CAM_SET since the last call: its angles (+ right, + up)
  uint16_t distMm() const { return m_dist_mm; }
  bool motionWord() const { return m_motion_word; }  // a motion word came (not in the sim)
  void markMotionWord() { m_motion_word = true; }  // the host's start_motion saw one (final review I3)

 private:
  void onFrame(const core::FrameView& f, uint32_t now_ms);
  void hello(uint32_t now_ms);
  void watch(proto::FrameType t, const core::FrameView& f);
  template <class Msg>
  void send(const Msg& m, uint32_t now_ms);
  void fast(uint32_t now_ms);

  core::BodyLink& m_link;
  core::FrameTx& m_tx;
  core::FrameParser m_parser;
  uint16_t m_stop_mm;
  uint8_t m_seq = 0;
  uint32_t m_last_fast = 0;
  bool m_hello_sent = false;
  int32_t m_yaw_cdeg = 0;
  uint16_t m_dist_mm = core::kSonarClearMm;
  int32_t m_x_mm = 0, m_y_mm = 0;
  bool m_have_pos = false;
  float m_enc_l = 0.0f, m_enc_r = 0.0f;
  int16_t m_rate_ddps = 0;  // + left, as DRIVE_RATE
  uint32_t m_telem_ms = 0;
  bool m_forward = false;  // the newest drive goes forward (the brake's condition)
  bool m_cam_new = false;
  bool m_motion_word = false;
  float m_pan = 0.0f, m_tilt = 0.0f;
};

}  // namespace host
}  // namespace cq
