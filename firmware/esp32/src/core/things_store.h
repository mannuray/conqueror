// The skill server's things list (bridge LLD R26.1): staged part by part on the link task, made the live list by a
// short swap under the lock the Logo worker's checks copy it under. Review S-B2: split out of SkillHub (which checks
// that the parts come from the server). Pure, host-tested.
#pragma once

#include <stdint.h>

#include <atomic>

#include "core/thing_list.h"
#include "logo/thing_names.h"

namespace cq {
namespace core {

// A lock as function pointers (no virtual): the things list is read by the Logo worker's checks and changed on the
// link task. take(ctx, wait_ms) false = not taken (nothing to give back); kForever waits.
struct LockPort {
  static constexpr uint32_t kForever = 0xFFFFFFFFu;
  bool (*take)(void* ctx, uint32_t wait_ms);
  void (*give)(void* ctx);
  void* ctx;
};

// A value written on the link task and read on the Logo worker's (the server's fd, m_clear): an atomic that stays
// copyable, so its owner still is (a bool or an int: one 32-bit load / store on the ESP32-S3).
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

class ThingsStore {
 public:
  enum class Part : uint8_t { kOk, kReady, kBadPart, kTooBig };  // as SkillHub::Decision
  static constexpr uint32_t kCommitWaitMs = 2;  // the link task never waits longer for the lock

  // One `skill_things` part (part of `of`, 1-based): kOk more to come, kReady the last part staged; kBadPart (out of
  // order, `of` changed, part > of) and kTooBig (over 48 words / 8 names / 24 bytes) drop the staging - the live list
  // is kept.
  Part onPart(uint8_t part, uint8_t of, const ThingList& t);
  bool commitPending() const { return m_commit || m_clear; }
  bool clearPending() const { return m_clear; }  // the live list is a gone server's, to be emptied by tryCommit
  // Makes a finished staging (or the emptiness after a close) the live list: takes the lock for at most
  // kCommitWaitMs and only for the swap. False: nothing to do, or the lock was busy - call again next loop.
  bool tryCommit(const LockPort& lock);
  void serverGone();  // drops the staging; the live list empties with the next tryCommit()
  const logo::ThingNames& live() const { return m_sets[m_live]; }  // read under the lock

 private:
  bool stage(const ThingList& t);
  Part dropStaging(Part why);
  void beginStaging(uint8_t of);
  bool partInOrder(uint8_t part, uint8_t of) const;

  logo::ThingNames m_sets[2];  // the live list and the one being staged (a commit flips m_live)
  uint8_t m_live = 0;
  uint8_t m_next_part = 0, m_of = 0;  // staging: the part expected next (0 = none staging)
  bool m_commit = false;
  SharedFlag m_clear;  // read by copyForCheck on the worker task, written on the link task
};

}  // namespace core
}  // namespace cq
