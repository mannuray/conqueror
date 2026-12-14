// Review E-B6 (design-notes §288): run-time memory figures - the internal heap (the RAM WiFi, lwIP, httpd and DMA
// need), its largest free block and lowest point since boot, PSRAM, and each of our tasks' unused stack. Logged in the
// periodic status line and served in /info ("mem"), so a tank test over WiFi sees them too. Any task.
#pragma once

#include <stddef.h>
#include <stdint.h>

namespace cq {
namespace net {

struct RunStats {
  uint32_t int_free = 0;     // internal heap free now (B)
  uint32_t int_largest = 0;  // its largest free block (B)
  uint32_t int_min = 0;      // its lowest free since boot (B)
  uint32_t psram_free = 0;   // PSRAM free now (B)
  // The least stack each task has had free since it started (B); -1: no such task.
  int32_t stack_link = -1, stack_logo = -1, stack_http = -1, stack_loop = -1;
};

RunStats runStats();
size_t runStatsJson(char* out, size_t cap);  // {"int_free":..,"stack":{"link":..}} - snprintf rules

}  // namespace net
}  // namespace cq
