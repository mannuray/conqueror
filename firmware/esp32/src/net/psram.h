// Review E-B1 (design-notes §288): rarely used buffers live in PSRAM, so the internal RAM stays for WiFi, lwIP, httpd
// and DMA. An object made here is never freed (made once, at boot); with no PSRAM it falls back to internal RAM, so
// the bridge still runs. Safe from static initialisation: ESP-IDF adds PSRAM to the heap before the C++ constructors.
#pragma once

#include <esp_heap_caps.h>

#include <cstdlib>

#include <new>
#include <utility>

namespace cq {
namespace net {

inline void* psramAlloc(size_t bytes) {
  void* mem = heap_caps_malloc(bytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  return mem != nullptr ? mem : heap_caps_malloc(bytes, MALLOC_CAP_8BIT);  // no PSRAM: internal, as before
}

template <class T, class... A>
T* inPsram(A&&... args) {
  void* mem = psramAlloc(sizeof(T));
  if (mem == nullptr) abort();  // no memory at boot: stop plainly, not later on a null object (review 2026-12-15)
  return new (mem) T(std::forward<A>(args)...);
}

}  // namespace net
}  // namespace cq
