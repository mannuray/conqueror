// The skill server's registration, its things list, the one drive lease and its deadman (bridge LLD R26.1-R26.3).
// Review S-B2: the things list (ThingsStore), the lease (DriveLease) and the waiting question (AskSlot) are their own
// parts; this keeps who the server is, the one id counter, and checks that each message is the server's.
// Pure and host-tested; link task only. Every id (a question's or a skill's) comes from one counter that never runs
// back, so an old answer / end / drive frame - from before a STOP, a deadman or a reconnect - can never match a
// newer question or lease: the RunController's onAskAnswer / onSkillEnd take no id, this is where stale ones die.
#pragma once

#include <stdint.h>

#include "core/ask_slot.h"
#include "core/drive_lease.h"
#include "core/keep_out.h"
#include "core/things_store.h"
#include "logo/wire_types.h"

namespace cq {
namespace core {

class SkillHub {
 public:
  // kOk: part staged, more to come. kReady: the last part is staged - tryCommit() makes the list the checkers' list.
  // kBadPart (-> nack BAD_FIELD): out of order, `of` changed, part > of. kTooBig (-> nack TOO_BIG): over 48 words /
  // 8 names / 24 bytes over everything staged so far. Both drop the staging; the committed list is kept.
  enum class Decision : uint8_t { kOk, kReady, kBusy, kBadPart, kTooBig, kNotServer };
  static constexpr uint32_t kDeadmanMs = DriveLease::kDeadmanMs;  // no skill_drive for 300 ms ends the lease
  static constexpr uint32_t kAskMs = AskSlot::kAskMs;              // SEE? / HOWFAR / back_ok wait this long
  static constexpr uint32_t kMapAskMs = AskSlot::kMapAskMs;        // the engine words' questions (bridge LLD R35.1)
  static constexpr uint32_t kCommitWaitMs = ThingsStore::kCommitWaitMs;  // the link task never waits longer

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
  bool commitPending() const { return m_things.commitPending(); }
  bool clearPending() const { return m_things.clearPending(); }  // the live list is the last server's, to be emptied
  // Makes a finished staging (or the emptiness after a close) the live list: takes the lock for at most
  // kCommitWaitMs and only for the swap. False: nothing to do, or the lock was busy - call again next loop.
  bool tryCommit(const LockPort& lock) { return m_things.tryCommit(lock); }
  // The fd closed (or went silent). The id of the lease that ended with it, or -1. Drops the staging; the live list
  // empties with the next tryCommit().
  int32_t onClose(int fd);
  int server() const { return m_server; }  // -1 = none
  const logo::ThingNames& things() const { return m_things.live(); }  // the committed list; read under the lock

  // A question for the server: its new id, or -1 with no server. It replaces an earlier question, whose answer is
  // dropped from now on.
  int32_t ask(logo::AskQ q, const char* thing, uint32_t now);
  // True only for the pending question's id, from the server, inside its wait - 300 ms, or 1000 ms for the engine
  // words' questions (isMapAsk) - (an answer is used once: clearAsk).
  bool answerFor(int fd, int32_t id, uint32_t now) const;
  void clearAsk() { m_ask.clear(); }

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
  void endLease() { m_lease.end(); }
  int32_t leaseId() const { return m_lease.id(); }  // -1 = none

 private:
  bool holder(int fd, int32_t id) const { return fd == m_server && m_server >= 0 && m_lease.holds(id); }
  Shared<int> m_server{-1};  // read by copyForCheck on the worker task (outside the things lock), written here
  ThingsStore m_things;
  DriveLease m_lease;
  AskSlot m_ask;
  int32_t m_next_id = 1;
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
