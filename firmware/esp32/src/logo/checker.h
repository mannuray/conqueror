// Tank Logo checker (LLD §6, grammar.md §8 / §11): scope, value vs command, needs, level, constant ranges,
// templates, BLOCKED?, tail positions. Walks the tree with an explicit stack (no recursion).
#pragma once

#include <stdint.h>

#include "logo/ast.h"
#include "logo/diag.h"
#include "logo/generated/words.h"
#include "logo/lexer.h"
#include "logo/parser.h"
#include "logo/thing_names.h"

namespace cq {
namespace logo {

struct Caps {
  bool encoders = true;
  bool ai = false;      // an AI program (vision words allowed)
  const ThingNames* things = nullptr;  // the AI helper's things; set = literal things are checked (7053)
  bool ai_learning = false;  // the AI helper is learning a word: AI words give 7056 (Tank Logo LLD §24.4)
  bool library = false;  // the developer switch: the built-in library is in (FIND? allowed, else 7070, LLD §31)
  uint8_t version = 2;  // 2 = v1.1, lists built (Plan N10); 1: level-3 words other than OUTPUT reserved (7030)
};

struct CheckResult {
  bool ok = false;
  bool handles_obstacles = false;  // uses BLOCKED? (design-notes §82 h)
  bool game = false;               // a game word anywhere: a game run (Tank Logo LLD §27.2, bridge LLD R34)
  uint64_t tail_callees = 0;       // bit i: procedure i is called in tail position
};

class Checker {
 public:
  Checker(const Parser& p, const char* src, const TokenList& toks, Diagnostics& d)
      : m_p(p), m_src(src), m_toks(toks), m_d(d) {}
  CheckResult check(Node* program, const Caps& caps);

 private:
  // One entry per tree level (depth-bounded, never width-bounded): the node, the next child to check.
  struct Item {
    Node* n;
    Node* next;
    int16_t cdef;      // for the children: the definition they are inside, -1 at top level
    bool in_template;  // the node itself is inside a template input
    uint8_t i;         // index of `next` among the children
  };
  static constexpr int16_t kParamList = -2;  // a definition's own inputs
  static constexpr int16_t kSkipChildren = -3;
  static constexpr uint16_t kMaxWalk = 256;

  int16_t visit(Node* n, int16_t def, bool in_template, const Caps& caps, CheckResult& r);
  bool descend(Item* st, uint16_t& ns, const Caps& caps, CheckResult& r);
  void visitCall(Node* n, int16_t def, const Caps& caps, CheckResult& r);
  void needsAndLevel(const gen::WordSpec& w, uint16_t tok, const Caps& caps);
  void checkRange(const Node* call, const gen::WordSpec& w, uint8_t i, const Node* c);
  void checkThing(const gen::WordSpec& w, uint8_t i, const Node* c, const Caps& caps, CheckResult& r);
  void checkPerson(const gen::WordSpec& w, uint8_t i, const Node* c);
  void checkSpot(const gen::WordSpec& w, uint8_t i, const Node* c);
  static bool spotOk(const Node* list);
  bool thingLiteral(const gen::WordSpec& w, uint8_t i, const Node* c) const;
  void checkTemplateWord(const gen::WordSpec& w, const Node* call);  // MAP "NAME (LLD §28.4; N10 review I3)
  static bool isGameWord(const char* name);
  bool quotedName(const Token& t, char* name, size_t cap) const;
  static bool personAsked(const gen::WordSpec& w, bool person, CheckResult& r);
  void arcTooTight(const Node* call, const Node* radius);
  void visitInput(const Node* n, int16_t def);
  void listWarning(const Node* list);
  void checkNotes(const Node* list);
  void notesError(uint8_t err, const Node* at);
  void markTails(int16_t def, Node* body, CheckResult& r);
  void libraryWords(const gen::WordSpec& w, const Node* call, const Caps& caps);  // 7069 / 7070 (LLD §31.2)
  static bool failCode(const Node* code);
  void checkLaunch(const Node* program);  // 7057 (checker_launch.cpp, Tank Logo LLD §26.3)
  void error(uint16_t code, uint16_t tok, const DiagArg* a = nullptr, uint8_t n = 0);

  const Parser& m_p;
  const char* m_src;
  const TokenList& m_toks;
  Diagnostics& m_d;
};

}  // namespace logo
}  // namespace cq
