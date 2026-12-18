// The laptop Logo runner's link (bridge LLD R37.2, Plan S1): one JSON line per message both ways on stdin / stdout,
// {"fd":N,"text":"..."} - a WebSocket text frame from or to client fd - and, in only, {"fd":N,"open":true} /
// {"fd":N,"close":true} when the engine's socket opens or closes (host_link.py). Host only.
#pragma once

#include <optional>
#include <string>

namespace cq {
namespace host {

struct Frame {
  enum class Kind { kText, kOpen, kClose };
  int fd = -1;
  Kind kind = Kind::kText;
  std::string text;
};

class StdioLink {
 public:
  static std::optional<Frame> parse(const std::string& line);  // nullopt: not one of ours
  static std::string format(int fd, const std::string& text);  // one line, no newline
  static std::string quote(const std::string& s);              // a JSON string with its quotes
};

}  // namespace host
}  // namespace cq
