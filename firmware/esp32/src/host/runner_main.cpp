// cq-logo-run: the tank's Tank Logo runner on the laptop (bridge LLD R37.2, Plan S1). The bridge's own reader,
// checker, compiler, VMs, LogoController, SkillHub and motion layer, wired as on the tank; the engine on fd 1 and
// this run's page on fd 2 as JSON lines on stdin / stdout (host_link.py relays fd 1 to the engine's socket). The
// last line is the run's end: {"fd":0,"end":{"code":N,"s":S,"line":L}}.
//
//   cq-logo-run --program FILE [--library off] [--stop-cm 10] [--wait-engine-s 10]
//   cq-logo-run --check FILE [--library off] [--things ball,cup]   (Plan T1: the tank's check reply, exit 0 / 1)
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include <chrono>
#include <fstream>
#include <iostream>
#include <sstream>
#include <string>

#include "fakes/fake_ports.h"
#include "host/host_bridge.h"
#include "host/stdio_link.h"

using cq::host::StdioLink;

namespace {

constexpr int kEngine = 1;
constexpr int kPage = 2;

uint32_t nowMs() {
  static const auto t0 = std::chrono::steady_clock::now();
  return static_cast<uint32_t>(
      std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::steady_clock::now() - t0).count() + 1000);
}

void emit(int fd, const std::string& text) { std::cout << StdioLink::format(fd, text) << "\n" << std::flush; }

[[noreturn]] void end(int code, double s, int line, const char* why) {
  std::cout << "{\"fd\":0,\"end\":{\"code\":" << code << ",\"s\":" << s << ",\"line\":" << line;
  if (why != nullptr) std::cout << ",\"why\":" << StdioLink::quote(why);
  std::cout << "}}\n" << std::flush;
  exit(0);
}

int number(const std::string& json, const char* key, int fallback) {
  const std::string k = std::string("\"") + key + "\":";
  const size_t at = json.find(k);
  if (at == std::string::npos) return fallback;
  const char* v = json.c_str() + at + k.size();
  return *v == '"' ? 0 : atoi(v);  // "finished" -> 0
}

// One stdin line: the engine's socket opened / closed, or a frame from it.
void fromHostLink(const std::string& line) {
  const auto f = StdioLink::parse(line);
  if (!f || f->fd != kEngine) return;
  const uint32_t now = nowMs();
  if (f->kind == cq::host::Frame::Kind::kOpen) return cq::host::bridgeOpen(kEngine, now);
  if (f->kind == cq::host::Frame::Kind::kClose) return cq::host::bridgeClose(kEngine, now);
  if (f->text.find("\"t\":\"sim_telem\"") != std::string::npos) return cq::host::bridgeBody().onSimTelem(f->text, now);
  cq::host::bridgeText(kEngine, f->text, now);
}

void readStdin(std::string& buf) {
  pollfd p{0, POLLIN, 0};
  while (poll(&p, 1, 0) > 0 && (p.revents & (POLLIN | POLLHUP)) != 0) {
    char chunk[4096];
    const ssize_t n = read(0, chunk, sizeof chunk);
    if (n <= 0) end(-1, 0, 0, "host link closed");
    buf.append(chunk, static_cast<size_t>(n));
    size_t nl;
    while ((nl = buf.find('\n')) != std::string::npos) {
      fromHostLink(buf.substr(0, nl));
      buf.erase(0, nl + 1);
    }
  }
}

struct Args {
  std::string program, library = "off", check, things = "ball";
  int stop_cm = 10;
  double wait_engine_s = 10.0;
};

Args parseArgs(int argc, char** argv) {
  Args a;
  for (int i = 1; i + 1 < argc; i += 2) {
    const std::string k = argv[i];
    if (k == "--program") a.program = argv[i + 1];
    if (k == "--library") a.library = argv[i + 1];
    if (k == "--stop-cm") a.stop_cm = atoi(argv[i + 1]);
    if (k == "--wait-engine-s") a.wait_engine_s = atof(argv[i + 1]);
    if (k == "--check") a.check = argv[i + 1];
    if (k == "--things") a.things = argv[i + 1];
  }
  return a;
}

bool readProgram(const Args& a, std::string& out) {
  std::ifstream in(a.program);
  if (a.program.empty() || !in || (a.library != "off" && a.library != "on")) {
    fprintf(stderr, "usage: cq-logo-run --program FILE [--library off|on] [--stop-cm N] [--wait-engine-s S]\n");
    return false;
  }
  std::stringstream src;
  src << in.rdbuf();
  out = src.str();
  return true;
}

