// Tank -> skill server JSON (bridge LLD R26.2): skill_ask, skill_start, skill_end. Same rules as ws_json.h.
#pragma once

#include <stddef.h>
#include <stdint.h>

#include "core/game_mode.h"
#include "logo/effects.h"
#include "logo/program.h"

namespace cq {
namespace core {

// Why the lease ended from the tank's side (skill_end "why").
enum class LeaseEnd : uint8_t { kStop, kDeadman, kPage, kOwner, kEnded, kCaught };  // kCaught: game mode (R34)

// {"t":"skill_ask","id":n,"q":"see?"|"howfar","thing":"toy"}
// game: a person question in a game run - `"game":true` (bridge LLD R34.3, the engine answers from PersonWatch)
size_t jsonSkillAsk(char* out, size_t cap, int32_t id, logo::AskQ q, const char* thing, bool game = false);
// Plan N11 (bridge LLD R35.2): an AskQ from the Action; the engine words' questions carry the run and their thing
// or spot ("at":[x,y]); SEE? / HOWFAR go out as above (no run).
size_t jsonSkillAsk(char* out, size_t cap, int32_t id, const logo::Action& a, uint16_t run, bool game = false);
// {"t":"skill_start","id":n,"skill":"find"|"wander"|"explore"|"face"|"escape"|"follow", and its thing / s / cm};
// the new moves and SETXY with "run" and their spots in the run frame ("to":[x,y]), a move with a LOOKFOR on also
// "look_for" (Tank Logo LLD §29.5, bridge LLD R35.2). No area: the engine keeps it (skill_area).
size_t jsonSkillStart(char* out, size_t cap, int32_t id, const logo::Action& a, uint16_t run);
// {"t":"skill_run","run":n} - a run starts: the engine's next pose is its origin
size_t jsonSkillRun(char* out, size_t cap, uint16_t run);
// {"t":"skill_look","run":n,"thing":"ball"} - LOOKFOR ("" clears it)
size_t jsonSkillLook(char* out, size_t cap, uint16_t run, const char* thing);
// {"t":"skill_area","run":n,"r_m":n} - AREA, centred on the engine's pose then (0 = none)
size_t jsonSkillArea(char* out, size_t cap, uint16_t run, uint8_t r_m);
// R34.3: {"t":"skill_ask","id":n,"q":"back_ok","cm":n} - may a backward move this long run over trusted floor?
size_t jsonSkillAskBackOk(char* out, size_t cap, int32_t id, int16_t cm);
// R34.3: {"t":"game","on":true|false} - start / stop the engine's person stream
size_t jsonGame(char* out, size_t cap, bool on);
// R34: to the pages {"t":"ev","seq","tank_ms","kind":"game","state":"arming"|"playing"|"caught"|"held"|"off","caught":n}
size_t jsonGameEvent(char* out, size_t cap, uint32_t seq, uint32_t tank_ms, GameState s, uint16_t caught);
// {"t":"skill_end","id":n,"why":"stop"|"deadman"|"page"|"owner"|"ended"|"caught"}
size_t jsonSkillEnd(char* out, size_t cap, int32_t id, LeaseEnd why);

}  // namespace core
}  // namespace cq
