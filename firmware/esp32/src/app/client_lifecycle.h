// Review S-B1 (design-notes §288): a page's socket closing (or going silent), told to everyone who keeps something
// per client, in the order they were added - the composition root adds them once at boot. Link task only.
#pragma once

#include <stdint.h>

namespace cq {
namespace app {

class ClientLifecycle {
 public:
  using Fn = void (*)(int fd, uint32_t now);
  static constexpr uint8_t kMax = 8;
  bool onClose(Fn f);  // false: no room (a wiring mistake - kMax is fixed)
  void closed(int fd, uint32_t now) const;

 private:
  Fn m_close[kMax] = {};
  uint8_t m_n = 0;
};

}  // namespace app
}  // namespace cq
