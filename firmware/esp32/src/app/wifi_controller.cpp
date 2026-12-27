// The WiFi controller (bridge LLD R41): today's WiFi code, moved from SettingsController unchanged.
#include "app/wifi_controller.h"

#include <stdio.h>
#include <string.h>

#include "board_config.h"
#include "core/wifi_policy.h"
#include "ports/log_out.h"
#include "ports/wifi_control.h"

namespace cq {
namespace app {
namespace {

// The WiFi request a confirmed change becomes (wifi_save / wifi_forget / wifi_mode / ap_password).
bool wifiRequestOf(const core::PendingChange& ch, core::WifiRequest& r) {
  r.fd = ch.fd;
  r.id = ch.id;
  r.slot = ch.slot;
  r.ap = ch.ap;
  switch (ch.kind) {
    case core::ChangeKind::kWifiSave: r.kind = core::WifiRequest::Kind::kSave; break;
    case core::ChangeKind::kWifiForget: r.kind = core::WifiRequest::Kind::kForget; break;
    case core::ChangeKind::kWifiMode: r.kind = core::WifiRequest::Kind::kMode; break;
    case core::ChangeKind::kApPassword: r.kind = core::WifiRequest::Kind::kApPassword; break;
    default: return false;
  }
  snprintf(r.ssid, sizeof(r.ssid), "%s", ch.ssid);
  snprintf(r.pass, sizeof(r.pass), "%s", ch.pass);
  return true;
}

// The change a page command asks for; false: not a change.
bool changeOf(const core::WsCommand& c, core::PendingChange& ch) {
  switch (c.kind) {
    case core::WsCmdKind::kWifiSave:
      ch.kind = core::ChangeKind::kWifiSave;
      snprintf(ch.ssid, sizeof(ch.ssid), "%s", c.ssid);
      snprintf(ch.pass, sizeof(ch.pass), "%s", c.password);
      break;
    case core::WsCmdKind::kWifiForget: ch.kind = core::ChangeKind::kWifiForget; break;
    case core::WsCmdKind::kWifiMode: ch.kind = core::ChangeKind::kWifiMode; break;
    case core::WsCmdKind::kApPassword:
      ch.kind = core::ChangeKind::kApPassword;
      snprintf(ch.pass, sizeof(ch.pass), "%s", c.password);
      break;
    default: return false;
  }
  ch.slot = c.slot;
  ch.ap = c.wifi_ap;
  return true;
}

bool wifiIsAp() {
  core::WifiSnapshot s;
  ports::wifiSnapshot(s);
  return strcmp(s.mode, "ap") == 0;
}

}  // namespace

uint32_t WifiController::tankMs() const {
  return m_link.snapshot().fast_valid ? m_link.snapshot().fast.uno_ms : 0;
}

void WifiController::sendStatus(int fd) {
  core::WifiSnapshot s;
  ports::wifiSnapshot(s);
  char host[40];
  snprintf(host, sizeof(host), "%s.local", board::kHostname);
  const core::WifiStatusView v{s.mode, s.ssid, s.rssi, s.ip, host, {s.saved[0], s.saved[1], s.saved[2]}, s.n_saved,
                               board::kFallbackSsid};
  m_out.to(fd, core::jsonWifiStatus(m_out.buf(), m_out.cap(), v));
}

void WifiController::pushFeedback(bool to_ap) {  // jingle + blue (home) / white (own AP) blink
  core::AckedOp snd;
  snd.kind = core::AckedOp::Kind::kSound;
  snd.a = static_cast<uint8_t>(proto::SoundId::kJingle);
  // Review 2: the jingle and the blink are a courtesy; a full queue drops them on purpose (the WiFi switch goes on,
  // the page says the new mode), so their results are not checked.
  (void)m_h.queue_op(snd);
  core::AckedOp led;
  led.kind = core::AckedOp::Kind::kLed;
  led.a = static_cast<uint8_t>(proto::LedMode::kBlink);
  led.r = to_ap ? 255 : 0;
  led.g = to_ap ? 255 : 0;
  led.b = 255;
  led.period_ms = 200;
  led.duration_ms = 3000;
  (void)m_h.queue_op(led);
}

void WifiController::onScan(int fd, int32_t id) {
  core::WifiRequest r;
  r.kind = core::WifiRequest::Kind::kScan;
  r.fd = fd;
  r.id = id;
  if (!ports::wifiPost(r)) m_out.nack(fd, id, core::BridgeReason::kBusy);
}

void WifiController::onCommand(int fd, int32_t id, const core::WsCommand& c, uint32_t now) {
  if (c.kind == core::WsCmdKind::kWifiStatus) return sendStatus(fd);
  if (c.kind == core::WsCmdKind::kWifiScan) return onScan(fd, id);
  core::PendingChange ch;
  ch.fd = fd;
  ch.id = id;
  if (changeOf(c, ch)) m_desk.ask(ch, now);
}

void WifiController::apply(core::PendingChange& ch) {
  core::WifiRequest r;
  wifiRequestOf(ch, r);
  if (ch.kind == core::ChangeKind::kWifiMode) pushFeedback(ch.ap);
  memset(ch.pass, 0, sizeof(ch.pass));
  if (!ports::wifiPost(r)) m_out.nack(ch.fd, ch.id, core::BridgeReason::kBusy);
  memset(r.pass, 0, sizeof(r.pass));
}

void WifiController::toggle() {
  const bool to_ap = !wifiIsAp();
  core::WifiRequest r;
  r.kind = core::WifiRequest::Kind::kMode;
  r.ap = to_ap;
  if (!ports::wifiPost(r)) {  // deep review 2: nothing switches, so no "switched" jingle
    ports::logLine("wifi: double press refused - the WiFi queue is full");
    return;
  }
  pushFeedback(to_ap);
  ports::logLine("wifi: double press - %s", to_ap ? "own AP" : "home WiFi");
}

void WifiController::onResult(const core::WifiResult& res, uint32_t now) {
  static const char* const kWhat[] = {"wifi_status", "wifi_scan", "wifi_save", "wifi_forget", "wifi_mode",
                                      "ap_password"};
  if (res.kind == core::WifiResult::Kind::kModeChanged) {  // Plan O: 0 home, 1 own AP (forced), 2 fallback AP
    const auto m = static_cast<core::WifiMode>(res.id);
    const int32_t a = m == core::WifiMode::kStation ? 0 : (m == core::WifiMode::kForcedAp ? 1 : 2);
    m_log.add(core::LogKind::kWifiMode, a, 0, "", tankMs(), now);
    return;
  }
  if (res.kind == core::WifiResult::Kind::kStatus || res.kind == core::WifiResult::Kind::kApplied) {
    if (res.kind == core::WifiResult::Kind::kApplied) {
      m_out.to(res.fd, core::jsonConfirmed(m_out.buf(), m_out.cap(), res.req < 6 ? kWhat[res.req] : "wifi"));
    }
    return sendStatus(res.fd);
  }
  if (res.kind == core::WifiResult::Kind::kScan) {
    core::WifiSnapshot s;
    ports::wifiSnapshot(s);
    return m_out.to(res.fd, core::jsonWifiScan(m_out.buf(), m_out.cap(), s.scan, s.n_scan));
  }
  m_out.to(res.fd, core::jsonNackMessage(m_out.buf(), m_out.cap(), res.id, core::BridgeReason::kInvalidCommand, res.text));
}

void WifiController::tick(uint32_t now) {
  core::WifiResult res;
  while (ports::wifiPoll(res)) onResult(res, now);
}

}  // namespace app
}  // namespace cq
