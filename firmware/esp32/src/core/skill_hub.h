// The skill server's registration, its things list, the one drive lease and its deadman (bridge LLD R26.1-R26.3).
// Pure and host-tested; link task only. Every id (a question's or a skill's) comes from one counter that never runs
// back, so an old answer / end / drive frame - from before a STOP, a deadman or a reconnect - can never match a
// newer question or lease: the RunController's onAskAnswer / onSkillEnd take no id, this is where stale ones die.
#pragma once

#include <stdint.h>

#include <atomic>

#include "core/keep_out.h"
#include "core/motion_config.h"
#include "core/thing_list.h"
#include "logo/program.h"
#include "logo/thing_names.h"

namespace cq {
namespace core {

// A lock as function pointers (no virtual): the SkillHub's things list is read by the Logo worker's checks and
// changed on the link task. take(ctx, wait_ms) false = not taken (nothing to give back); kForever waits.
struct LockPort {
  static constexpr uint32_t kForever = 0xFFFFFFFFu;
  bool (*take)(void* ctx, uint32_t wait_ms);
  void (*give)(void* ctx);
  void* ctx;
};

// A value written on the link task and read on the Logo worker's (the server's fd, m_clear): an atomic that stays
// copyable, so a SkillHub still is (a bool or an int: one 32-bit load / store on the ESP32-S3).
template <class T>
class Shared {
 public:
  Shared() = default;
  explicit Shared(T v) : m_v(v) {}
  Shared(const Shared& o) : m_v(o.m_v.load()) {}
  Shared& operator=(const Shared& o) {
    m_v.store(o.m_v.load());
    return *this;
  }
  Shared& operator=(T v) {
    m_v.store(v);
    return *this;
  }
  operator T() const { return m_v.load(); }

 private:
  std::atomic<T> m_v{};
};
using SharedFlag = Shared<bool>;

class SkillHub {
 public:
  // kOk: part staged, more to come. kReady: the last part is staged - tryCommit() makes the list the checkers' list.
  // kBadPart (-> nack BAD_FIELD): out of order, `of` changed, part > of. kTooBig (-> nack TOO_BIG): over 48 words /
  // 8 names / 24 bytes over everything staged so far. Both drop the staging; the committed list is kept.
  enum class Decision : uint8_t { kOk, kReady, kBusy, kBadPart, kTooBig, kNotServer };
  static constexpr uint32_t kDeadmanMs = motion::kRateDeadmanMs;  // no skill_drive for 300 ms ends the lease
  static constexpr uint32_t kAskMs = 300;                          // SEE? / HOWFAR / back_ok wait this long
  static constexpr uint32_t kMapAskMs = 1000;                      // the engine words' questions (bridge LLD R35.1)
  static constexpr uint32_t kCommitWaitMs = 2;                     // the link task never waits longer for the lock

  // A hello with client "ai-skills": the one skill server (things follow in skill_things parts). kBusy: another fd.
  // Plan Z2b-1 (R27.3): the server's socket address and its hello's page port / proto give where its AI feed is.
  Decision onHello(int fd, const char* peer_ip = "", uint16_t page_port = 0, uint8_t page_proto = 0, bool people = false);
  // R34.3: the server's seeing test passed (its hello's "people"); false with no server.
  bool people() const { return m_server >= 0 && m_people; }
  // R34.3: a person estimate - only from the server (true); age_ms old when it arrived at now. takePerson: one-shot.
  bool onPerson(int fd, const PersonEst& e, uint16_t age_ms, uint32_t now);
  bool takePerson(PersonEst& out);
  // "ws://<ip>:<port>/feed", or "" (no server, no page, a port outside 1024-65535, no address). Link task only.
  const char* pageUrl() const { return m_page_url; }
  uint8_t pageProto() const { return m_page_proto; }
  // skill_learning from the server only (another fd: ignored); cleared on the server's close. Read by the worker.
  void onLearning(int fd, bool on);
  bool learning() const { return m_learning; }
  // One `skill_things` frame (part of `of`, 1-based). Only the link task touches the staging: no lock needed here.
  Decision onThingsPart(int fd, uint8_t part, uint8_t of, const ThingList& t);
  bool commitPending() const { return m_commit || m_clear; }
  bool clearPending() const { return m_clear; }  // the live list is the last server's, to be emptied by tryCommit
  // Makes a finished staging (or the emptiness after a close) the live list: takes the lock for at most
  // kCommitWaitMs and only for the swap. False: nothing to do, or the lock was busy - call again next loop.
  bool tryCommit(const LockPort& lock);
  // The fd closed (or went silent). The id of the lease that ended with it, or -1. Drops the staging; the live list
  // empties with the next tryCommit().
  int32_t onClose(int fd);
  int server() const { return m_server; }  // -1 = none
  const logo::ThingNames& things() const { return m_sets[m_live]; }  // the committed list; read under the lock

