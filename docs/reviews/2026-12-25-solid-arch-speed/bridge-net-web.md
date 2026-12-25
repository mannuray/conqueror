# Review: ESP32 bridge platform side and pages (net/, host/, main.cpp, web/)

**Verdict.** The structure is sound. There is one writer per resource: the link task owns the UART and the controllers, the httpd task owns the sockets, and the Logo worker owns checks and flash. Slow work is moved off the WebSocket task (`/logo/*` async jobs, stream workers, the source archive on port 81). Memory is placed on purpose (PSRAM ring, `inPsram`), and the pages' MVC (cqLink, TankModel, views) is clean and tested in node.

The real problems are on the **STOP feedback path** and in **one httpd task doing both STOP reception and blocking sends**. Next comes a likely camera frame split between two viewers. The rest is duplication and small resource issues. I found nothing that weakens the brake, the deadman, link-loss, the envelope or the keep-out.

## Findings (most important first)

**F1. Safety (feedback). STOP through its own socket usually stops the tank, then says "Couldn't reach the tank".**
- **Where:** `web/bar.js:57-63` (`stopOnce` sends hello, stop, logo_stop in one burst); `src/net/http_server.cpp:152-157` (the stop goes to the queue front); `src/app/drive_controller.cpp:87` (`if (!ws.contains(fd)) return;` comes before `m_uno.waitStop(fd, id)`).
- **Problem:**
  - The three frames reach httpd within microseconds. The link task drains every 2 ms, so the queue becomes `[stop, kWsOpen, hello]`.
  - The STOP is carried out, which is good. But the fd is not a client yet, so no ack is ever sent. `stopOnce` waits for the ack of id 1, times out after 2 s and reports failure.
  - With 4 clients already connected, the fd is refused and closed, so again no ack.
  - `test_command_router:142` checks only that the stop reaches the Uno, not that it is answered.
- **Scenario:** the phone's link is quiet or down and an adult presses STOP. The tank stops, but the screen says "Couldn't reach the tank - use another STOP" and the adult hunts for another STOP. In the safety path, the feedback is wrong.
- **Change (two parts, both needed):**
  - In `DriveController::onStop`, when the fd is not a client, still `waitStop` and answer through a raw send that checks only `httpd_ws_get_fd_info` (wsSend already does).
  - Or send `stop` first in `stopOnce`, and add a host test "stop before open is acked".
- **Size:** S. **Confidence:** plausible. The ordering is confirmed by reading; whether it actually happens depends on timing. Check on the tank: press Help → STOP with no other page open.

**F2. Safety (latency). One httpd task receives every STOP and also does blocking sends.**
- **Where:** `http_server.cpp:37-62` (`SendPass`, `httpd_ws_send_frame_async`), `:192` (`send_wait_timeout = 1`), `web_routes.cpp:31` (pages of 30-38 KB gzipped sent in place).
- **Problem:**
  - lwIP's TCP send buffer is 5,744 B (`CONFIG_LWIP_TCP_SND_BUF_DEFAULT`, read from the esp32s3 sdkconfig).
  - A phone on weak WiFi, or one asleep with a full window, blocks `send()` up to 1 s for each failing client before it is marked failed.
  - A page load to a slow client can hold the task for several hundred ms.
  - During that time `wsHandler` cannot read anyone's frames, including another device's STOP.
- **Scenario:** a Logo or skill run is moving the tank. The link task drives it, so the 300 ms deadman does not apply. A laptop STOP waits up to about 1 s behind a phone's stuck send. Manual stick driving is covered by the deadman.
- **Change:**
  - Do the WS sends on their own task (or `MSG_DONTWAIT` plus a check that the socket can take the bytes), so the receive path never waits on a send.
  - Serve page bodies with async handlers, as `/logo/*` already is.
- **Size:** M. **Confidence:** the blocking behaviour is confirmed by reading; the delay figures are reasoned, not measured.

**F3. Speed. Two stream viewers probably split the camera's frames instead of sharing them.**
- **Where:** `stream_server.cpp:57` (each viewer calls `cameraGrab()` itself), `camera_service.cpp:117-120` (`fb_count = 2`, `CAMERA_GRAB_LATEST`).
- **Problem:**
  - esp32-camera hands each frame buffer to one caller only.
  - With the engine (AI helper) and a phone both viewing, each gets about half the sensor rate. While both hold a buffer during a slow WiFi send, the sensor has no free buffer.
  - The page's `fps / viewers` (basic_drive.html:723) only shows that deliveries are counted together.
- **Scenario:** opening the drive page's video while `cq-drive serve` runs lowers the engine's pictures/s, which feeds the map, FIND and the person watch. Design-notes §55 recorded 12.7 fps for the second viewer, with no comparison.
- **Change:** one grabber task holds the latest frame with a reference count and fans it out to N viewers. The buffer is released when the last viewer has sent it, and a slow viewer skips frames instead of pinning one.
- **Size:** M. **Confidence:** plausible, from the library's behaviour (its source is precompiled and not on this machine). Check on the tank: the engine's fps with and without a phone viewer.

