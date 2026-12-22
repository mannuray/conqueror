#include "logo/library_image.h"

#include <string.h>

#include "logo/check_job.h"

namespace cq {
namespace logo {

bool LibraryImage::fail(uint16_t code, uint16_t line) {
  ok = false;
  err = code;
  err_line = line;
  return false;
}

// 7010 when the image is bigger than library_limits (the host test fails first, LLD §31.3).
bool LibraryImage::copyFrom(const Program& p) {
  if (p.n_code > gen::kLibCode || p.n_consts > gen::kLibConsts || p.n_items > gen::kLibItems ||
      p.n_text > gen::kLibText || p.n_procs > gen::kLibProcs) {
    return fail(7010, 0);
  }
  memcpy(code, p.code, sizeof(Instr) * p.n_code);
  memcpy(consts, p.consts, sizeof(Const) * p.n_consts);
  memcpy(items, p.items, sizeof(Value) * p.n_items);
  memcpy(text, p.text, p.n_text);
  memcpy(procs, p.procs, sizeof(ProcEntry) * p.n_procs);
  n_code = p.n_code;
  n_consts = p.n_consts;
  n_items = p.n_items;
  n_text = p.n_text;
  n_procs = p.n_procs;
  ok = true;
  return true;
}

bool LibraryImage::build(const char* src, uint16_t len, CheckSpace& s) {
  ok = false;
  n_code = n_consts = n_items = n_text = 0;
  n_procs = 0;
  s.diags.clear();
  s.pool.reset();
  s.program.clear();
  lex(src, len, s.toks, s.diags, LexMode::kLibrary);
  Node* prog = s.parser.parse(src, s.toks, true);
  Caps caps;  // the library's own check: the AI helper and encoders, v1.1, no things list
  caps.ai = true;
  caps.encoders = true;
  caps.library = true;
  const CheckResult r = Checker(s.parser, src, s.toks, s.diags).check(prog, caps);
  if (!r.ok || s.diags.errorCount() > 0) {
    const Diag* d = s.diags.first();
    return fail(d != nullptr ? d->code : 7010, d != nullptr ? d->line : 0);
  }
  Compiler* c = new (s.compiler_mem) Compiler(s.parser, src, s.toks, s.diags);
  const bool compiled = c->compile(prog, false, s.program, false);
  c->~Compiler();
  if (!compiled) {
    const Diag* d = s.diags.first();
    return fail(7010, d != nullptr ? d->line : 0);
  }
  return copyFrom(s.program);
}

int8_t LibraryImage::procOf(uint8_t gen_word) const {
  for (uint8_t i = 0; i < n_procs; ++i) {
    if (procs[i].word == gen_word) return static_cast<int8_t>(i);
  }
  return -1;
}

}  // namespace logo
}  // namespace cq