// Checks and starts the program once the engine is in (or the wait is over); its start time.
uint32_t start(const std::string& src, uint32_t now) {
  std::string why;
  const uint32_t prog = cq::host::bridgeCheck(src, why);
  if (prog == 0) end(atoi(why.c_str()) > 0 ? atoi(why.c_str()) : -1, 0, 0, why.c_str());
  cq::host::bridgeText(kPage, "{\"t\":\"logo_run\",\"id\":1,\"prog\":" + std::to_string(prog) + "}", now);
  return now;
}

// What the bridge sent this loop: out as lines; the run's end ends the runner.
void flush(double s) {
  float pan = 0, tilt = 0;
  if (cq::host::bridgeBody().camChanged(pan, tilt)) {
    char m[80];
    snprintf(m, sizeof m, "{\"t\":\"sim_cam\",\"pan\":%.1f,\"tilt\":%.1f}", pan, tilt);
    emit(kEngine, m);
  }
  if (cq::host::bridgeBody().motionWord()) end(-1, s, 0, "not in the sim");
  auto& sent = cq::fakes::world().sent;
  for (const auto& m : sent) {
    emit(m.fd, m.json);
    if (m.fd == kPage && m.json.find("\"t\":\"nack\",\"id\":1,") != std::string::npos) {
      end(-1, s, 0, m.json.c_str());  // logo_run refused: no run will end
    }
    if (m.fd == kPage && m.json.find("\"kind\":\"logo_ended\"") != std::string::npos) {
      end(number(m.json, "reason", -1), s, number(m.json, "line", 0), nullptr);
    }
  }
  sent.clear();
}

}  // namespace

// The bridge, the developer switch (Plan S2: a library that does not build ends the run at once) and the page.
void begin(const Args& a, uint32_t t0) {
  cq::host::bridgeBegin(static_cast<uint16_t>(a.stop_cm * 10), t0);
  if (a.library == "on" && !cq::host::bridgeSetLibrary(true)) end(-1, 0, 0, "library");
  cq::host::bridgeOpen(kPage, t0);
  cq::host::bridgeText(kPage, "{\"t\":\"hello\",\"client\":\"logo\",\"proto\":1}", t0);
}

// --check: the program checked as the tank checks it with the engine connected and these things known (Plan T1,
// AI engine LLD §34.6); the reply's JSON on stdout, exit 0 when it can run, 1 when not, 2 on bad arguments.
int checkOnly(const Args& a) {
  std::ifstream in(a.check);
  if (!in || (a.library != "off" && a.library != "on")) {
    fprintf(stderr, "usage: cq-logo-run --check FILE [--library off|on] [--things ball,cup]\n");
    return 2;
  }
  std::stringstream src;
  src << in.rdbuf();
  const uint32_t t0 = nowMs();
  cq::host::bridgeBegin(100, t0);
  if (a.library == "on" && !cq::host::bridgeSetLibrary(true)) return 2;
  std::string things;
  std::stringstream names(a.things);
  for (std::string w; std::getline(names, w, ',');) {
    if (w.empty()) continue;
    if (!things.empty()) things += ",";
    things += "{\"word\":" + StdioLink::quote(w) + ",\"names\":[" + StdioLink::quote(w) + "]}";
  }
  cq::host::bridgeOpen(kEngine, t0);
  cq::host::bridgeText(kEngine, "{\"t\":\"hello\",\"client\":\"ai-skills\",\"proto\":1,\"people\":true}", t0);
  cq::host::bridgeText(kEngine, "{\"t\":\"skill_things\",\"part\":1,\"of\":1,\"things\":[" + things + "]}", t0);
  cq::host::bridgeStep(t0 + 2);
  bool ok = false;
  std::cout << cq::host::bridgeCheckJson(src.str(), ok) << "\n" << std::flush;
  return ok ? 0 : 1;
}

int main(int argc, char** argv) {
  const Args a = parseArgs(argc, argv);
  if (!a.check.empty()) return checkOnly(a);
  std::string src;
  if (!readProgram(a, src)) return 2;
  const uint32_t t0 = nowMs();
  begin(a, t0);
  std::string buf;
  uint32_t started = 0, last_ping = t0;
  for (;;) {
    readStdin(buf);
    const uint32_t now = nowMs();
    const bool engine_in = cq::host::bridgeEngineReady() || now - t0 >= a.wait_engine_s * 1000;
    if (started == 0 && engine_in && cq::host::bridgeBodyReady()) started = start(src, now);
    if (now - last_ping >= 1000) {  // the page stays alive (the bridge closes a client silent for 3 s)
      last_ping = now;
      cq::host::bridgeText(kPage, "{\"t\":\"ping\",\"t0\":0}", now);
    }
    cq::host::bridgeStep(now);
    flush(started == 0 ? 0.0 : (now - started) / 1000.0);
    usleep(2000);
  }
}
