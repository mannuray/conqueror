// Logo and game mode through two ports (bridge LLD R41, review F7): LogoController reaches game mode only through
// GamePort, GameController reaches the running program only through RunPort. Captureless function pointers (no
// virtual); every call stays synchronous - caught / kept away / held end the program in the same pass as today.
#pragma once

#include <stdint.h>

namespace cq {
namespace app {

// Game mode's side, as the running program sees it (GameController).
struct GamePort {
  uint16_t (*start)(bool game, uint32_t now) = nullptr;  // a run starts: 0 or the code it is refused with
  bool (*ready)() = nullptr;                             // a game program may move (armed, not held)
  bool (*caught)() = nullptr;                            // CAUGHT?
  void (*end)(uint32_t now) = nullptr;                   // the run ended
  void (*backing)(int16_t cm) = nullptr;                 // a BK under game mode: back_ok asks for this length
  uint8_t (*cap)() = nullptr;                            // the child-play speed cap (0: none)
  bool wired() const {
    return start != nullptr && ready != nullptr && caught != nullptr && end != nullptr && backing != nullptr &&
           cap != nullptr;
  }
};

// The running program, as game mode sees it (LogoController).
struct RunPort {
  void (*caught)(uint32_t now) = nullptr;                 // a running skill ends "caught"
  void (*kept_away)(uint32_t now) = nullptr;              // a running skill word ends normally (design-notes §240)
  void (*end_run)(uint16_t code, uint32_t now) = nullptr;  // end the running program with this code
  bool wired() const { return caught != nullptr && kept_away != nullptr && end_run != nullptr; }
};

}  // namespace app
}  // namespace cq
