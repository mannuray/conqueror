// The laptop Logo runner's JSON lines (bridge LLD R37.2).
#include "host/stdio_link.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

namespace cq {
namespace host {
namespace {

// The value after "key": in a flat object, or npos.
size_t valueAt(const std::string& line, const char* key) {
  const std::string k = std::string("\"") + key + "\":";
  const size_t at = line.find(k);
  return at == std::string::npos ? at : at + k.size();
}

void putUtf8(unsigned long cp, std::string& out) {
  if (cp < 0x80) {
    out += static_cast<char>(cp);
  } else if (cp < 0x800) {
    out += static_cast<char>(0xC0 | (cp >> 6));
    out += static_cast<char>(0x80 | (cp & 0x3F));
  } else {
    out += static_cast<char>(0xE0 | (cp >> 12));
    out += static_cast<char>(0x80 | ((cp >> 6) & 0x3F));
    out += static_cast<char>(0x80 | (cp & 0x3F));
  }
}

// One escape at line[i] (after the backslash); i ends on its last character. False: cut short.
bool unescape(const std::string& line, size_t& i, std::string& out) {
  static const char kFrom[] = "ntrbf", kTo[] = "\n\t\r\b\f";
  const char c = line[i];
  if (c == 'u') {
    if (i + 4 >= line.size()) return false;
    putUtf8(strtoul(line.substr(i + 1, 4).c_str(), nullptr, 16), out);
    i += 4;
    return true;
  }
  const char* at = strchr(kFrom, c);
  out += at != nullptr && c != '\0' ? kTo[at - kFrom] : c;  // \" \\ \/ as themselves
  return true;
}

bool unquote(const std::string& line, size_t at, std::string& out) {
  if (at >= line.size() || line[at] != '"') return false;
  for (size_t i = at + 1; i < line.size(); ++i) {
    const char c = line[i];
    if (c == '"') return true;
    if (c != '\\') {
      out += c;
    } else if (++i >= line.size() || !unescape(line, i, out)) {
      return false;
    }
  }
  return false;
}

}  // namespace

std::optional<Frame> StdioLink::parse(const std::string& line) {
  const size_t fd_at = valueAt(line, "fd");
  if (fd_at == std::string::npos) return std::nullopt;
  Frame f;
  f.fd = atoi(line.c_str() + fd_at);
  if (valueAt(line, "open") != std::string::npos) {
    f.kind = Frame::Kind::kOpen;
    return f;
  }
  if (valueAt(line, "close") != std::string::npos) {
    f.kind = Frame::Kind::kClose;
    return f;
  }
  if (!unquote(line, valueAt(line, "text"), f.text)) return std::nullopt;
  return f;
}

std::string StdioLink::quote(const std::string& s) {
  std::string out = "\"";
  for (const char c : s) {
    switch (c) {
      case '"': out += "\\\""; break;
      case '\\': out += "\\\\"; break;
      case '\n': out += "\\n"; break;
      case '\r': out += "\\r"; break;
      case '\t': out += "\\t"; break;
      default:
        if (static_cast<unsigned char>(c) < 0x20) {
          char u[8];
          snprintf(u, sizeof(u), "\\u%04x", static_cast<unsigned>(c));
          out += u;
        } else {
          out += c;
        }
    }
  }
  return out + "\"";
}

std::string StdioLink::format(int fd, const std::string& text) {
  return "{\"fd\":" + std::to_string(fd) + ",\"text\":" + quote(text) + "}";
}

}  // namespace host
}  // namespace cq
