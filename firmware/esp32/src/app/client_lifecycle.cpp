#include "app/client_lifecycle.h"

namespace cq {
namespace app {

bool ClientLifecycle::onClose(Fn f) {
  if (f == nullptr || m_n >= kMax) return false;
  m_close[m_n++] = f;
  return true;
}

void ClientLifecycle::closed(int fd, uint32_t now) const {
  for (uint8_t i = 0; i < m_n; ++i) m_close[i](fd, now);
}

}  // namespace app
}  // namespace cq
