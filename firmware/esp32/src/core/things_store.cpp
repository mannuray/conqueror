#include "core/things_store.h"

namespace cq {
namespace core {

// Adds a part's words to the staging; false = over a bound.
bool ThingsStore::stage(const ThingList& t) {
  logo::ThingNames& st = m_sets[1 - m_live];
  for (uint8_t w = 0; w < t.n; ++w) {
    if (!st.add(t.word[w], t.names + w * ThingList::kNameStride, t.n_names[w])) return false;
  }
  return true;
}

// A new list: whatever was half-staged is dropped, and a finished one not yet committed too.
void ThingsStore::beginStaging(uint8_t of) {
  m_sets[1 - m_live].clear();
  m_next_part = 1;
  m_of = of;
  m_commit = false;
}

bool ThingsStore::partInOrder(uint8_t part, uint8_t of) const {
  return of >= 1 && of <= ThingList::kMaxWords && part <= of && part == m_next_part && of == m_of;
}

// An error: the staging (finished or not) is dropped; the committed list stays.
ThingsStore::Part ThingsStore::dropStaging(Part why) {
  m_next_part = 0;
  m_commit = false;
  return why;
}

ThingsStore::Part ThingsStore::onPart(uint8_t part, uint8_t of, const ThingList& t) {
  if (part == 1) beginStaging(of);
  if (!partInOrder(part, of)) return dropStaging(Part::kBadPart);
  if (!stage(t)) return dropStaging(Part::kTooBig);
  if (part < of) {
    ++m_next_part;
    return Part::kOk;
  }
  m_next_part = 0;
  m_commit = true;
  return Part::kReady;
}

bool ThingsStore::tryCommit(const LockPort& lock) {
  if (!commitPending() || !lock.take(lock.ctx, kCommitWaitMs)) return false;
  if (m_clear) m_sets[m_live].clear();
  if (m_commit) m_live = static_cast<uint8_t>(1 - m_live);
  m_commit = false;
  m_clear = false;
  lock.give(lock.ctx);
  return true;
}

void ThingsStore::serverGone() {
  m_sets[1 - m_live].clear();
  m_next_part = 0;
  m_commit = false;
  m_clear = true;
}

}  // namespace core
}  // namespace cq
