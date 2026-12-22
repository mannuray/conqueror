// The built-in library compiled once (Tank Logo LLD §31.3): FIND, FIND?, WANDER and EXPLORE in Tank Logo, read in
// library mode and kept as its own arrays; each child's compile starts from them (Plan S2 Task 6). Pure; host-tested.
#pragma once

#include <stdint.h>

#include "logo/generated/words.h"
#include "logo/program.h"

namespace cq {
namespace logo {

struct CheckSpace;

class LibraryImage {
 public:
  Instr code[gen::kLibCode];
  uint16_t n_code = 0;
  Const consts[gen::kLibConsts];
  uint16_t n_consts = 0;
  Value items[gen::kLibItems];
  uint16_t n_items = 0;
  char text[gen::kLibText];
  uint16_t n_text = 0;
  ProcEntry procs[gen::kLibProcs];
  uint8_t n_procs = 0;
  bool ok = false;
  uint16_t err = 0;       // the first error's code (logged "library 70xx line n"; the switch then stays off)
  uint16_t err_line = 0;

  // Lex (library mode) -> parse -> check -> compile in `s` (the worker's check space), then the arrays copied out.
  bool build(const char* src, uint16_t len, CheckSpace& s);
  // The library procedure that is this generated word (FIND ...), -1 when there is none.
  int8_t procOf(uint8_t gen_word) const;

 private:
  bool fail(uint16_t code, uint16_t line);
  bool copyFrom(const Program& p);
};

}  // namespace logo
}  // namespace cq
