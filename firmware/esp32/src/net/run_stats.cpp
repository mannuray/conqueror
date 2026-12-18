#include "net/run_stats.h"

#include <esp_heap_caps.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <stdio.h>

namespace cq {
namespace net {
namespace {

int32_t stackFree(const char* task) {  // ESP-IDF counts the high-water mark in bytes
  TaskHandle_t h = xTaskGetHandle(task);
  return h != nullptr ? static_cast<int32_t>(uxTaskGetStackHighWaterMark(h)) : -1;
}

}  // namespace

RunStats runStats() {
  RunStats s;
  s.int_free = heap_caps_get_free_size(MALLOC_CAP_INTERNAL);
  s.int_largest = heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL);
  s.int_min = heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL);
  s.psram_free = heap_caps_get_free_size(MALLOC_CAP_SPIRAM);
  s.stack_link = stackFree("link");
  s.stack_logo = stackFree("logo");
  s.stack_http = stackFree("httpd");  // the first web server found (port 80's starts first)
  s.stack_loop = stackFree("loopTask");
  return s;
}

size_t runStatsJson(char* out, size_t cap) {
  const RunStats s = runStats();
  const int n = snprintf(out, cap,
                         "{\"int_free\":%lu,\"int_largest\":%lu,\"int_min\":%lu,\"psram_free\":%lu,"
                         "\"stack\":{\"link\":%ld,\"logo\":%ld,\"http\":%ld,\"loop\":%ld}}",
                         static_cast<unsigned long>(s.int_free), static_cast<unsigned long>(s.int_largest),
                         static_cast<unsigned long>(s.int_min), static_cast<unsigned long>(s.psram_free),
                         static_cast<long>(s.stack_link), static_cast<long>(s.stack_logo),
                         static_cast<long>(s.stack_http), static_cast<long>(s.stack_loop));
  return n > 0 && static_cast<size_t>(n) < cap ? static_cast<size_t>(n) : 0;
}

}  // namespace net
}  // namespace cq