  // A question for the server: its new id, or -1 with no server. It replaces an earlier question, whose answer is
  // dropped from now on.
  int32_t ask(logo::AskQ q, const char* thing, uint32_t now);
  // True only for the pending question's id, from the server, inside its wait - 300 ms, or 1000 ms for the engine
  // words' questions (isMapAsk) - (an answer is used once: clearAsk).
  bool answerFor(int fd, int32_t id, uint32_t now) const;
  void clearAsk() { m_ask_id = -1; }

  // A fresh id for a skill; start() grants the lease to the server for it (replacing any older lease, whose id then
  // never matches); `replaced` gets that lease's id (or -1) so the caller can send it a skill_end. False: no server.
  int32_t newId();
  bool start(int32_t id, uint32_t now, int32_t* replaced = nullptr);
  // The server's skill_done / skill_failed: true only for the running lease's id from the server (it is not ended
  // here - the controller stops the tank and calls endLease()).
  bool endFor(int fd, int32_t id) const;
  // A skill_drive: true only from the holder, for the lease's id, with no 300 ms gap; also keeps the lease alive.
  bool leaseOk(int fd, int32_t id, uint32_t now);
  // The deadman: the lease id that ran out (the lease ends), else -1. Also lets an unanswered question lapse.
  int32_t tick(uint32_t now);
  void endLease() { m_lease_id = -1; }
  int32_t leaseId() const { return m_lease_id; }  // -1 = none

 private:
  bool stage(const ThingList& t);
  Decision dropStaging(Decision why);
  void beginStaging(uint8_t of);
  bool partInOrder(uint8_t part, uint8_t of) const;
  bool holder(int fd, int32_t id) const { return m_lease_id >= 0 && id == m_lease_id && fd == m_server; }
  Shared<int> m_server{-1};  // read by copyForCheck on the worker task (outside the things lock), written here
  logo::ThingNames m_sets[2];  // the live list and the one being staged (a commit flips m_live)
  uint8_t m_live = 0;
  uint8_t m_next_part = 0, m_of = 0;  // staging: the part expected next (0 = none staging)
  bool m_commit = false;
  SharedFlag m_clear;  // read by copyForCheck on the worker task, written on the link task
  int32_t m_next_id = 1;
  int32_t m_ask_id = -1;
  uint32_t m_ask_ms = 0;
  uint32_t m_ask_wait_ms = kAskMs;  // the pending question's wait (R35.1)
  int32_t m_lease_id = -1;
  uint32_t m_last_drive_ms = 0;
  char m_page_url[40] = "";  // "ws://" + 15 + ":65535" + "/feed" fits
  uint8_t m_page_proto = 0;
  bool m_people = false;
  PersonEst m_person;
  bool m_has_person = false;
  SharedFlag m_learning;  // read by the Logo worker's caps(), written on the link task
};

// What the Logo worker's caps() does when a check starts: under the lock, `dst` becomes a copy of the live list (only
// the used entries) when a server is there. Returns that (Caps::ai). Waits for the lock: it is the worker's.
bool copyForCheck(const SkillHub& hub, logo::ThingNames& dst, const LockPort& lock);

}  // namespace core
}  // namespace cq
