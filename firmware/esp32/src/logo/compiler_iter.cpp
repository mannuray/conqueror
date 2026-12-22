// Compiler: MAP / FILTER / REDUCE / FOREACH (Tank Logo LLD §28.4). The template is compiled inline in the word it
// is written in (its inputs are that word's), between ITER_NEXT and ITER_PUT:
//   list ITER_BEGIN k; L: ITER_NEXT k end; template (or ITEM.. CALL word); ITER_PUT k; JMP L; end:
#include <ctype.h>

#include "logo/compiler.h"

namespace cq {
namespace logo {

bool Compiler::stepIter(Work& w, uint8_t kind) {
  const bool each = kind == static_cast<uint8_t>(IterKind::kForeach);
  const Node* list = each ? w.n->first : w.n->first->next;
  const Node* body = each ? w.n->first->next : w.n->first;
  if (w.step == 0) {
    if (each) line(w.n);
    w.step = 1;
    pushWork(list, w.proc);
    return false;
  }
  if (w.step == 1) {
    emit(OpCode::kIterBegin, kind);
    w.p1 = emit(OpCode::kIterNext, kind);
    w.step = 2;
    if (body->kind == NodeKind::kQuoted) return callNamed(body, kind) && false;
    pushWork(body, w.proc);
    return false;
  }
  if (!each) emit(OpCode::kIterPut, kind);
  emit(OpCode::kJmp, 0, w.p1);
  patch(w.p1);
  return true;
}

// A word's name as the template (MAP "DOUBLE): its input(s) from the iterator, then the call. REDUCE's word takes
// two inputs (?1 ?2), the others one (?).
bool Compiler::callNamed(const Node* name, uint8_t kind) {
  const Token& t = m_toks.t[name->tok];
  const char* s = m_src + t.start + 1;  // without its "
  const uint16_t len = static_cast<uint16_t>(t.len - 1);
  for (uint8_t i = 0; i < m_parser.procCount(); ++i) {
    const Token& pt = m_toks.t[m_parser.proc(i).name_tok];
    if (pt.len != len) continue;
    bool same = true;
    for (uint16_t k = 0; k < len && same; ++k) same = toupper(m_src[pt.start + k]) == toupper(s[k]);
    if (!same) continue;
    const bool reduce = kind == static_cast<uint8_t>(IterKind::kReduce);
    emit(OpCode::kItem, reduce ? 1 : 0);
    if (reduce) emit(OpCode::kItem, 2);
    emit(OpCode::kCall, reduce ? 2 : 1, m_base + i);
    return true;
  }
  full(name, "a word's name that is not one of your words");
  return false;
}

}  // namespace logo
}  // namespace cq
