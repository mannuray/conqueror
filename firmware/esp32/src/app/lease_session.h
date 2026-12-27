// The skill lease from start to end (bridge LLD R41, review F6): the one code that starts and ends a lease. A
// lease's state stays in the pure classes that own it (SkillHub's DriveLease, MotionService's skill primitive,
// LinkOwner's holder); this session is the only one that writes to them for a lease, in one fixed order. Link task
// only; captureless hooks (no virtual).
#pragma once

#include <stdint.h>

#include "app/replies.h"
#include "core/motion_service.h"
#include "core/skill_hub.h"
#include "core/ws_json.h"
#include "core/ws_json_skill.h"
#include "logo/effects.h"

namespace cq {
namespace app {

// The other controllers' parts of a lease (the composition root wires them).
struct LeasePort {
  // The skill's drive primitive under lease `id` (MotionController::startSkill) and the camera for the lease's
  // holder (LinkOwner::setLeaseHolder). False with why: refused, no lease.
  bool (*start_drive)(int fd, int32_t id, uint32_t now, core::BridgeReason& why) = nullptr;
  // The skill's drive ends (a STOP while the program owns the body; kDone when the server finished it) and the
  // holder loses the camera (LinkOwner::clearLeaseHolder).
  void (*end_drive)(core::EndReason why, uint32_t now) = nullptr;
  void (*escaping)(bool on) = nullptr;  // R34.16: an ESCAPE lease starts (true) / any lease ends (false)
};

struct LeaseStart {
  int fd;                   // the program's client
  const logo::Action* action;  // the skill word (skill_start carries it)
  uint16_t run;             // the run's number (skill_start's run frame)
};

struct LeaseEndCall {
  bool tell;                // send skill_end (false: the server ended the skill itself, or is gone)
  core::LeaseEnd why;       // skill_end's why
  core::EndReason motion;   // how the drive ends
};

class LeaseSession {
 public:
  explicit LeaseSession(Replies& out) : m_out(out) {}
  void setPort(const LeasePort& p) { m_port = p; }
  const LeasePort& port() const { return m_port; }  // R39.2: the wiring pin test
  void setHub(core::SkillHub* hub) { m_hub = hub; }
  // The drive starts, the hub grants the lease (an older one is never replaced silently), ESCAPE marks the game,
  // skill_start goes to the server. False with why: the drive was refused - no lease.
  bool start(const LeaseStart& s, uint32_t now, core::BridgeReason& why);
  // The one way a live lease ends: the id cleared first (the drive's own end calls back in), ESCAPE off, the hub
  // forgets it, skill_end when told, then the drive and the holder. Nothing without a live lease.
  void end(const LeaseEndCall& e, uint32_t now);
  void reset() { m_id = -1; }  // a run starts with no lease (every end of the last run went through end())
  int32_t id() const { return m_id; }  // -1: none
  bool live() const { return m_id >= 0; }

 private:
  Replies& m_out;
  core::SkillHub* m_hub = nullptr;
  LeasePort m_port;
  int32_t m_id = -1;
};

}  // namespace app
}  // namespace cq
