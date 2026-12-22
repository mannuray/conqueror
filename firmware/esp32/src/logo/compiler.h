// Tank Logo compiler (LLD §7): a checked tree → instructions. Iterative (an explicit work stack: one entry per
// tree level, a step counter and jump-patch slots per entry) - no recursion. Runs only on a tree the Checker passed.
#pragma once

#include <stdint.h>

#include "logo/ast.h"
#include "logo/diag.h"
#include "logo/lexer.h"
#include "logo/parser.h"
#include "logo/program.h"

namespace cq {
namespace logo {

class LibraryImage;

// What a built-in word compiles to.
enum class WordRole : uint8_t {
  kNone, kEffect, kRepeat, kForever, kIf, kIfElse, kWhile, kWaitUntil, kStop, kOutput, kLaunch, kSensor, kBuiltin,
  kAsk,    // SEE? / HOWFAR / POS … / RULEOUT / MISSED: a question the laptop answers (arg = AskQ)
  kSkill,  // FIND / WANDER / EXPLORE / SETXY, the moves GOTO … CHECK, the game words FACE / ESCAPE / FOLLOW (arg = SkillKind)
  kIter    // MAP / FILTER / REDUCE / FOREACH (arg = IterKind, LLD §28.4)
};

class Compiler {
 public:
  static constexpr uint16_t kMaxWork = 256;

  Compiler(const Parser& p, const char* src, const TokenList& toks, Diagnostics& d)
      : m_parser(p), m_src(src), m_toks(toks), m_d(d) {}
  // False when the program does not fit (7010) - the reason is in Diagnostics.
  // lib with use_library (the developer switch, Tank Logo LLD §31.3): the image is copied in first, the child's
  // procedures counted on from it, and a library: true word compiles to a call of its library procedure.
  bool compile(const Node* program, bool handles_obstacles, Program& out, bool game = false,
               const LibraryImage* lib = nullptr, bool use_library = false);

 private:
  struct Work {
    const Node* n;
    const Node* next;  // the next child to compile
    int16_t proc;      // the word being compiled, -1 for the program
    uint8_t step;
    bool stmt;         // a statement (a child of a block or the program), not a value
    uint16_t p1;       // jump to patch / loop start
    uint16_t p2;
  };

  // compiler.cpp
  bool stepNode(Work& w);  // true when the node is done
  bool stepProgram(Work& w);
  bool stepDef(Work& w);
  bool stepBlock(Work& w);
  bool child(Work& w);  // pushes the next child; false when there is none
  void pushWork(const Node* n, int16_t proc);
  uint16_t emit(OpCode op, uint8_t a = 0, int32_t n = 0);
  void patch(uint16_t at);
  void line(const Node* n);
  void full(const Node* n, const char* what);
  WordRole role(int16_t word, uint8_t& arg) const;
  // compiler_expr.cpp
  bool leaf(const Work& w);
  bool stepOperator(Work& w);
  bool stepProcCall(Work& w);
  bool stepLibCall(Work& w);  // a library: true word with the switch on: a call of its library procedure
  void copyImage(Program& out);
  bool libraryCall(const Node* n) const;
  bool publicLibraryWord(int16_t proc) const;  // library mode: a FIND / FIND? / WANDER / EXPLORE procedure
  bool stepReporter(Work& w, WordRole r, uint8_t arg);
  int16_t wordConst(const Token& t, uint16_t skip);
  int16_t listConst(const Node* list);
  bool listItem(const Node* item, Value& out);
  int8_t inputIndex(int16_t proc, const Node* n) const;
  // compiler_stmt.cpp
  bool stepCall(Work& w);
  bool stepEffect(Work& w, uint8_t kind, uint8_t sub = 0);
  bool stepAsk(Work& w, uint8_t kind, uint8_t sub);
  bool stepRepeat(Work& w);
  bool stepForever(Work& w);
  bool stepLaunch(Work& w);
  bool stepIter(Work& w, uint8_t kind);           // compiler_iter.cpp
  bool callNamed(const Node* name, uint8_t kind);  // MAP "DOUBLE: ITEM(s), CALL
  bool stepIf(Work& w);
  bool stepIfElse(Work& w);
  bool stepWhile(Work& w);
  bool stepWaitUntil(Work& w);
  bool stepOutput(Work& w);
  bool stepStop(Work& w);

  const Parser& m_parser;
  const char* m_src;
  const TokenList& m_toks;
  Diagnostics& m_d;
  Program* m_out = nullptr;
  Work m_st[kMaxWork];
  uint16_t m_ns = 0;
  bool m_failed = false;
  const LibraryImage* m_lib = nullptr;  // the image in use (the switch on), else null
  uint8_t m_base = 0;  // the child's procedure i is procs[m_base + i]
};

}  // namespace logo
}  // namespace cq
