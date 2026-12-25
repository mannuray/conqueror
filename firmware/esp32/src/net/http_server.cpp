#include "net/http_server.h"

#include <Arduino.h>
#include <freertos/ringbuf.h>
#include <errno.h>
#include <lwip/sockets.h>
#include <string.h>

#include <atomic>

#include "board_config.h"
#include "core/ws_codec.h"
#include "core/ws_json.h"
#include "core/ws_sender.h"
#include "net/link_task.h"
#include "net/log.h"

namespace cq {
namespace net {
namespace {

// Review E-B2 (design-notes §288): every outgoing message is one variable-size item in a byte ring in PSRAM - the fd,
// then the text - written once by the link task and sent by the httpd task straight from the ring (was: a fixed 392 B
// or 3.6 KB queue item copied three times). One ring keeps every client's messages in the order they were sent. Its
// size holds everything the two queues held (24 small + 2 big replies), so nothing fits less than before.
constexpr size_t kRingBytes = 24 * 1024;  // 24 x 396 + 2 x 3 596 B, + one big item lost at the wrap

httpd_handle_t g_server = nullptr;
RingbufHandle_t g_ring = nullptr;
std::atomic<bool> g_work_pending{false};
std::atomic<bool> g_holding{false};  // a stuck client's message is held: the link task kicks a pass every 100 ms
std::atomic<uint32_t> g_dropped{0};
core::WsSender g_sender;  // httpd task only
uint32_t g_sender_dropped = 0;

void queueSendWork();

// ---- the send pass's ports (R39.3): the ring, the session, select() for "can take a frame now", the send ----
bool takeItem(void*, core::WsOut& out) {
  size_t n = 0;
  auto* item = static_cast<uint8_t*>(xRingbufferReceive(g_ring, &n, 0));
  if (item == nullptr) return false;
  memcpy(&out.fd, item, sizeof out.fd);
  out.data = reinterpret_cast<const char*>(item + sizeof out.fd);
  out.len = static_cast<uint16_t>(n - sizeof out.fd);
  out.item = item;
  return true;
}

void itemDone(void*, const core::WsOut& m) { vRingbufferReturnItem(g_ring, m.item); }  // only after the send

bool liveSession(void*, int fd) { return httpd_ws_get_fd_info(g_server, fd) == HTTPD_WS_CLIENT_WEBSOCKET; }

// lwIP calls a socket writable only with at least TCP_SNDLOWAT (2873 B) free: a message up to that size never waits.
bool canTake(void*, int fd) {
  fd_set w;
  FD_ZERO(&w);
  FD_SET(fd, &w);
  timeval none{0, 0};
  return select(fd + 1, nullptr, &w, nullptr, &none) > 0;
}

bool sendFrame(void*, const core::WsOut& m) {
  httpd_ws_frame_t f{};
  f.final = true;
  f.type = HTTPD_WS_TYPE_TEXT;
  f.payload = reinterpret_cast<uint8_t*>(const_cast<char*>(m.data));
  f.len = m.len;
  return httpd_ws_send_frame_async(g_server, m.fd, &f) == ESP_OK;
}

// A WS session's send (R39.3): a short write (the 100 ms send timeout ran out part-way) is a failure, never a partial
// count, so a broken frame always closes the client instead of running into the next frame.
int sendWhole(httpd_handle_t, int fd, const char* buf, size_t len, int flags) {
  const int n = send(fd, buf, len, flags);
  if (n >= 0 && static_cast<size_t>(n) == len) return n;
  return (n < 0 && errno != EAGAIN && errno != EINTR) ? HTTPD_SOCK_ERR_FAIL : HTTPD_SOCK_ERR_TIMEOUT;
}

void closeClient(void*, int fd) { httpd_sess_trigger_close(g_server, fd); }  // kWsClose follows: link_task drops it

// Review I2 / P2.7 (R39.3): the httpd task also receives every drive / STOP, so a pass is bounded and never waits on
// a client - a full socket's message is held and tried again; a client stuck for 1 s is closed.
void sendWork(void*) {
  g_work_pending = false;  // cleared first: a message posted while we drain queues new work
  static const core::WsTxPort port{takeItem, itemDone, liveSession, canTake, sendFrame, closeClient, nullptr};
  const core::WsSender::Pass p = g_sender.pass(port, millis());
  g_dropped += g_sender.dropped() - g_sender_dropped;
  g_sender_dropped = g_sender.dropped();
  g_holding = p == core::WsSender::Pass::kHolding;
  if (p == core::WsSender::Pass::kMore) queueSendWork();  // the rest next pass; a held one waits for a kick
}

void queueSendWork() {
  bool expected = false;
  if (g_work_pending.compare_exchange_strong(expected, true) &&
      httpd_queue_work(g_server, sendWork, nullptr) != ESP_OK) {
    g_work_pending = false;
  }
}

// One marker per WebSocket session: set when link_task has been told about the client.
uint8_t g_ws_open_marker = 0;
constexpr int kStopPostTries = 10;  // linkPost waits 100 ms per try: up to 1 s, only if link_task is stuck
void noFree(void*) {}  // the marker is static; httpd must not free it

void postWsOpen(httpd_req_t* req, int fd) {
  LinkCommand cmd{};
  cmd.kind = LinkCommand::Kind::kWsOpen;
  cmd.fd = fd;
  // Review 2026-12-24: mark the session only when link_task was told, so a lost kWsOpen is posted again on the
  // next frame instead of leaving a client link_task never heard of.
  if (!linkPost(cmd, false)) {
    logf("ws: open of fd %d not delivered to link_task - retried on the next frame", fd);
    return;
  }
  req->sess_ctx = &g_ws_open_marker;
  req->free_ctx = noFree;
  // R39.3: a frame larger than the free space a writable socket guarantees waits at most this long, not 1 s.
  timeval tv{0, static_cast<suseconds_t>(core::kWsSendTimeoutMs * 1000)};
  setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof tv);
  httpd_sess_set_send_override(g_server, fd, sendWhole);
}

// A STOP must not be lost to a full queue (review 2026-12-24): retry like a close, then log it. The Uno's deadman
// and link-loss stop remain the backstop if link_task is stuck.
bool postStop(const LinkCommand& cmd) {
  for (int i = 0; i < kStopPostTries; ++i) {
    if (linkPost(cmd, true)) return true;
  }
  logf("ws: STOP from fd %d not delivered to link_task", cmd.fd);
  return false;
}

// The frame text into the link command; review M7: too long for link_q - a stop must still stop, so it is forwarded
// as a short stop (same id); anything else gets len 0 and link_task answers nack INVALID_COMMAND.
void copyText(LinkCommand& cmd, const uint8_t* buf, size_t len) {
  if (len < sizeof(cmd.text)) {
    memcpy(cmd.text, buf, len);
    cmd.text[len] = '\0';
    cmd.len = static_cast<uint16_t>(len);
    return;
  }
  const core::WsCommand big = core::parseWsCommand(reinterpret_cast<const char*>(buf), len);
  if (big.kind != core::WsCmdKind::kStop) return;
  const int n = big.has_id ? snprintf(cmd.text, sizeof(cmd.text), "{\"t\":\"stop\",\"id\":%ld}", static_cast<long>(big.id))
                           : snprintf(cmd.text, sizeof(cmd.text), "{\"t\":\"stop\"}");
  cmd.len = static_cast<uint16_t>(n);
}

esp_err_t wsHandler(httpd_req_t* req) {
  const int fd = httpd_req_to_sockfd(req);
  if (req->method == HTTP_GET) {  // handshake (only if the IDF build calls the handler for it)
    postWsOpen(req, fd);
    return ESP_OK;
  }
  // Arduino-ESP32 3.3 / IDF 5.5 does not call the handler for the handshake (and its post-handshake
  // callback is compiled out), so a client is announced to link_task on its first frame. The page
  // sends `hello` right after connecting, so it is registered before any drive (bench 2026-10-13).
  if (req->sess_ctx == nullptr) postWsOpen(req, fd);
  static uint8_t buf[512];  // httpd task only
  httpd_ws_frame_t f{};
  esp_err_t err = httpd_ws_recv_frame(req, &f, 0);  // length first
  if (err != ESP_OK) return err;
  if (f.len >= sizeof(buf)) return ESP_FAIL;  // oversized: httpd closes the socket
  f.payload = buf;
  err = httpd_ws_recv_frame(req, &f, f.len);
  if (err != ESP_OK) return err;
  if (f.type != HTTPD_WS_TYPE_TEXT) return ESP_OK;
  static uint32_t s_post_seq = 0;  // httpd task only: one running number for all WS texts
  LinkCommand cmd{};
  cmd.kind = LinkCommand::Kind::kWsText;
  cmd.fd = fd;
  cmd.post_seq = ++s_post_seq;
  copyText(cmd, buf, f.len);
  // STOP fast path (R2.11): `stop` jumps to the queue front. link_task's StopBarrier drops any
  // drive / cam_joy posted before it, so an older drive can never restart the tank after it.
  const bool stop = core::wsIsStop(cmd.text, cmd.len);  // review E-B6: kind first, the full parse only for a stop
  const bool posted = stop ? postStop(cmd) : linkPost(cmd, false);
  if (!posted) ++g_dropped;
  return ESP_OK;
}

void onSockClose(httpd_handle_t, int fd) {
  LinkCommand cmd{};
  cmd.kind = LinkCommand::Kind::kWsClose;  // link_task ignores sockets that were plain HTTP
  cmd.fd = fd;
  // Review M6: a lost kWsClose would leave a ghost client whose fd number gets reused. linkPost
  // waits 100 ms per try; link_task drains every 2 ms, so this only loops if link_task is stuck.
  bool posted = false;
  for (int i = 0; i < 10 && !posted; ++i) posted = linkPost(cmd, false);
  if (!posted) logf("ws: close of fd %d not delivered to link_task", fd);
  close(fd);  // with a close_fn set, the application closes the socket
}

}  // namespace

bool httpServerStart() {
  g_ring = xRingbufferCreateWithCaps(kRingBytes, RINGBUF_TYPE_NOSPLIT, MALLOC_CAP_SPIRAM);  // once, at startup
  if (g_ring == nullptr) g_ring = xRingbufferCreate(kRingBytes, RINGBUF_TYPE_NOSPLIT);  // no PSRAM
  httpd_config_t cfg = HTTPD_DEFAULT_CONFIG();
  cfg.server_port = board::kHttpPort;
  cfg.ctrl_port = 32768;
  cfg.max_open_sockets = 6;  // 4 WS + 2 page loads; lwIP budget: Task 1 Step 6. R40: > the async jobs (2 pages + 1 Logo)
  cfg.max_uri_handlers = 20;  // Plan N3: + 5 Tank Logo handlers
  cfg.uri_match_fn = httpd_uri_match_wildcard;  // /logo/programs/<name>
  cfg.lru_purge_enable = true;
  cfg.stack_size = 6144;
  cfg.core_id = 0;
  cfg.close_fn = onSockClose;
  // s (default 5): small replies on this task; the page workers' sends wait this per call, bounded in all (R40);
  // WS sockets 100 ms and never written when full (R39.3)
  cfg.send_wait_timeout = 1;
  cfg.recv_wait_timeout = 1;
  if (httpd_start(&g_server, &cfg) != ESP_OK) {
    logf("http: start failed");
    return false;
  }
  httpd_uri_t ws{};
  ws.uri = "/ws";
  ws.method = HTTP_GET;
  ws.handler = wsHandler;
  ws.is_websocket = true;
  httpd_register_uri_handler(g_server, &ws);
  logf("http: port %u, WebSocket /ws", board::kHttpPort);
  return true;
}

httpd_handle_t httpServer() { return g_server; }

bool wsSend(int fd, const char* json, size_t len) {  // link task only (the ring's one writer)
  if (g_server == nullptr || g_ring == nullptr || len == 0 || len > core::kWsBigMax) return false;
  void* item = nullptr;
  if (xRingbufferSendAcquire(g_ring, &item, sizeof fd + len, 0) != pdTRUE || item == nullptr) {
    ++g_dropped;  // full: dropped and counted, as the queues did
    return false;
  }
  memcpy(item, &fd, sizeof fd);
  memcpy(static_cast<uint8_t*>(item) + sizeof fd, json, len);
  xRingbufferSendComplete(g_ring, item);
  queueSendWork();
  return true;
}

bool wsClose(int fd) {
  // Only a live WebSocket session (review M6: never close an unrelated session that reused the fd).
  if (g_server == nullptr || httpd_ws_get_fd_info(g_server, fd) != HTTPD_WS_CLIENT_WEBSOCKET) {
    return false;
  }
  return httpd_sess_trigger_close(g_server, fd) == ESP_OK;
}

uint32_t wsDropped() { return g_dropped; }

void wsKick() {  // link task, every 100 ms: a held message is tried again
  if (g_holding) queueSendWork();
}

}  // namespace net
}  // namespace cq
