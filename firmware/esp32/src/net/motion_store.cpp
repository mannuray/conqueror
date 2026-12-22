#include "net/motion_store.h"

#include <Preferences.h>

#include "core/heading_scale.h"
#include "core/motion_config.h"
#include "net/log.h"

namespace cq {
namespace net {

uint16_t motionStoreLoad() {
  uint16_t v = core::motion::kCpmDefault;
  Preferences p;
  if (p.begin("cq_motion", true)) {  // read-only; fails when the namespace was never written -> default
    const uint16_t saved = p.getUShort("cpm", 0);
    if (core::motion::validCpm(saved)) v = saved;
    p.end();
  }
  logf("motion: counts_per_m %u", static_cast<unsigned>(v));
  return v;
}

bool motionStoreSave(uint16_t cpm) {
  if (!core::motion::validCpm(cpm)) return false;
  Preferences p;
  if (!p.begin("cq_motion", false)) return false;
  const bool ok = p.putUShort("cpm", cpm) == sizeof(uint16_t);
  p.end();
  if (ok) logf("motion: counts_per_m saved %u", static_cast<unsigned>(cpm));
  return ok;
}

uint16_t motionStoreLoadRoll() {
  uint16_t v = core::motion::kRollDefaultMm;
  Preferences p;
  if (p.begin("cq_motion", true)) {
    const uint16_t saved = p.getUShort("roll", 0xFFFF);
    if (saved <= core::motion::kRollMaxMm) v = saved;
    p.end();
  }
  logf("motion: roll-on %u mm", static_cast<unsigned>(v));
  return v;
}

bool motionStoreSaveRoll(uint16_t mm) {
  if (mm > core::motion::kRollMaxMm) return false;
  Preferences p;
  if (!p.begin("cq_motion", false)) return false;
  const bool ok = p.putUShort("roll", mm) == sizeof(uint16_t);
  p.end();
  return ok;
}

uint16_t motionStoreLoadCoast() {
  uint16_t v = core::motion::kCoastDefaultMs;
  Preferences p;
  if (p.begin("cq_motion", true)) {
    const uint16_t saved = p.getUShort("coast_ms", 0xFFFF);
    if (saved >= core::motion::kCoastMinMs && saved <= core::motion::kCoastMaxMs) v = saved;
    p.end();
  }
  logf("motion: turn coast %u ms", static_cast<unsigned>(v));
  return v;
}

bool motionStoreSaveCoast(uint16_t ms) {
  if (ms < core::motion::kCoastMinMs || ms > core::motion::kCoastMaxMs) return false;
  Preferences p;
  if (!p.begin("cq_motion", false)) return false;
  const bool ok = p.putUShort("coast_ms", ms) == sizeof(uint16_t);
  p.end();
  return ok;
}

uint16_t motionStoreLoadGyroScale() {
  uint16_t v = core::kGyroScaleDefault;
  Preferences p;
  if (p.begin("cq_motion", true)) {
    const uint16_t saved = p.getUShort("gyro_scale", 0xFFFF);
    if (saved >= core::kGyroScaleMin && saved <= core::kGyroScaleMax) v = saved;
    p.end();
  }
  logf("motion: gyro scale %u", static_cast<unsigned>(v));
  return v;
}

uint8_t motionStoreLoadGameCap() {
  uint8_t v = 0;
  Preferences p;
  if (p.begin("cq_motion", true)) {
    const uint8_t saved = p.getUChar("game_cap", 0);
    if (saved <= 100) v = saved;
    p.end();
  }
  logf("motion: game cap %u %%", static_cast<unsigned>(v));
  return v;
}

bool motionStoreSaveGameCap(uint8_t pct) {
  if (pct > 100) return false;
  Preferences p;
  if (!p.begin("cq_motion", false)) return false;
  const bool ok = p.putUChar("game_cap", pct) == sizeof(uint8_t);
  p.end();
  return ok;
}

bool motionStoreLoadLogoLib() {
  bool on = false;
  Preferences p;
  if (p.begin("cq_motion", true)) {
    on = p.getBool("logo_lib", false);
    p.end();
  }
  logf("logo: the tank's Logo FIND %s", on ? "on (developer switch)" : "off");
  return on;
}

bool motionStoreSaveLogoLib(bool on) {
  Preferences p;
  if (!p.begin("cq_motion", false)) return false;
  const bool ok = p.putBool("logo_lib", on) == sizeof(bool);
  p.end();
  return ok;
}

bool motionStoreSaveGyroScale(uint16_t scale_e4) {
  if (scale_e4 < core::kGyroScaleMin || scale_e4 > core::kGyroScaleMax) return false;
  Preferences p;
  if (!p.begin("cq_motion", false)) return false;
  const bool ok = p.putUShort("gyro_scale", scale_e4) == sizeof(uint16_t);
  p.end();
  return ok;
}

}  // namespace net
}  // namespace cq
