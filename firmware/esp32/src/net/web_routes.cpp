#include "net/web_routes.h"

#include <Arduino.h>
#include <lwip/sockets.h>
#include <string.h>

#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"

#include "core/etag.h"
#include "core/page_send.h"
#include "net/http_server.h"
#include "net/log.h"
#include "web_assets.h"

namespace cq {
namespace net {
namespace {

// R40: the page workers - created once, on core 0 below the httpd task's priority (5), so the httpd task (every STOP)
// always runs first. Their stack: the 256 B header block, httpd_send (lwIP) and a log line - 6 KB as the stream
// workers on the same send path (not measured; the tank check reads the high-water mark).
constexpr uint32_t kPageWorkerStack = 6144;
constexpr UBaseType_t kPageWorkerPrio = 4;
constexpr BaseType_t kPageWorkerCore = 0;

core::PageSlots g_slots(core::kPageJobsMax);
QueueHandle_t g_jobs = nullptr;  // async request copies; as long as the slots, so a post with a slot never fails
bool g_workers = false;          // false: workers not started - bodies are sent in place, as before R40

// Review E-B3: a page the browser already holds (its If-None-Match names this build's tag) is answered 304 with no
// body; `no-cache` stays, so the browser asks every time and an OTA update (a new tag) shows at once.
bool unchanged(httpd_req_t* req, const web::Asset* a) {
  char h[96];
  const size_t n = httpd_req_get_hdr_value_len(req, "If-None-Match");
  if (n == 0 || n >= sizeof h || httpd_req_get_hdr_value_str(req, "If-None-Match", h, sizeof h) != ESP_OK) return false;
  return core::etagMatches(h, a->etag);
}

// lwIP calls a socket writable only with at least TCP_SNDLOWAT (2873 B) free: a small body then never waits.
bool writable(int fd) {
  fd_set w;
  FD_ZERO(&w);
  FD_SET(fd, &w);
  timeval none{0, 0};
  return select(fd + 1, nullptr, &w, nullptr, &none) > 0;
}

void cacheHeaders(httpd_req_t* req, const web::Asset* a) {
  httpd_resp_set_hdr(req, "Cache-Control", "no-cache");  // an OTA update shows up at once
  httpd_resp_set_hdr(req, "ETag", a->etag);
}

esp_err_t sendInPlace(httpd_req_t* req, const web::Asset* a) {
  cacheHeaders(req, a);
  httpd_resp_set_type(req, a->type);
  if (a->gzip) httpd_resp_set_hdr(req, "Content-Encoding", "gzip");
  return httpd_resp_send(req, reinterpret_cast<const char*>(a->data), static_cast<ssize_t>(a->len));
}

esp_err_t sendNotModified(httpd_req_t* req, const web::Asset* a) {
  cacheHeaders(req, a);
  httpd_resp_set_status(req, "304 Not Modified");
  return httpd_resp_send(req, nullptr, 0);
}

// Both page slots busy (two phones loading pages): a tiny page that loads itself again in a second - browsers do not
// retry a 503 on their own. Far under the send buffer, so it never waits.
esp_err_t busy(httpd_req_t* req) {
  httpd_resp_set_status(req, "503 Service Unavailable");
  httpd_resp_set_type(req, "text/html; charset=utf-8");
  httpd_resp_set_hdr(req, "Retry-After", "1");
  httpd_resp_set_hdr(req, "Cache-Control", "no-store");
  static const char kPage[] =
      "<!DOCTYPE html><meta http-equiv=\"refresh\" content=\"1\"><p>Busy - loading again in a second";
  return httpd_resp_send(req, kPage, HTTPD_RESP_USE_STRLEN);
}

// The httpd task only hands the request over: a slot first (none: 503 at once), then the async copy, then the queue.
esp_err_t handOver(httpd_req_t* req) {
  if (!g_slots.take()) return busy(req);
  httpd_req_t* copy = nullptr;
  if (httpd_req_async_handler_begin(req, &copy) != ESP_OK) {
    g_slots.give();
    return busy(req);
  }
  if (xQueueSend(g_jobs, &copy, 0) != pdTRUE) {  // cannot happen while the queue is as long as the slots
    httpd_req_async_handler_complete(copy);
    g_slots.give();
    return busy(req);  // the original req is still ours to answer
  }
  return ESP_OK;
}

esp_err_t serveAsset(httpd_req_t* req) {
  const web::Asset* a = static_cast<const web::Asset*>(req->user_ctx);
  const bool same = unchanged(req, a);
  const core::PageRoute route =
      g_workers ? core::routePage(same, a->len, writable(httpd_req_to_sockfd(req)))
                : (same ? core::PageRoute::kNotModified : core::PageRoute::kInPlace);
  if (route == core::PageRoute::kNotModified) return sendNotModified(req, a);
  if (route == core::PageRoute::kInPlace) return sendInPlace(req, a);
  return handOver(req);
}

// ---- the worker side: the request is an async copy; the httpd task does not touch its socket meanwhile ----

int reqSend(void* ctx, const char* buf, size_t len) {  // each call waits at most the socket's 1 s send timeout
  const int n = httpd_send(static_cast<httpd_req_t*>(ctx), buf, len);
  return n == HTTPD_SOCK_ERR_TIMEOUT ? 0 : n;
}

uint32_t nowMs(void*) { return millis(); }

// A body cut short never stays on a keep-alive socket: the session is closed. Order as in the stream (review I1):
// hand the request back first (it frees req - so the handle and fd are taken before), then queue the close.
void servePage(httpd_req_t* req) {
  const web::Asset* a = static_cast<const web::Asset*>(req->user_ctx);  // copied with the request
  core::PageBody body;
  body.type = a->type;
  body.etag = a->etag;
  body.gzip = a->gzip;
  body.data = a->data;
  body.len = a->len;
  const core::PageTxPort port{reqSend, nowMs, req};
  core::PageSender sender;
  const core::PageSender::Result r = sender.send(port, body);
  httpd_handle_t server = req->handle;
  const int fd = httpd_req_to_sockfd(req);
  httpd_req_async_handler_complete(req);  // also wakes the httpd task's select() for the socket's next request
  // Known tiny window, as in the stream: the server could close this fd and give its number to a new client before
  // the queued close runs (wider here: the worker runs below the httpd task). Accepted, as there.
  if (r != core::PageSender::Result::kSent) {
    httpd_sess_trigger_close(server, fd);
    logf("http: %s to fd %d %s - closed", a->uri, fd, core::pageResultName(r));
  }
  g_slots.give();
}

void pageWorker(void*) {
  for (;;) {
    httpd_req_t* req = nullptr;
    if (xQueueReceive(g_jobs, &req, portMAX_DELAY) == pdTRUE && req != nullptr) servePage(req);
  }
}

bool startWorkers() {
  g_jobs = xQueueCreate(core::kPageJobsMax, sizeof(httpd_req_t*));
  if (g_jobs == nullptr) return false;
  for (uint8_t i = 0; i < core::kPageJobsMax; ++i) {  // one worker per slot: a slow phone never holds another's page
    if (xTaskCreatePinnedToCore(pageWorker, "cq-page", kPageWorkerStack, nullptr, kPageWorkerPrio, nullptr,
                                kPageWorkerCore) != pdPASS) {
      return i > 0;  // a worker already waits on the queue: it serves the jobs alone
    }
  }
  return true;
}

}  // namespace

void webRoutesRegister() {
  g_workers = startWorkers();
  if (!g_workers) logf("http: page workers not started - page bodies sent on the httpd task");
  for (size_t i = 0; i < web::kAssetCount; ++i) {
    httpd_uri_t u{};
    u.uri = web::kAssets[i].uri;
    u.method = HTTP_GET;
    u.handler = serveAsset;
    u.user_ctx = const_cast<web::Asset*>(&web::kAssets[i]);
    httpd_register_uri_handler(httpServer(), &u);
  }
  logf("http: %u static assets (page %u B gzipped)", static_cast<unsigned>(web::kAssetCount),
       static_cast<unsigned>(web::kAssets[0].len));
}

}  // namespace net
}  // namespace cq