**F4. Architecture. The bridge's whole wiring exists twice: `net/link_task.cpp:159-345` and `host/host_bridge.cpp:95-300`.**
- **Problem:**
  - About 200 lines of hook lambdas are copied: Views, Events, Settings, Logo, Game, Clients, and the step order.
  - After renaming `g_x` to `P->x`, I diffed them. Today they differ only in the intended platform points: `take`, `startMotion`, the clock, the library switch. The step order matches.
  - This wiring is safety-relevant: the game gate is set before any DRIVE, the close fan-out has a set order (engine gone → game held → skill ends → drive releases), and stalls are filtered into caught.
  - The sim's "0 touches" is only evidence for the tank while the two copies stay identical by hand.
- **Change:**
  - Move the controllers and `wire*()` into one `app/bridge_wiring.{h,cpp}` (a `BridgeParts` struct plus `wireAll(parts, PlatformHooks)`). `PlatformHooks` would hold take, start-motion filter, now-ms and library on/set.
  - Then `link_task.cpp` keeps only the RTOS loop and status, and `host_bridge.cpp` keeps only the fakes.
  - At the same time, split `LogoController::Hooks` (22 function pointers across drive, owner, motion, Uno, skill and game) into role structs (DriveHooks, GameHooks, SkillHooks). That is the interface-segregation fix, and it makes the shared wiring easy to read.
- **Size:** M. **Confidence:** confirmed (diffed). No drift yet.

**F5. Speed / resources. NVS writes on the link task while a run may continue.**
- **Where:** `app/motion_controller.cpp:110` (`saveCoast` after each turn's coast reading) and `:323` (`saveRoll` after each move), called from the link task's 2 ms loop.
- **Problem:**
  - The averages change by small steps, so many turns in a Logo square each write flash.
  - A flash write stalls cached code on both cores: usually about 1-3 ms, tens of ms when an NVS page fills and is erased.
  - Reasoned figures, not measured. The 300 ms deadman and the Uno's own brake are not at risk.
  - Moving the write to another task would not help (the stall hits both cores). Deferring it would.
- **Change:** keep the value in RAM and save it once the tank is idle (no motion, no program), or on a 30 s debounce. Camera settings already save off the link task.
- **Size:** S. **Confidence:** call sites confirmed; cost reasoned.

**F6. Robustness. `logoRunReady()` is never called.**
- **Where:** `net/logo_worker.cpp:186`; `link_task.cpp:349` builds the LogoController from `logoRunningProgram()`.
- **Problem:** if neither PSRAM nor 46 KB of internal RAM is free, `g_run` is null and the program is used through a null reference at boot.
- **Change:** check `logoRunReady()` in `linkTaskStart` and build the controller over a static fallback, or log and refuse `logo_run`.
- **Size:** S. **Confidence:** confirmed by reading; unlikely on N8R8.

**F7. Architecture (cost of a decision). The drive page keeps its own copy of the TankModel's rules.**
- **Where:** `web/basic_drive.html:420-445`. LLD R31 deliberately gives it no strip.
- **Problem:** owner and "busy" state, the battery mean and its USB reset, the 5.5 V USB rule, and battery colour by flags exist both here and in `tank_model.js`. A rule change (say, a new flag) must be made twice. `DriveModel.mightDrive` reads the page's own copy of owner state.
- **Change:** pass `model: cqTank` and draw the gauges from `state`. DriveModel then reads owner state from the model. Strip-free pages can still use TankModel.
- **Size:** S-M. **Confidence:** confirmed.

**F8. Minor speed: `sendWork` re-queues work through the httpd control socket.**
- **Where:** `http_server.cpp:84`. Each burst of messages costs one loopback UDP datagram.
- **Cost:** about 10-60/s × tens of µs (reasoned). Does not matter today, but it would join F2's sender task if that is built.

## Matters of taste (not defects)
- **Shared JS inlined into each page:** every page carries link, theme, bar, strip and icons. It fits the socket budget (one request per page) and ETag/304 makes repeat visits cheap. But the page budgets have been raised 6-7 times, so a single cached `/common.js` would cost one extra socket briefly and stop that.
- **Watchdog functions in main.cpp:** `watchdogBegin` / `watchdogTest` / `watchdogLoopOff` sit in the global namespace; they should be in an unnamed namespace.
- **STOP is spread over three places:** STOP handling lives in `DriveController::onStop`, `CommandRouter::onText` (game `on_stop`) and the barrier. One `StopService` would make the "a STOP does all of these" list visible in one place.
- **Not problems:** 15 of 20 URI handlers are used. The rest of the 12-24 review's items are not repeated.

## What is good here
- **Task ownership is clear:** one owner per resource, cross-task data only through queues, snapshots or short locks, the STOP fast path with its StopBarrier, and retried posts for close / STOP / OTA. `logf` never blocks.
- **Slow work never sits in front of the socket:** async `/logo/*` jobs, a pool of stream workers, the source archive on port 81.
- **The pages:** cqLink's quiet-link STOP fallback, drives skipped when the socket is backed up (`busy()`), one frame decoding at a time on `/ai`, and pure, node-tested models.
- **Memory is a design topic:** PSRAM placement, the byte ring, stack high-water marks in the status log.