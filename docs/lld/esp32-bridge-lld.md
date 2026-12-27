# ESP32 WiFi Bridge (developer firmware) — Low-Level Design

Status: APPROVED (Revision 1) · **Revision 2 (2026-10-12) at the end of this file supersedes earlier text where they differ** (ESP32-S3 board, Basic Drive page, link owner, OTA, `/help`) · Date: 2026-10-11 · Roadmap phase 3 · `firmware/esp32` → `env:bridge` (Arduino-ESP32 3.x); later only in gateway debug builds (`-D CQ_DEV_BRIDGE`)

## Class diagram
```mermaid
classDiagram
    direction LR
    class BridgeMain { +setup() +loop() }
    class WifiLink {
      -State state_
      +begin(Secrets)
      +step(now)
      +ip() IPAddress
    }
    class Secrets { <<secrets.h, git-ignored>> +ssid +password +ap_password +hostname }
    class MdnsAdvertiser { +start(hostname) }
    class TcpBridge {
      -WiFiServer server_
      -WiFiClient client_
      +poll()
      +pumpTcpToUart()
      +pumpUartToTcp()
      +stats() BridgeStats
    }
    class UartPort { <<Serial2>> IO33 RX · IO4 TX · 250000 · 1 KB buffers }
    class CameraStream { <<optional>> ELEGOO handler :81 /stream, 1 viewer }
    class StatusIndicator { <<IO13 LED if fitted (board V1.2) + USB serial log>> }
    class BridgeStats { +bytes_up +bytes_down +clients +drops }
    BridgeMain --> WifiLink
    BridgeMain --> MdnsAdvertiser
    BridgeMain --> TcpBridge
    BridgeMain --> CameraStream
    BridgeMain --> StatusIndicator
    WifiLink ..> Secrets
    TcpBridge --> UartPort
    TcpBridge ..> BridgeStats
```
`WifiLink.State {Connecting, Station, FallbackAp}`; mDNS `conqueror-bridge.local`, service `_conqueror-bridge._tcp`; TCP port 3333 with TCP_NODELAY.

## WiFi behaviour
```mermaid
stateDiagram-v2
    [*] --> Connecting : boot (home network from secrets.h)
    Connecting --> Station : connected → mDNS, print IP on USB serial
    Connecting --> FallbackAp : 10 s → WPA2 AP conqueror-bridge (was 30 s, R4.13)
    Station --> Connecting : link lost (retry)
    FallbackAp --> Connecting : retry home network every 60 s (only if no client)
```
Status: always logged on ESP32 USB serial and shown by the bench tool; **IO13 green LED only on board V1.2** (V1.0 has no LED there): fast blink connecting · solid station · slow blink fallback AP · flicker on traffic.

## Byte pump
- Transparent both ways; frames not parsed (protocol + CRC end to end).
- One client; a new connection replaces the old (logged).
- TCP_NODELAY, immediate flush (~5–20 ms latency on home WiFi).
- **Never generates heartbeats or commands** → laptop/WiFi loss = heartbeats stop = Uno halts within 300 ms.
- Uno bytes with no client are discarded.

```mermaid
sequenceDiagram
    participant L as Laptop (bench, TcpTransport)
    participant B as ESP32 bridge
    participant U as Uno
    L->>B: TCP connect conqueror-bridge.local:3333
    loop every 100 ms
        L->>B: HEARTBEAT bytes
        B->>U: same bytes (UART 250000)
    end
    U->>B: HELLO / TELEM bytes
    B->>L: same bytes
    L->>B: MOVE frame
    B->>U: MOVE frame
    Note over L,B: laptop WiFi drops
    U->>U: no frame 300 ms → link lost → STOP, move cancelled
```

## Optional camera
ELEGOO's stream handler on :81 `/stream` (single viewer) for watching tests; proper multi-viewer camera comes with the gateway.

## Security
No authentication — developer use on the home network only; stated in README and boot log; never in release firmware.

## Hardware notes (verified from schematics)
- ESP32 board revisions V1.0 and V1.2: identical UART (IO33 RX, IO4 TX on connector P1), camera connector and power; only V1.2 fits the IO13 green LED.
- Uno shield = **SmartCar Shield V1.1** (user-confirmed); motor driver **TB6612FNG (confirmed)** (Uno LLD hardware revision). ESP32 board = **V1.0** (no IO13 LED → status via USB serial + bench tool).

---

## Revision 2 (2026-10-12)

Status: PROPOSED for owner review · supersedes the sections above where they differ.
Drivers: design-notes §22 (board is an ESP32-S3), §24 (pin map, flash/PSRAM, USB), §27 (self-describing firmware), §28 (Basic Drive page) and the phase-3 roadmap decisions (station mode, AP fallback after 30 s, mDNS, TCP 3333 ⇄ UART for the bench tool). New in this revision: OTA over WiFi and a chip check before flashing.

What changes in one paragraph: the bridge is no longer only a byte pump. It now has **two kinds of clients** — the bench tool on TCP 3333 (which speaks the body-link protocol itself, unchanged from Plan D) and the Basic Drive phone page on a WebSocket (for which the ESP32 itself must be the body-link master). A small **link owner** arbiter decides who is the master of the Uno link at any moment, and one **frame-aligned UART writer** makes sure frames from different sources never mix mid-frame. The Uno firmware is not changed.

### R2.1 Hardware (supersedes "Hardware notes" and the WROVER pins above)
| Item | Value | Source |
|---|---|---|
| Board | ELEGOO **ESP32S3-Camera-V1.0**, module ESP32-S3-WROOM-1, USB-C | §22 |
| Chip | ESP32-S3 (QFN56) rev v0.2, **8 MB flash** (GigaDevice), **8 MB embedded octal PSRAM** | §24 (esptool) |
| UART to the Uno | `Serial1`, **RX GPIO3, TX GPIO40**, **250000** 8N1 (old firmware used 115200) | §24 |
| Camera | ESP32-S3-EYE map: PWDN −1, RESET −1, XCLK 15, SDA 4, SCL 5, D7..D0 = 16, 17, 18, 12, 10, 8, 9, 11, VSYNC 6, HREF 7, PCLK 13; XCLK **10 MHz** (was 20 MHz, R4.14), JPEG. Sensor: driver auto-detects (OV3660 expected, logged at boot) | §24 |
| USB | native USB-Serial/JTAG (GPIO19/20), `303a:1001` → `/dev/ttyACM0` (Linux), `/dev/cu.usbmodem*` (macOS); used for flashing and the boot log | §24 |
| Status LED | none (no IO13 LED) → status on USB serial log, `/info` and the bench tool | §22 |
- GPIO3 is a strapping pin (JTAG source select, sampled at reset). It is only an input (UART RX) after boot, so it is fine; the Uno's TX idles high, which matches the default strap. Do not add a pull-down on it.
- GPIO 26–37 are used by flash and octal PSRAM — never touch them.
- PlatformIO board: `esp32-s3-devkitc-1` with `board_build.flash_size = 8MB`, `board_build.arduino.memory_type = qio_opi`, `board_build.partitions = partitions_cq8m.csv`, build flags `-D BOARD_HAS_PSRAM -D ARDUINO_USB_CDC_ON_BOOT=1` (same as the old firmware's `esp32s3:CDCOnBoot=cdc,PSRAM=opi`).

### R2.2 Partition table (8 MB flash)
`firmware/esp32/partitions_cq8m.csv`:

| Name | Type / subtype | Offset | Size | Purpose |
|---|---|---|---|---|
| `nvs` | data / nvs | 0x9000 | 0x5000 (20 KB) | WiFi + small settings (no secrets beyond what Arduino WiFi stores) |
| `otadata` | data / ota | 0xE000 | 0x2000 (8 KB) | which app slot boots |
| `app0` | app / ota_0 | 0x10000 | 0x2E0000 (2.875 MB) | firmware slot A |
| `app1` | app / ota_1 | 0x2F0000 | 0x2E0000 (2.875 MB) | firmware slot B (OTA writes the idle slot) |
| `source` | data / spiffs (0x82) | 0x5D0000 | 0x1E0000 (1.875 MB) | embedded source archive (raw blob, **not** a file system) |
| `logo` | data / littlefs | 0x7B0000 | 0x40000 (256 KB) | saved Tank Logo programs (Plan N3, R16; Tank Logo LLD §12) |
| `coredump` | data / coredump | 0x7F0000 | 0x10000 (64 KB) | crash dump for debugging |
- Today's bridge app is expected at ~1.3–1.6 MB (WiFi + httpd + camera); 3 MB slots leave room for the phase-4 gateway in the same layout, so the table never has to change (changing it needs a USB flash). **Changed once (Plan N3, 2026-10-19, R16):** the app slots shrank to 2.875 MB for the 256 KB `logo` area; flashed over USB, NVS kept.
- The source partition uses subtype `spiffs` only so that ArduinoOTA's "file system" upload (`espota -s`) can rewrite it over WiFi too (R2.5). The content is our own blob, not SPIFFS.
- Measured on 2026-10-12: `git archive HEAD | gzip -9` = **9.5 MB**, of which `docs/design/stitch/` PNGs are 9.0 MB; **without them 0.48 MB**. So the archive **excludes the Stitch images** (R2.3 step 6) and fits with ~4× headroom.

### R2.3 Build and flash procedure
```mermaid
flowchart LR
    A[pio run -e bridge] --> B[pre: stamp_version.py<br/>git describe → build/version.h]
    B --> C[pre: protogen check<br/>generated files fresh?]
    C --> D[pre: pack_web.py<br/>gzip basic_drive.html, manifest, icon, help.html]
    D --> E[pre: pack_source.py<br/>git archive → source.bin + checks]
    E --> F[compile + link firmware.bin]
    F --> G{upload}
    G -->|USB| H[check_chip.py → esptool write app + source.bin]
    G -->|WiFi| I[ArduinoOTA app; optional espota -s source.bin]
```
1. **Version stamp** (`firmware/esp32/scripts/stamp_version.py`, PlatformIO `extra_scripts = pre:`): writes the git-ignored `build/version.h` with `CQ_FW_NAME "conqueror-bridge"`, `CQ_FW_VERSION` (from `git describe --tags --match 'bridge-v*' --always --dirty`), `CQ_GIT_COMMIT` (full hash), `CQ_GIT_DIRTY` (0/1), `CQ_BUILD_DATE` (UTC ISO), `CQ_REPO_URL "https://github.com/mannuray/conqueror"`.
2. **Protocol freshness**: runs `uv run protogen check` in `protocol/`; the build fails if generated files are stale.
3. **Protocol code for the ESP32**: the ESP32 build includes the **same generated** `cq_protocol.h` via `build_flags = -I ../uno/src/generated` (one file, no copy; the header already compiles off-AVR — `PROGMEM` is shimmed). No hand edits, as for every generated file.
4. **Help cheat-sheet**: a **new protogen output** `firmware/esp32/src/generated/help_protocol.html` (an HTML fragment: frame format `AA len type seq payload crc8(poly 0x07)`, baud, the main commands with example bytes taken from `golden.yaml` — HEARTBEAT, HELLO/HELLO_ACK, DRIVE, STOP, CAM_JOY — and the error/ack-status codes). This is a small **Plan A generator addition** (template + golden test), done as a Plan C task; `protogen check` then covers it. The Tank Logo quick reference is a hand-written fragment `firmware/esp32/web/help_logo.html` (words, limits, how to upload/run/stop a program), kept in step with spec 05.
5. **Web assets** (`pack_web.py`): gzips `web/basic_drive.html` (one file, inline CSS + plain JS), `web/manifest.webmanifest`, `web/icon-192.png`, and the assembled `/help` page into C arrays in `build/web_assets.h` (served with `Content-Encoding: gzip`). Budget: page ≤ 25 KB gzipped (R2.12).
6. **Source archive** (`pack_source.py`):
   - `git archive --format=tar HEAD` honouring `.gitattributes` `export-ignore` (new lines: `docs/design/stitch/** export-ignore`, `*.png export-ignore`, `firmware/esp32/web/icon-192.png -export-ignore`) → `gzip -9`. `git archive` reads `.gitattributes` from the archived tree, so these lines only take effect once committed.
   - Prepends a 64-byte header: magic `CQSRC1\0\0`, git commit (40 hex), dirty flag, payload length u32, CRC32 u32 → `build/source.bin`.
   - **Checks (build fails):** payload > partition size − 64 B; any path named `secrets.h` in the tar; the **values** of `CQ_WIFI_PASSWORD`, `CQ_AP_PASSWORD` and `CQ_OTA_PASSWORD` from the local `secrets.h` appear anywhere in the uncompressed tar.
   - `git archive` packs **HEAD**, not the working tree: a dirty build sets the dirty flag in both `version.h` and the header, `/info` shows `"dirty": true`, and release builds (`-e bridge_release`, see 7) refuse a dirty tree.
   - `secrets.h` is never tracked: Plan C Task 1 adds `firmware/esp32/include/secrets.h` to `.gitignore` (today `.gitignore` has no such line), so `git archive` cannot contain it even by mistake; the value check above is the second guard.
7. **Releases**: every flashed release is tagged `bridge-vX.Y.Z` (Uno: `uno-vX.Y.Z`) and published with `gh release create` carrying `bootloader.bin`, `partitions.bin`, `firmware.bin`, `source.bin` and a `flash.sh` with the exact esptool command. `env:bridge_release` = `env:bridge` + refuse dirty tree.
8. **Chip check before any USB flash** (`scripts/check_chip.py`, hooked as a PlatformIO pre-upload action and also runnable alone): runs `esptool.py --port <port> flash_id` and refuses to flash unless the output says **`Chip is ESP32-S3`**, **`Detected flash size: 8MB`** and the chip features list **embedded PSRAM 8MB**. Prints the MAC (expected `48:ca:43:9e:74:b4` on the owner's board; a different MAC is a warning, not an error).
9. **USB flash (first time and recovery)**: shield switch S1 position does not matter for the ESP32's own USB-C; hold BOOT while plugging in if the port does not enumerate. `pio run -e bridge -t upload` writes bootloader + partitions + app; `pio run -e bridge -t upload_source` (custom target) writes `source.bin` at the `source` offset read from the partition table (0x5D0000 since R16). Note §23: the USB-C link was not detected on macOS with some cables — `/dev/ttyACM0` on Linux is confirmed (§24).

### R2.4 Self-describing pages: `/info`, `/help`, `/source.tar.gz`
All three are **read-only**: no control, no settings, no secrets. Port 80.

`/info` (JSON, `Cache-Control: no-store`):
```json
{"fw":{"name":"conqueror-bridge","version":"bridge-v0.2.0","commit":"98f7200…","dirty":false,"built":"2026-10-12T10:00:00Z","repo":"https://github.com/mannuray/conqueror"},
 "source":{"url":"/source.tar.gz","commit":"98f7200…","matches_fw":true,"bytes":481000},
 "hw":{"board":"ESP32S3-Camera-V1.0","chip":"ESP32-S3 rev v0.2","flash_mb":8,"psram_mb":8,"mac":"48:ca:43:9e:74:b4","camera":"OV3660",
       "pins":{"uno_rx":3,"uno_tx":40,"camera":"ESP32-S3-EYE map"}},
 "net":{"mode":"station","ssid":"home","ip":"192.168.1.42","rssi":-58,"mdns":"conqueror-bridge.local",
        "ports":{"http":80,"ws":"/ws","stream":81,"bench_tcp":3333,"ota":3232}},
 "uno":{"baud":250000,"synced":true,"fw":"1.0","commit":"1a2b3c4d","proto":2,"reset_reason":"power_on"},
 "link":{"owner":"web","driver":"phone-2","clients":{"ws":2,"tcp":0,"stream":1},"frames_tx":1234,"frames_rx":5678,"bad_crc":0},
 "uptime_s":321,"free_heap":182000,"free_psram":7900000}
```
- `uno.*` comes from the last HELLO seen (in either mode). `uno.commit` is HELLO `commit` (u32, protocol v2) printed as 8 lower-case hex digits; HELLO `commit` = 0 (Uno built outside git) → `null`; no HELLO seen yet → all `uno.*` except `baud` are `null`.
- `source.matches_fw` is false when the app was updated over OTA without the source image (R2.5); `/help` shows a warning then.

`/help` (one static HTML page, gzipped, ~10 KB): what this firmware is + version/commit/repo · how to connect (mDNS, IP, ports, AP fallback name) · how to drive (Basic Drive page at `/`, bench `bench --host conqueror-bridge.local`) · **protocol cheat-sheet** (generated, R2.3 step 4) · **Tank Logo quick reference** (R2.3 step 4) · hardware facts (board, chip, pin map, flash/PSRAM) · how to reflash (ESP32: chip check + esptool/pio commands, OTA command; Uno: USB only, Optiboot 115200, **S1 switch** to disconnect the ESP32 during uploads) · the security note (no authentication, home network only). Live values (IP, Uno version) are filled in by a few lines of JS from `/info`, so the page itself stays static.

`/source.tar.gz`: streams the partition payload (after the 64-byte header) in 4 KB chunks with `Content-Type: application/gzip`; 404 if the header magic or CRC is wrong (e.g. never written).

### R2.5 OTA updates over WiFi (new)
**Choice: ArduinoOTA** (simplest: built into Arduino-ESP32, PlatformIO uploads with `upload_protocol = espota`, no web upload page to write). Rejected: an HTTP upload handler (`esp_https_ota`/`Update` behind a POST route) — more code, and a password check we would write ourselves.
- Password: `CQ_OTA_PASSWORD` in git-ignored `secrets.h` (template in `secrets.example.h`); the build fails if it is missing or still `change-me`. ArduinoOTA uses an MD5 challenge — fine for "fun, not ultra secure", not real security (owner confirmation 3).
- Port 3232; announced by mDNS as `_arduino._tcp` with hostname `conqueror-bridge`.
- Commands: `pio run -e bridge_ota -t upload` (app; `upload_port = conqueror-bridge.local`, `upload_flags = --auth=${sysenv.CQ_OTA_PASSWORD}`) and `pio run -e bridge_ota -t upload_source_ota` (wraps `espota.py -s` to write `source.bin` into the `source` partition). The Plan C helper `scripts/ota.sh` runs both, so app and source stay in step; if only the app is sent, `/info` reports `matches_fw: false`.
- **Safety:** `ArduinoOTA.handle()` is only polled while **nobody is driving** (link owner not `WebDriving` and not `TcpPassthrough`); otherwise espota times out and the developer retries. `onStart`: inject STOP, close WS/TCP/stream clients, stop the camera, stop heartbeats (Uno link-loss → SoftStop is harmless at standstill). `onEnd`: reboot into the new slot. `onError`: log, reboot into the old slot.
- No automatic rollback (the stock Arduino bootloader has app rollback disabled): a bad image that boots but misbehaves is fixed by another OTA or a USB flash. An image that fails verification is never activated (the OTA library checks it before switching `otadata`).
- The phase-4 gateway's OTA (ESP32 LLD §8/§10.9, signed + admin key) replaces this; the bridge's OTA is developer-only like the rest of the bridge.

### R2.6 Class diagram (supersedes the Revision 1 class diagram)
```mermaid
classDiagram
    direction TB
    class BridgeApp { +setup() +loop() }
    class WifiManager {
      -State state_
      -uint32 since_ms_
      +begin(Secrets)
      +step(now, bool has_clients)
      +mode() WifiMode
      +ip() IPAddress
    }
    class MdnsAdvertiser { +start(hostname) +addService(name, proto, port) }
    class OtaService {
      -bool enabled_
      +begin(hostname, password)
      +poll(bool allowed)
      +onStart(cb) +onEnd(cb)
    }
    class Secrets { <<secrets.h, git-ignored>> +ssid +password +ap_password +ota_password +hostname }
    class HttpServer {
      <<esp_http_server, port 80>>
      +GET /  basic_drive.html.gz
      +GET /manifest.webmanifest
      +GET /icon-192.png
      +GET /help
      +GET /info
      +GET /source.tar.gz
      +WS /ws
    }
    class StreamServer { <<esp_http_server, port 81>> +GET /stream MJPEG, max 2 viewers }
    class CameraService {
      +begin(S3EyePins) bool
      +grab() camera_fb_t*
      +release(fb)
      +sensorName() const char*
    }
    class InfoService { +writeInfoJson(Writer&) +sourceStatus() SourceStatus }
    class HelpPage { <<static, gzipped>> +serve(req) }
    class SourceArchive {
      <<flash partition "source">>
      -esp_partition_t* part_
      +header() SourceHeader
      +valid() bool
      +read(offset, buf, len) size_t
    }
    class WsDriveService {
      -WsClient clients_[4]
      +onOpen(fd) +onText(fd, data, len) +onClose(fd)
      +broadcastTelemetry(now)
      +sendTo(fd, json)
      +reapSilent(now)
    }
    class WsClient { <<struct>> +int fd +char name[16] +uint32 last_rx_ms +RateLimiter limiter }
    class StopBarrier {
      <<STOP fast path on link_q>>
      -uint32 seq_
      +onStop(post_seq)
      +stale(post_seq) bool
    }
    class WsCodec { +parse(data, len, WsCommand&) ParseResult +encodeTf() +encodeTs() +encodeEv() +encodeAck() }
    class LinkOwner {
      -LinkState state_
      -int driver_fd_
      -uint32 last_drive_ms_
      -bool ir_active_
      +onTcpConnect() Admit
      +onTcpClose()
      +onWsOpen(fd) +onWsClose(fd)
      +onDrive(fd, now) Decision
      +onStop(fd) Decision
      +onRelease(fd)
      +onUnoEvent(EventKind)
      +tick(now)
      +state() LinkState
    }
    class BodyLink {
      -FrameParser parser_
      -HeartbeatTimer hb_
      -Handshake hs_
      -uint8 next_seq_
      -PendingStop pending_stop_
      +startMaster() +stopMaster()
      +sendDrive(v, w) +sendStop() +sendCamJoy(x, y, active) +sendCamHome() +sendOwnerHint(OwnerHintValue)
      +injectStop(uint8 seq)
      +onUartBytes(data, len)
      +synced() bool
      +lastHello() HelloInfo
      +model() TankSnapshot
    }
    class FrameParser { <<same contract as Plan A FrameParser; tested on protocol/vectors>> +feed(byte) bool +frame() FrameView +stats() }
    class Handshake { -State st_ +begin(now) +onHello(HelloInfo, now) +step(now) +done() bool }
    class HeartbeatTimer { +due(now) bool }
    class UartWriter {
      <<single writer, one mutex>>
      +writeFrame(const uint8* frame, len) bool
      +writeMotion(const uint8* frame, len) bool
      +writeUrgent(const uint8* stop_frame, len) bool
      +writeRaw(data, len)
      +txFree() size_t
    }
    note for UartWriter "STOP fast path: writeUrgent goes at the next frame boundary, ahead of queued frames,\nand discards queued not-yet-started motion frames (DRIVE / CAM_JOY); bench frames are never discarded.\nPlan C: FrameTx push(ChunkClass) / pushUrgent / purged()"
    class UartPort { <<Serial1>> RX GPIO3 · TX GPIO40 · 250000 · RX 2 KB / TX 1 KB }
    class TcpPassthrough {
      -WiFiServer server_ (3333)
      -WiFiClient client_
      -FrameAligner up_
      -FrameAligner down_
      -SeqWatch swallow_
      +poll(now)
      +active() bool
      +lastSeq() uint8
      +swallowAck(seq, until_ms)
    }
    class FrameAligner { +push(byte) +takeFrame() / takeRaw() +midFrame() bool +reset() }
    class Codec { <<generated cq_protocol.h>> +encode_*() +decode_*() +crc8() }
    BridgeApp --> WifiManager
    BridgeApp --> MdnsAdvertiser
    BridgeApp --> OtaService
    BridgeApp --> HttpServer
    BridgeApp --> StreamServer
    BridgeApp --> TcpPassthrough
    BridgeApp --> BodyLink
    WifiManager ..> Secrets
    OtaService ..> Secrets
    HttpServer --> WsDriveService
    HttpServer --> InfoService
    HttpServer --> HelpPage
    HttpServer --> SourceArchive
    StreamServer --> CameraService
    InfoService ..> SourceArchive
    InfoService ..> BodyLink
    InfoService ..> LinkOwner
    WsDriveService *-- WsClient
    WsDriveService *-- StopBarrier
    WsDriveService ..> WsCodec
    WsDriveService --> LinkOwner
    WsDriveService --> BodyLink
    TcpPassthrough --> LinkOwner
    TcpPassthrough *-- FrameAligner
    TcpPassthrough --> UartWriter
    LinkOwner --> BodyLink
    BodyLink *-- FrameParser
    BodyLink *-- Handshake
    BodyLink *-- HeartbeatTimer
    BodyLink --> UartWriter
    BodyLink ..> Codec
    UartWriter --> UartPort
```
Enums: `LinkState {Idle, WebHandshake, WebReady, WebDriving, TcpPassthrough}` · `WifiMode {Connecting, Station, FallbackAp}` (behaviour unchanged from Revision 1; "only if no client" now counts WS, TCP and stream clients) · `Admit {Accept, RefuseBusy}` · `Decision {Send, NackNotOwner, NackBusy, NackBodyOffline, NackRateLimited}`.
- `FrameParser` is the ESP32's own C++ class (the Uno parser lives in Uno app code and is budget-resumable for AVR; the ESP32 does not need that). Same frames, order and counters as Plan A's `conqueror_protocol.framing.FrameParser`, proven by the same `protocol/vectors/` tests in a native (host) PlatformIO test env.
- `FrameAligner` is a light parser used only to find frame boundaries in the passthrough byte streams (sync, length, CRC). It never changes or drops bytes, except the one ACK frame swallowed in R2.8.

### R2.7 Link owner — who is the body-link master
> **Superseded in part by R10 (2026-10-18):** the bench / TCP passthrough rules below are removed; the web rules stand.
The Uno accepts one master at a time (one heartbeat stream, one handshake). Rules:
- **The bench owns the link from TCP connect** (it handshakes and heartbeats at once), not from its first drive.
- **A phone owns driving from its first `drive`** until `release_control`, 5 s without a drive message (gateway `human_handback_ms`), or its WebSocket closes. Other phones get `nack NOT_OWNER`.
- **STOP is accepted from anyone, in every state**; in passthrough it is injected as a proper STOP frame (R2.8).
- **IR on the Uno beats all**: on EVENT `ir_override` / `control_changed` (owner IR) the ESP32 marks `ir_active`, drops the web driver (no STOP needed — the Uno already stopped) and nacks web motion `NOT_OWNER` until the Uno reports owner ≠ IR. In passthrough the bench sees the same frames and handles IR itself.
- **The ESP32 never drives on anyone's behalf.** It only originates HEARTBEAT, HELLO_REQ, HELLO_ACK, STOP, OWNER_HINT and CAM_HOME; every DRIVE / CAM_JOY is sent 1:1 for a received client message, never repeated or invented. So a silent client means a silent DRIVE stream → Uno deadman.
- **No ENVELOPE from the bridge** (it has no envelope store in phase 3). An envelope set by the bench stays on the Uno as the Uno keeps it; the bridge does not restore one after a Uno reboot (owner confirmation 5).

```mermaid
stateDiagram-v2
    [*] --> Idle
    Idle : no master · no heartbeats · Uno link lost (harmless) · IR works
    Idle --> TcpPassthrough : bench connects
    Idle --> WebHandshake : first WS client opens
    state WebMaster {
        WebHandshake --> WebReady : HELLO seen → HELLO_ACK, OWNER_HINT NONE
        WebHandshake --> WebHandshake : no HELLO 1 s → HELLO_REQ again
        WebReady --> WebDriving : drive from client A (not IR) → owner A, OWNER_HINT HUMAN
        WebDriving --> WebDriving : drive from A (timer reset) · drive from B → nack NOT_OWNER
        WebDriving --> WebReady : release_control / 5 s no drive / A closes or silent 3 s → STOP, OWNER_HINT NONE
        WebDriving --> WebReady : Uno reports IR owner → ir_active (Uno already stopped)
        WebReady --> WebHandshake : Uno reboot (HELLO arrives) or link silent → re-handshake
        WebDriving --> WebDriving : bench connects → refused (accept + close at once)
    }
    WebMaster : ESP32 is master · HEARTBEAT every 100 ms · telemetry → JSON
    WebHandshake --> TcpPassthrough : bench connects → finish frame, stop heartbeats
    WebReady --> TcpPassthrough : bench connects → finish frame, stop heartbeats
    WebMaster --> Idle : last WS client closes → STOP, stop heartbeats
    TcpPassthrough : bench is master · bytes pumped both ways frame-aligned · ESP32 parses Uno→TCP for viewers
    TcpPassthrough --> TcpPassthrough : 2nd bench → refused · WS drive → nack BUSY · any STOP → injected STOP frame
    TcpPassthrough --> WebHandshake : bench closes or silent 1 s, WS clients present → drop partial frame, inject STOP, HELLO_REQ
    TcpPassthrough --> Idle : bench closes or silent 1 s, no WS clients → drop partial frame, inject STOP
```
Notes on the transitions:
- **Re-establishing the Uno session when the master changes.** Web → bench: the ESP32 stops heartbeats right after a frame boundary; the bench starts its own handshake. If the gap is < 300 ms the Uno is still synced and sends no HELLO — Plan D already handles that with HELLO_REQ (`test_handshake_with_already_synced_uno`). Bench → web: the ESP32 always starts with `HELLO_REQ` (works whether the Uno is synced or, after > 300 ms of silence, lost and unsynced — Uno LLD §9.2/R2: link loss clears `synced`), waits for HELLO, checks `proto == kProtocolVersion` (mismatch → stays in WebHandshake, page shows `body_offline` with reason), then sends `HELLO_ACK`. Web motion before that → `nack BODY_OFFLINE`.
- **Refusing a bench (BUSY).** The bench speaks only binary frames, so it cannot read a JSON BUSY. The bridge **accepts and closes at once** (bench sees EOF → "bridge busy / closed" — Plan D's TcpTransport reports a closed link) and logs `tcp refused: phone-2 is driving` on USB serial and in `/info`. This **supersedes Revision 1's "a new connection replaces the old"**: a second bench is refused too. A half-dead bench connection is dropped after **1 s without any byte** (the bench heartbeats every 100 ms), so a crashed laptop cannot block the tank.
- **Client disconnect.** Any master/driver loss sends an explicit STOP (src HUMAN) — belt and braces, because the Uno's own deadman/link-loss stop already covers it.
- **The Uno is not changed**: deadman 300 ms on streamed DRIVE, link-loss after 300 ms without any valid frame, `synced` gate, IR owner — all exactly as Uno LLD §9.2, §9.4 and Revision R2.

### R2.8 Frame-aligned UART writer and STOP injection
> **Superseded in part by R10 (2026-10-18):** `FrameAligner`, `AckSwallow` and STOP injection are removed; `FrameTx` (the single UART writer) stands.
One `UartWriter` owns `Serial1` TX behind one mutex. **Every writer hands it whole frames**, so frames never interleave mid-frame:
- `BodyLink` (ESP32-originated frames) encodes a full frame with the generated codec and calls `writeFrame()`.
- `TcpPassthrough` runs TCP bytes through `FrameAligner up_`: complete frames (CRC good **or bad** — passthrough stays transparent for tests that send broken frames) go out with `writeFrame()`; bytes outside any frame go out with `writeRaw()` at once. A partial frame waits for its remaining bytes; if they do not arrive within **50 ms** the partial bytes are flushed raw (keeps odd bench tests transparent; the Uno parser resyncs). On TCP close the partial frame is **discarded**, then STOP is injected.
- `writeFrame()` only writes if `txFree()` fits the whole frame (≤ 53 B), else it blocks for at most 2 ms (UART drains 25 B/ms at 250000 baud).
- **STOP fast path** (controller ruling 2026-10-13): every STOP (WS `stop`, ESP32-originated on driver loss / OTA start, injected in passthrough) goes out at the **next frame boundary, ahead of queued frames** — never mid-frame and never inside a partially received bench frame (the aligner holds partials back). Queued, not-yet-started DRIVE / CAM_JOY frames are **discarded** (the Uno resumes on the next DRIVE after a STOP, so an older drive must not follow it); bench passthrough frames are never discarded. On `link_q` the WS `stop` goes to the queue front, and drive/cam_joy messages posted before it are dropped when handled after it (Plan C: `FrameTx` urgent slot + `StopBarrier`).

**STOP injected during passthrough** (only from a WS `stop` or an OTA start):
1. Seq = `TcpPassthrough.lastSeq() + 128` (mod 256). The bench increments its seq on every frame (≥ 10 frames/s), so it needs ≥ 12.8 s to reach that value, while its own ACK waits time out after 200 ms → no collision with a pending bench command.
2. `BodyLink.injectStop(seq)` → `UartWriter.writeFrame()` (waits for the current bench frame to finish).
3. `TcpPassthrough.swallowAck(seq, now + 500 ms)`: the Uno's ACK with that `ack_seq` is **not forwarded** to the bench (its `LinkSession` would ignore it anyway, but a stray ACK must never resolve a bench future). The phone gets `ack` when the Uno ACK arrives, or a resend every 50 ms up to 10 times (same rule as the bench STOP).
4. The bench sees the effect in telemetry/EVENT frames (motion stopped) like an IR stop.

### R2.9 WebSocket API — the first slice of the phase-4 gateway API
Endpoint `ws://conqueror-bridge.local/ws`, text frames, JSON, names and fields **exactly as spec 01 §4–6** (phase-4 gateway), so Cockpit-lite and the hub can reuse them. The slice drops what the bridge does not have: keys/roles (every client is `human`), subscribe options, nav, settings.

Client → tank:
| WS message | Body-link frame(s) | Gateway name | Notes |
|---|---|---|---|
| `{"t":"hello","client":"basic-drive","proto":1}` | — (handshake is the ESP32's) | `hello` (no `key` in the slice; a `key` field is ignored) | → `welcome` |
| `{"t":"drive","v":-100..100,"w":-100..100}` | `DRIVE {src=HUMAN, v, w}` (w > 0 = turn left) | `drive` | stream ≤ 20 Hz while held (rate limit 25 Hz); first drive takes ownership; joystick and tilt steering both send this. Page mapping (stick x right +, y up +): **v = y, w = −x** (pushing right sends a negative w) |
| `{"t":"stop"}` | `STOP {src=HUMAN}` (acked; injected in passthrough) | `stop` | accepted from every client in every state; the page also sends it on joystick release and on `visibilitychange` → hidden |
| `{"t":"cam_joy","x":-100..100,"y":-100..100,"active":true/false}` | `CAM_JOY {x, y, active}` | `cam_joy` | `active:false` on release → Uno glides home after `cam_return_delay_ms` |
| `{"t":"cam_home"}` | `CAM_HOME` | `cam_home` | |
| `{"t":"release_control"}` | `OWNER_HINT {NONE}` (+ STOP if moving) | `release_control` | |
| `{"t":"ping","t0":…}` | — | `ping` | page sends every 1 s; any message counts as alive |
- **Speed slider = client-side only**: the page scales `v` and `w` by the slider before sending (no `speed` message; the gateway API has none, and the owner chose no extra cap). Camera pan/tilt also uses only `cam_joy` (absolute stick), matching the page's small second joystick.
- Not in the slice (rejected `nack INVALID_COMMAND`): `turn`, `move`, `led`, `sound`, `safety_override`, `envelope`, settings, calibration — Basic Drive has no horn/LED buttons and no Override (§28).

Tank → client:
| WS message | From | Content (subset of spec 01 §6) |
|---|---|---|
| `{"t":"welcome","role":"human","tank":{"name":"conqueror-bridge","fw":{"esp32":"bridge-v0.2.0","uno":"1.0"},"proto":2,"caps":{"encoders":false,"sensor":"OV3660"}},"owner":"none"}` | HELLO + build stamp | after `hello` |
| `{"t":"tf","seq","tank_ms","yaw","pitch","roll","dist_cm","pan","tilt","spd_cmd":[l,r],"cam_moving"}` | TELEM_FAST | 10 Hz (Uno sends 20 Hz; every 2nd frame) |
| `{"t":"ts","batt_v","owner","owner_client","flags":[…],"envelope":{…}}` | TELEM_SLOW + LinkOwner | 1 Hz; `owner` ∈ `none/human/ir` (spec 01 set; the bench drives with `src=HUMAN`, so it shows as `human`), `owner_client` = `phone-N` / `bench`; `flags` subset: blocked, tilted, lifted, batt_low, batt_critical, link_lost, brake_off, envelope, safety_override, selftest_locked, body_offline |
| `{"t":"ev","seq","tank_ms","kind",…}` | EVENT + LinkOwner | kinds: `control_changed{owner,client}`, `ir_override`, `deadman_stop`, `blocked{dist_cm}`, `unblocked`, `tilted`, `level`, `lifted`, `landed`, `batt_low{v}`, `batt_critical{v}`, `link_lost`, `link_restored`, `body_offline`, `body_online`, `safety_override{on,reason}` |
| `{"t":"ack","id"}` / `{"t":"nack","id"?,"code","reason","message"}` | Uno ACK / LinkOwner | reasons used: `NOT_OWNER` (another phone drives, or IR), `BUSY` (the bench holds the link), `BODY_OFFLINE` (not synced), `RATE_LIMITED`, `INVALID_COMMAND`, `BLOCKED` (from the Uno's ACK status) — codes from `protocol/defs/errors.yaml` (all six reasons already exist there) |
| `{"t":"pong","t0","tank_ms"}` | — | |
- Heading for the page = `yaw`; battery % is computed in the page from `batt_v` (2S curve) — the bridge sends volts only.
- §28 says other drivers get "BUSY"; the gateway API uses **`NOT_OWNER`** for another client of the same role. This revision follows the gateway (`NOT_OWNER` phone vs phone; `BUSY` only when the bench holds the link); the page shows both as "Busy — <owner_client> is driving" (owner confirmation 2).

### R2.10 Sequence diagrams
**Phone connects → drives → releases → STOP**
```mermaid
sequenceDiagram
    participant P as Phone page
    participant W as WsDriveService
    participant O as LinkOwner
    participant B as BodyLink
    participant U as Uno
    P->>W: WS upgrade /ws · hello
    W->>O: onWsOpen(fd) (Idle → WebHandshake)
    O->>B: startMaster()
    loop every 100 ms while master
        B->>U: HEARTBEAT
    end
    B->>U: HELLO_REQ
    U->>B: HELLO {fw, proto, caps, commit}
    B->>U: HELLO_ACK {proto} · OWNER_HINT NONE
    W-->>P: welcome {owner:none}
    U-->>B: TELEM_FAST 20 Hz / TELEM_SLOW 1 Hz
    B-->>W: snapshot → tf 10 Hz, ts 1 Hz
    P->>W: drive {v:40, w:0} (~20 Hz while held)
    W->>O: onDrive(fd) → Send (WebReady → WebDriving)
    O->>B: OWNER_HINT HUMAN
    W-->>P: ev control_changed {owner:human, client:phone-1}
    B->>U: DRIVE {HUMAN, 40, 0} (1:1 per message)
    P->>W: joystick released → stop
    W->>B: sendStop()
    B->>U: STOP {HUMAN}
    U->>B: ACK ok
    W-->>P: ack
    Note over O: phone still owner for 5 s (handback window)
    P->>W: release_control (or 5 s without drive)
    O->>B: OWNER_HINT NONE (WebDriving → WebReady)
    W-->>P: ev control_changed {owner:none}
```

**Bench TCP connects while the phone is driving → BUSY; phone STOP during passthrough**
```mermaid
sequenceDiagram
    participant L as Laptop bench (TcpTransport)
    participant T as TcpPassthrough
    participant O as LinkOwner
    participant P as Phone page
    participant B as BodyLink
    participant U as Uno
    Note over O: state WebDriving (phone-1)
    L->>T: TCP connect :3333
    T->>O: onTcpConnect()
    O-->>T: RefuseBusy
    T-->>L: accept + close (EOF)
    Note over L: bench reports "link closed by bridge"
    Note over P: later: phone releases, state WebReady
    L->>T: TCP connect :3333
    T->>O: onTcpConnect() → Accept
    O->>B: stopMaster() after current frame (no more heartbeats)
    O-->>P: ev control_changed {owner:human, client:bench}
    L->>T: HEARTBEAT, HELLO_REQ, … (bench handshake)
    T->>U: whole frames via UartWriter
    U->>T: HELLO, TELEM… (also parsed for phone telemetry)
    T->>L: same bytes
    P->>O: drive → nack BUSY
    P->>O: stop
    O->>B: injectStop(seq = lastSeq+128)
    B->>U: STOP {HUMAN} (between two bench frames)
    U->>T: ACK {ack_seq = that seq}
    T--xL: ACK swallowed (not forwarded)
    O-->>P: ack
```

**Phone goes to sleep → DRIVE stream stops → Uno deadman; later WS timeout → explicit STOP → heartbeats stop**
```mermaid
sequenceDiagram
    participant P as Phone page
    participant W as WsDriveService
    participant O as LinkOwner
    participant B as BodyLink
    participant U as Uno
    P->>W: drive … (driving)
    Note over P: screen locks / tab hidden (best effort: page sends stop on visibilitychange)
    Note over P,W: no more drive messages — TCP may look open for many seconds
    Note over B: HEARTBEATs continue (other clients may be watching)
    U->>U: no DRIVE for 300 ms → Teleop deadman → SoftStop, EVENT deadman_stop
    U->>B: EVENT deadman_stop
    B-->>W: ev deadman_stop (to remaining clients)
    Note over W: no message from phone for 3 s (page pings every 1 s)
    W->>O: reapSilent → onWsClose(fd)
    O->>B: sendStop() (explicit, belt and braces) · OWNER_HINT NONE
    B->>U: STOP {HUMAN}
    alt other WS clients remain
        O->>O: WebDriving → WebReady (heartbeats continue)
    else no clients left
        O->>B: stopMaster() → no heartbeats (WebMaster → Idle)
        U->>U: no frame 300 ms → link lost (already stopped, nothing resumes)
    end
```
The tank is stopped by the **Uno's deadman** 300 ms after the last drive message, not by the WS timeout; the bridge never repeats DRIVE for a silent client, so that path cannot be defeated by the ESP32.

### R2.11 Tasks and data flow
| Task / context | Core | Work |
|---|---|---|
| WiFi / lwIP (IDF) | 0 | network stack |
| `httpd` port 80 (one worker task) | 0 | `/`, `/help`, `/info`, `/source.tar.gz` → 302 to port 81 (R3.11), `/ws` receive → posts `WsCommand` to `link_q` (STOP goes to the queue front) |
| `httpd` port 81 | 0 | `/stream` MJPEG (a task per viewer, R3.1), `/capture`, `/source.tar.gz` (chunked, R3.11); never blocks port 80 |
| `link_task` (prio above loop, 2 ms tick + UART event) | 1 | owns `BodyLink`, `LinkOwner`, `TcpPassthrough`, `UartWriter`: drains `link_q`, pumps UART ⇄ TCP, heartbeats, handshake, builds `tf/ts/ev` JSON and sends with `httpd_ws_send_frame_async` |
| Arduino `loop()` | 1 | `WifiManager.step`, `OtaService.poll(allowed)`, mDNS, status log every 10 s |
Only `link_task` touches the UART and the link state, so no locks are needed beyond the `UartWriter` mutex (kept for safety) and the queue. Verify at Plan C Task 1 that the pinned pioarduino core has `CONFIG_HTTPD_WS_SUPPORT=y`; if not, use the `WebSockets` (links2004) library on port 80 instead — the class design does not change.

### R2.12 Memory and CPU budget (ESP32-S3: 512 KB SRAM, 8 MB PSRAM, 2 × 240 MHz)
| Item | Internal RAM | PSRAM / flash |
|---|---|---|
| WiFi + lwIP + mDNS | ~70 KB | — |
| httpd ×2 (stacks 6 KB + 8 KB, ≤ 7 + 3 sockets) | ~25 KB | — |
| `link_task` stack | 6 KB | — |
| UART buffers (RX 2 KB, TX 1 KB) | 3 KB | — |
| WS clients (4 × ~0.3 KB) + JSON scratch 1 KB | ~2.5 KB | — |
| TCP passthrough buffers | ~3 KB | — |
| Camera frame buffers (2 × VGA JPEG) | DMA descriptors only | ~2 × 64 KB PSRAM |
| Web page + help + manifest/icon (gzipped) | — | ≤ 25 + 12 + 6 KB flash |
| ArduinoOTA | ~4 KB while idle (buffers during upload) | — |
| **Target** | **free internal heap ≥ 120 KB** in steady state (reported in `/info`) | |
CPU: UART is ≤ 25 KB/s (Uno telemetry ~1.5 KB/s); JSON to ≤ 4 clients at 10 Hz is < 1 % of one core; JPEG is encoded by the sensor, MJPEG VGA ~15 fps costs mostly WiFi airtime (~1–2 Mbit/s per viewer). Latency target phone → Uno ≤ 30 ms on home WiFi (WS + queue + 2 ms tick + UART 0.3 ms).

### R2.13 Plan C impact (applied when polishing Plan C — not in this revision)
Target `esp32s3` + R2.1 pins and flags · partition CSV · version stamp + releases · chip check · protogen help output (Plan A addition) · `BodyLink`/`FrameParser` with native vector tests · `LinkOwner` with native state-machine tests (all transitions above, incl. refuse-bench, STOP injection seq + ACK swallow, partial frame discard) · `UartWriter`/`FrameAligner` tests (no interleave, bad-CRC frames still forwarded, 50 ms partial flush) · WS service + Basic Drive page · `/info`, `/help`, source archive · ArduinoOTA · hardware smoke: Plan D bench over TCP unchanged, phone drive, bench-refused-while-driving, phone sleep → deadman, IR beats phone. Plan B (Uno) unchanged; Plan D unchanged (its TcpTransport, handshake with HELLO_REQ, STOP resend and ack-timeout rules all work through the passthrough).

### R2.14 Pending owner confirmations
1. **Link-owner rules (R2.7):** bench owns the link from connect; a phone owns from its first drive with a 5 s handback; a bench arriving while a phone drives is refused by accept-and-close; a second bench is refused (replaces "new connection replaces the old"); bench silent 1 s → dropped.
2. **Busy wording:** phone vs phone → `nack NOT_OWNER` (gateway name), phone vs bench → `nack BUSY`; page shows "Busy — X is driving" for both.
3. **OTA = ArduinoOTA with a password** from `secrets.h` (MD5 challenge — fun, not ultra secure); OTA only while nobody drives; no automatic rollback (USB flash recovers). Approving this also changes the roadmap's "Out of the MVP: … OTA" line (bridge-only developer OTA; signed OTA stays phase 4).
4. **Source archive excludes the Stitch PNGs** (and other PNGs) — §27 said "whole repo"; with them it is 9.5 MB and does not fit. Partition 1.875 MB (today's archive 0.48 MB). OTA can update it (`espota -s`); `/info` flags a mismatch if only the app was sent.
5. **No envelope on the bridge:** the phase-3 bridge sends no ENVELOPE and does not persist/restore one (child-play mode arrives with the phase-4 gateway); an envelope set by the bench lives on the Uno until reboot.
6. **Camera stream: 2 viewers** on port 81 (was 1 in Revision 1; matches the gateway's max 2) — the phone page plus one laptop.
7. **Telemetry rates to the page:** `tf` 10 Hz, `ts` 1 Hz (lower than the gateway's 20 Hz to keep phones light).
8. **WS drive shape and speed:** the page sends gateway `drive {v, w}` (not `[x,y]` or left/right track values) and the speed slider only scales v/w in the page — no `speed` message, so the slice stays a strict subset of the phase-4 API.
9. **Protogen addition:** a generated `/help` protocol cheat-sheet fragment (small Plan A change, done inside Plan C).

## Implementation notes (Plan C, 2026-10-13)
- Toolchain: pioarduino 55.03.311 (Arduino-ESP32 3.3.11, ESP-IDF 5.5.5), board `esp32-s3-devkitc-1`, `qio_opi`, `partitions_cq8m.csv`; `-Werror` only in `env:native` (framework headers are not warning-clean).
- mDNS services: `_cqbridge._tcp` 3333 (DNS-SD names ≤ 15 characters; Plan D's `discover` uses it), `_http._tcp` 80, `_arduino._tcp` 3232 — R1's `_conqueror-bridge._tcp` is not used.
- One `link_task` owns UART, `BodyLink`, `LinkOwner`, `TcpPassthrough` and `WsClients`; `UartWriter` is realised as `FrameTx` (whole-chunk queue + one urgent STOP slot) drained only by `link_task`, so no mutex is needed. WS replies are queued and sent by the httpd task (`httpd_queue_work`).
- **STOP fast path (R2.11, controller ruling 2026-10-13):** a WS `stop` is posted to the **front** of `link_q` (open/close/other texts stay FIFO; 100 ms wait, drained every 2 ms); every WS text carries a running `post_seq` and `StopBarrier` drops a `drive`/`cam_joy` posted before a STOP that was handled first, so an older drive can never restart the tank (the Uno resumes on the next DRIVE after a STOP). On the UART the STOP uses `FrameTx`'s urgent slot: it waits for the chunk being written (never mid-frame, never inside a bench frame — the aligner only hands over whole frames), goes ahead of queued frames and **purges queued DRIVE/CAM_JOY frames** that have not started. Bench chunks in passthrough are never purged (transparency). A STOP is applied even if it overtakes its own client's `kWsOpen`; only its `ack` needs the client. ESP32-originated STOPs (driver gone, OTA start) take the same urgent path.
- lwIP socket budget = 16 (the default limit): port 80 httpd 6 + listen + ctrl, port 81 httpd 2 + listen + ctrl, TCP 3333 listen + bench + one refused, OTA UDP 1. R2.12's "≤ 7 + 3 sockets" becomes 6 + 2.
- STOP injected during passthrough is resent every 50 ms (max 10); **all** ACKs with that seq are swallowed for 500 ms (one per resend), not only the first.
- The Uno's WIFI_RESET_REQ / ADMIN_RESET_REQ are answered with ESP_ACK `UNAVAILABLE` while the ESP32 is master (the bridge has no stored WiFi/admin settings); in passthrough the bench answers them.
- WebSocket: `welcome` adds `you` (this client's name) and `owner_client`; streaming rejections (`drive`, `cam_joy`) are reported once per reason (`nack` without `id`, spec 01 §5); rate limits drive 25/s, cam_joy 25/s, all 60/s, STOP never; max 4 WS clients; Uno owner CALIBRATION is shown as `"human"`.
- Camera: anyone may move the camera while nobody drives; while a phone drives only that phone may (`NOT_OWNER` otherwise); `BUSY` during passthrough.
- `icon-192.png` is drawn by `scripts/pack_web.py` at build time (no PNG in git), so `.gitattributes` needs no `-export-ignore` exception; the source archive is ≈ 0.78 MB (measured at the end of Plan C; 0.56 MB before Plans B/C landed).
- `/help` cheat-sheet examples are built by the protogen encoder from a fixed example list (golden.yaml has no HELLO/DRIVE/CAM_JOY vectors); the Tank Logo section is a placeholder until the phase-4 runner exists.
- Chip check uses esptool `flash-id` (v5; `flash_id` fallback for v4) and accepts both `Chip is` and `Chip type:` output.
- Body board: the bridge speaks to the Arduino Mega 2560 (Plan B, design-notes §29) exactly as to the Uno — it only sees the body link (protocol 2, HELLO `commit`).
- Build tools run on Python 3.12 (`uv tool install --python 3.12 platformio esptool`): macOS's system Python 3.9 is too old for the pioarduino platform and `datetime.UTC` in `stamp_version.py`.
- **WebSocket open (found on the board, 2026-10-13):** Arduino-ESP32 3.3.11 / IDF 5.5 does not call the `/ws` handler for the handshake, and `ws_post_handshake_cb` is compiled out (`CONFIG_HTTPD_WS_POST_HANDSHAKE_CB_SUPPORT` unset in the prebuilt libs). So `wsHandler` announces a client to `link_task` (`kWsOpen`) on its **first frame**, marked in the session context (`req->sess_ctx`); the handshake path stays for builds that do call it. The page sends `hello` right after connecting, so it is registered before any `drive`.
- **OTA scripts (found on the first OTA, 2026-10-13):** PlatformIO runs espota with `--debug`, which prints its options including `auth`, and SCons echoes the `upload_source_ota` command line — the OTA password appeared in clear text. `scripts/ota.sh` now filters every output line (`auth=***`) and `upload_source.py` runs espota without echo; the exposed password was rotated. `ota.sh` also resolves `conqueror-bridge.local` to an IP once (espota's own lookup missed a slow mDNS answer). Verified: app → `app1`, source updated, `/info` `matches_fw: true`, password absent from the output.


## R3. Cockpit-lite additions (owner, 2026-10-15; UX hub-ux.md Screen 7b)
Four bridge additions, all named in protocol spec 01 (gateway), so the hub can reuse them:
| Addition | Spec 01 | Bridge change |
|---|---|---|
| `{"t":"sound","name":"startup"}` | §4 `sound` | `WsCmdKind::kSound` → `SOUND {id}`; `name` = the `SoundId` enum name in lower snake case (generated list); unknown name → nack INVALID_COMMAND. Owner rules as `drive` (owner or none). |
| `{"t":"cam_lock","on":true}` | §4 `cam_lock` | `WsCmdKind::kCamLock` → `CAM_LOCK {on}` |
| `tf.yaw_rate` (°/s, one decimal) | §6.1 | `TankSnapshot` keeps `yaw_rate` from TELEM_FAST (0.1 °/s) |
| `welcome.tank.caps` | §6 | adds `turn`, `move`, `drive_rate`, `audio_led`, `calibrate` booleans from HELLO `caps` (CapBit) next to `encoders`, `sensor` |
| `GET :81/capture` | §2 `/api/capture` (slice: no key, stream resolution) | one JPEG from the camera buffer, `Content-Disposition: attachment; filename="tank-<uptime>.jpg"`; shares the stream server; refused (503) while the camera is stopped (OTA) |
The page (`web/basic_drive.html`) gains the Screen 7b layout; budget unchanged (page + help + manifest ≤ 25 + 12 + 6 KB gzipped).

```mermaid
classDiagram
  class WsCodec { <<core, host-tested>> +parseWsCommand(text, len) WsCommand }
  class WsCommand { kind · id · v · w · x · y · active · on · sound_id · t0 · client }
  class WsJson { <<core, host-tested>> +jsonWelcome(caps…) +jsonTf(+yaw_rate) }
  class LinkTask { <<net>> routes kSound → SOUND, kCamLock → CAM_LOCK (owner rules as drive) }
  class StreamServer { <<net>> /stream · NEW /capture }
  class BasicDrivePage { <<web>> chips · heading tape · distance bar · joysticks · LOCK/HOME · SNAP · SOUNDS · MOVES(caps) · vitals }
  WsCodec ..> WsCommand
  LinkTask ..> WsCodec
  LinkTask ..> WsJson
  BasicDrivePage ..> LinkTask : WebSocket /ws
  BasicDrivePage ..> StreamServer : :81 /stream, /capture
```
```mermaid
sequenceDiagram
  participant P as Phone page
  participant B as Bridge (LinkTask)
  participant U as Uno
  P->>B: {"t":"sound","name":"fanfare","id":7}
  B->>B: owner check (as drive)
  B->>U: SOUND {id=FANFARE}
  U-->>B: ACK OK (or UNAVAILABLE if the firmware has no sounds)
  B-->>P: {"t":"ack","id":7} / nack
  P->>B: GET :81/capture
  B-->>P: image/jpeg (attachment)
```
- **`/capture` and sockets (Plan F Task 3):** port 81 keeps `max_open_sockets = 2` (the lwIP budget of 16 is fully used, R2 implementation notes), so a snapshot shares the two viewer sockets: with the phone's stream open it works; with two viewers it is refused (connection not accepted). The camera-stopped (OTA) path answers 503.

### R3.1 Tank check fixes (owner, 2026-10-15, after the first Plan F tank check)
Found on the tank: (1) port 81 served one request at a time — the stream handler loops inside the HTTP server task, so SNAP (`/capture`) and a second viewer hung while one viewer watched; (2) a sound on a muted tank came back as `BUSY` and the page could not tell the tank was muted.

| Change | Detail |
|---|---|
| **Stream task per viewer** (owner option B) | `/stream` takes a viewer slot (max 2, as before), calls `httpd_req_async_handler_begin()` and hands the request copy to a new FreeRTOS task (`cq-stream`, 6 KB stack, core 0) that runs the frame loop and ends with `httpd_req_async_handler_complete()`. The server task is free at once, so `/capture` and the second viewer are served. Socket budget unchanged (`max_open_sockets = 2`): with two viewers open a snapshot is still refused. Task creation failure → the slot is released and the request answered 503. |
| **`audio_mode`** (spec 01 §4) | `{"t":"audio_mode","mode":"normal"\|"quiet"\|"mute","id":n}` → `WsCmdKind::kAudioMode`, `WsCommand::audio_mode` (`proto::AudioModeValue`); unknown/missing mode → nack INVALID_COMMAND. Routed as `sound` (owner or nobody, shared acked slot) → `AUDIO_MODE {mode}`. |
| **`ts.flags` gains `muted`, `quiet`** (spec 01 §6) | from TELEM_SLOW `flags2` (SlowFlagBit kMuted / kQuiet). |
| **Speaker chip** (hub-ux Screen 7b) | shows the flags; tap sends `audio_mode` mute ↔ normal; a `sound` nacked while `muted` toasts "Tank is muted — tap 🔊". |

```mermaid
classDiagram
  class StreamServer { <<net>> streamHandler() begins async · captureHandler() }
  class StreamWorker { <<net, FreeRTOS task per viewer>> frame loop · async_handler_complete · releases viewer slot }
  class WsCodec { +parseWsCommand() kAudioMode }
  class WsJson { +jsonTs() muted · quiet }
  class LinkTask { routes kAudioMode → AUDIO_MODE (as sound) }
  StreamServer ..> StreamWorker : xTaskCreatePinnedToCore
  LinkTask ..> WsCodec
  LinkTask ..> WsJson
```
```mermaid
sequenceDiagram
  participant V as Viewer
  participant S as HTTP server task (:81)
  participant W as cq-stream task
  participant C as Snapshot client
  V->>S: GET /stream
  S->>S: take viewer slot, async_handler_begin
  S->>W: create task (request copy)
  S-->>S: free for the next request
  W-->>V: multipart JPEG frames …
  C->>S: GET /capture
  S-->>C: image/jpeg (served while W streams)
  V--xW: viewer closes
  W->>W: async_handler_complete, release slot, delete task
```

### R3.2 Page refinements (owner, 2026-10-15)
Page only (`web/basic_drive.html`), no bridge or protocol change — pan/tilt already arrive in `tf`:
- **⚡ MAX nn%** pill replaces ⋯ (speed limit at a glance; tap → slider sheet).
- Vitals line `SPEED nn% · TURN ±nn°/s` (the heading duplicate removed).
- **Camera ring as indicator:** ghost dot at ((90 − pan)/90, (90 − tilt)/90) × ring radius (up = smaller tilt angle, design-notes §45); title angles; ring mode from the owner: `you`/`none` → control (knob), anyone else → indicator (knob hidden, input ignored, dot bright).

```mermaid
stateDiagram-v2
  [*] --> Control
  Control --> Dragging: touch (you own or nobody owns)
  Dragging --> Control: release
  Control --> Indicator: owner = IR / other phone / AI
  Dragging --> Indicator: owner taken over (drag cancelled)
  Indicator --> Control: owner = you / none
```

### R3.3 Display filters (owner, 2026-10-15)
Page only (`web/basic_drive.html`): filters change what is **shown**, never what the tank decides (obstacle brake, battery cut-off, stall stay on raw values in the Uno).

| Metric | Input rate | Filter |
|---|---|---|
| Range `tf.dist_cm` | 10 Hz | median of last 5 (null = clear = 999), then shown = median if closer, else shown += 0.3·(median − shown) |
| Turn rate `tf.yaw_rate` | 10 Hz | median of last 3 (one-off spikes), then EMA α = 0.3 (τ ≈ 0.3 s); \|x\| < 2 → 0 |
| Speed / vitals text | 10 Hz | text redrawn at most every 250 ms |
| Battery `ts.batt_v` | 1 Hz | mean of last 10 (reset when USB ↔ pack changes) |
| Latency (pong) | 1 Hz | mean of last 5 |
| Heading | — | none (gyro-integrated on the tank) |

```mermaid
classDiagram
  class RangeView { -buf[5] median of 5 +push(cm or null) shown cm or null }
  class Ema { -alpha -value +push(v) number }
  class MeanN { -n -buf +push(v) number +reset() }
  class TurnRate { median of 3 then Ema(0.3), |x| < 2 → 0 }
  TurnRate ..> Ema
```

### R3.4 RC two-hand controls (owner, 2026-10-15; hub-ux "Drive controls — RC two-hand mode")
Page only; the bridge and the Uno are unchanged (the page converts to `drive {v, w}` and `cam_joy`).
- `Stick(el, onMove, onRelease, axis)`: axis `"xy"` (pads), `"y"` (throttle slider), `"x"` (steering slider).
- **RC → drive:** T = shape(throttle), S = shape(steer), θs = |S|·75°, T0 = 0.15. If S = 0: v = T, w = 0. Else blend b = max(0, 1 − |T|/T0): θ = θs + (90° − θs)·b, M = |T| + (|S| − |T|)·b; v = sign(T)·M·cos θ, w = −sign(S)·M·sin θ; × MAX. The Uno's angle mix (spec 02 §A4.1) turns that "virtual stick" into the tracks, so full steering = the 75° pivot at any speed and zero throttle = spin.
- **Drag camera:** virtual camera stick (x, y) seeded from the last `tf.pan/tilt` (Lite mapping 0.9°/unit: x = (90 − pan)/0.9, y = (90 − tilt)/0.9); drag adds dx/width·200 to x and −dy/width·200 to y (game style, full width = 180°), clamped ±100, sent as `cam_joy active` at 20 Hz; release sends `active:false` (LOCK keeps it). Double-tap (2 taps < 300 ms, within 30 px) → `cam_home`. Entering RC mode (and every `welcome` while in it) sends `cam_lock on`; leaving sends `cam_lock off`.
- **Mode chip** (`#ctlChip`, top row): shows STICK / RC; tap → `setControls(other, true)` unless `drive`, `thr` or `steer` is held (toast, no switch) — a switch never happens mid-drive.

```mermaid
stateDiagram-v2
  [*] --> Single: default / stored choice
  Single --> RC: mode chip (cam_lock on)
  RC --> Single: mode chip (cam_lock off)
  state RC {
    [*] --> Idle
    Idle --> Driving: throttle or steering held (drive every 50 ms)
    Driving --> Idle: both released (stop)
    Idle --> Looking: drag starts on the video (cam_joy 20 Hz)
    Looking --> Idle: lift (camera stays, LOCK)
  }
```

### R3.5 Compact gauges and mode chip place (owner, 2026-10-15)
- Side gauges: the glass boxes are gone; each gauge is a column (value on top, thin bar below, aligned to its screen edge). Battery value = filtered voltage (`x.xxV`, status colour) or `USB`; range value = filtered `nncm` / `CLEAR`. The charge is read from the bar.
- Mode chip `#ctlChip` moved out of the full chip row to the top right, `right = edge + 128 px` (a clear gap left of STOP); still ignored while a drive control is held.
- Speaker chip moved next to the mode chip (`.rchips`, top right, left of STOP); the speed sheet holds only the MAX slider — the mode chip is the only mode switch (owner, 2026-10-15).

### R3.6 Bigger sticks (owner, 2026-10-15) — sizes superseded by R3.8 (equal rings, `--pad` only)
- Stick sizes as CSS variables: `--pad` = min(44vh, 29vw, 240px), `--pad-s` (camera) = min(40vh, 26vw, 210px); short screens (≤ 380 px tall, e.g. a phone with the browser bar) min(55vh, 27vw, 210px) / min(48vh, 23vw, 180px) — about 40 % larger than before. RC sliders follow (`--pad`, steering = 1.2·`--pad-s`).
- Side gauges: from below STOP (60 px) down to `--pad` + 34 px, so they never meet the sticks (on very short screens the bars are short; the values stay).
- Narrow screens (< 800 px): LOCK / HOME / TILT STEER icon-only (like the pills). RC mode: HOME stacks above the camera indicator.
- Checked: no overlaps in single and RC mode at 710×317, 740×360, 844×390, 915×412. Tip for the owner: "Add to Home Screen" runs the page full screen (manifest), giving the sticks and gauges more height.

### R3.7 Edge gauges full height, Lucide icons (owner, 2026-10-15)
- **Gauges (option 1C):** battery and range bars run along the screen edges from below the top row (60 px) to 10 px above the bottom; both sticks sit 24 px further in (`.left` / `.right` offsets) so bars and sticks never touch. Values stay on top of the bars. TILT STEER becomes a small icon button at the drive ring's top-right corner (outside the circle).
- **Icons:** Lucide (ISC/MIT-style licence, lucide-static, pinned version), **inlined** as SVG paths — never loaded from the network (the phone may be on the bridge's own WiFi without internet). Mapping: MAX `gauge`, mode chip `joystick` (STICK) / `gamepad-2` (RC), speaker `volume-2` / `volume-x`, SNAP `camera`, SOUNDS `music`, MOVES `footprints`, LOCK `lock` (the ON state is the green fill), HOME `locate-fixed`, STOP `hand`, TILT `smartphone`, drive knob `navigation-2`, camera knob `scan-eye`, steering knob `circle-dot`, throttle knob `chevrons-up-down`, battery chip/none. Licence notice in the page head comment.

### R3.8 WiFi icon, equal rings, RC transmitter layout (owner, 2026-10-15)
- **WiFi chip (1A):** Lucide `wifi` (RSSI > −55 dBm), `wifi-high` (> −65), `wifi-low` (> −75, amber), `wifi-zero` (≤ −75, amber), `wifi-off` (`/info` unreachable, red); no "WIFI" text.
- **Equal rings:** the camera ring = the drive ring (`--pad-s` = `--pad`).
- **RC like a stick transmitter:** throttle (left, vertical) and steering (right, horizontal) have the **same travel** (steering width = throttle height = `--pad`) and the **same centre height** (steering lifted by `--pad`/2 − 32 px); camera indicator + title above the steering slider, HOME to its left — all out of the thumbs' resting path.

### R3.9 Heading tape (owner, 2026-10-15, option A)
`<canvas id="hdgTape">` + `<b id="hdgVal">` in the top-centre glass (width min(280 px, 28 vw), 46 px tall). `drawTape(head)` (called per `tf`, 10 Hz) clears and redraws: 2.8 px per degree, minor tick every 5°, medium every 15°, labels every 15° step that is a multiple of 30° (numbers) or 45° (N, NE, E, SE, S, SW, W, NW — a letter wins over a number), fixed centre caret; canvas backing size = CSS size × devicePixelRatio (set on resize). No images, no libraries.

### R3.10 Review fixes (owner, 2026-10-15: "fix all", RC option A) and diagrams for R3.5–R3.9
Whole-branch review (60ec480..f275f7a): no critical, 5 important, 24 minor findings. Fixed:
- **Stream sockets closed** when a viewer's frame loop ends (`httpd_req_async_handler_complete` **then** `httpd_sess_trigger_close`, handle and fd saved first — the reverse order lost the close while the async request still owned the session: on the tank port 81 stopped answering and heap fell; fixed and re-tested: 2×6 viewer cycles, capture 200, heap steady) — `complete` alone leaves the socket open (no LRU purge), freezing the page's video and filling the 2 stream sockets. Named task constants; "camera unavailable" vs "max 2 viewers".
- **Camera input ends on owner change and on blur** (cam stream timer cleared, drag-to-look ended silently) — it pinned the camera at home after control returned.
- **RC option A:** lifting the throttle while steering stops and drops the steering (press again from rest to spin); lifting the steering keeps the throttle. Lifting a thumb never speeds the tank up.
- **Camera lock synced:** `cam_lock` (rc or the page's lock) on `welcome` and on `ev body_online` (a rebooted Uno starts unlocked); a refused lock reverts the button.
- **Range fault:** `tf` adds `"dist_fault":true` for a faulted sensor (spec 01 §6.1); the page shows red FAULT, never CLEAR.
- Minor: BUSY wording (another driver vs "Tank busy - try again"); SNAP fetched as a blob and saved (a failed capture never leaves the page); WebSocket closed after 4 s of silence (reconnect); WiFi poll one at a time with a 5 s timeout, unknown RSSI amber; `cam_lock` needs `on`; audio modes from `proto::AudioModeValue`; sound list count `static_assert`ed against `proto::SoundId`; full-firmware `mix()` returns 0/0 instead of NaN when steering is cancelled at standstill; dead CSS/JS/ids removed; stale comments fixed.
- Deferred (owner may revisit): splitting `handleWsText` / `parseWsCommand` (over 40 lines); per-viewer task stack allocated per connection (bounded by 2 viewers) instead of at start-up; drag-to-look mapping for the full firmware's camera ranges; ~7 % over-MAX near 20° stick angle; drag start from the servo position instead of its target. *(2026-10-16: all fixed except the full-firmware drag mapping — see R4.12.)*

```mermaid
classDiagram
  class CockpitPage { <<web, basic_drive.html>> chips · heading tape · gauges · sticks / RC sliders · pills · sheets }
  class HeadingTape { +drawTape(yaw) canvas 2.8 px/° }
  class EdgeGauges { battery voltage + bar · range cm/CLEAR/FAULT + bar }
  class TopRightChips { speaker chip · mode chip (STICK/RC) }
  class Stick { +x +y +held +release(notify) axis xy/x/y }
  class RcMapper { +rcDrive(t, s) virtual stick }
  class DragLook { cam_joy 20 Hz · double-tap home }
  class Filters { RangeView · TurnRate · MeanN }
  CockpitPage *-- HeadingTape
  CockpitPage *-- EdgeGauges
  CockpitPage *-- TopRightChips
  CockpitPage *-- Stick
  CockpitPage *-- RcMapper
  CockpitPage *-- DragLook
  EdgeGauges ..> Filters
```
```mermaid
sequenceDiagram
  participant T as Throttle thumb
  participant S as Steering thumb
  participant P as Page
  participant B as Bridge / Uno
  T->>P: hold 70 %
  S->>P: hold full right
  P->>B: drive (pivot) every 50 ms
  T-->>P: lift
  P->>B: stop
  P->>P: steering dropped (option A)
  S-->>P: lift, press again from rest
  P->>B: drive (spin) every 50 ms
```
```mermaid
stateDiagram-v2
  [*] --> Streaming: viewer slot + async handler + cq-stream task
  Streaming --> Closing: send failed / camera stopped / frame timeout
  Closing --> [*]: sess_trigger_close, async_handler_complete, slot released, task deleted
```

### R3.11 Source download on port 81 (owner, 2026-10-15, after Plan C check 9)
Check 9 showed a 1 MB `/source.tar.gz` on port 80 holding up `/ws` drives (3 deadman stops, a RATE_LIMITED burst): both shared the port-80 server task. Now:
- `/source.tar.gz` is served by the **port-81** server (`sourceRegister(streamServerHandle())`); port 80 keeps `/source.tar.gz` as a **302 redirect** to `http://<Host>:81/source.tar.gz` so `/info` (`source.url`) and the help link keep working.
- The port-81 server starts even if the camera fails (`cameraReady()` false → `/stream` and `/capture` answer 503), so the source stays downloadable without a camera. It starts with the camera stage (WiFi up or 10 s after boot); until it is registered, port 80 answers `/source.tar.gz` with 503 "not ready yet" (final review) instead of redirecting to a closed port. The Host check keeps IPv6 literals (`[fe80::1]`).
- Limit: port 81 has 2 connections; with two video viewers open the download waits for one to close. The download blocks only the port-81 server task (viewers run in their own tasks; a new viewer or `/capture` waits ~2 s).

```mermaid
sequenceDiagram
  participant C as Browser / curl
  participant P80 as httpd :80 (page, /ws)
  participant P81 as httpd :81 (stream, capture, source)
  C->>P80: GET /source.tar.gz
  P80-->>C: 302 Location http://host:81/source.tar.gz
  C->>P81: GET /source.tar.gz
  P81-->>C: application/gzip, 4 KB chunks
  Note over P80: /ws drives keep flowing meanwhile
```

### R3.12 Final review fixes (owner, 2026-10-15)
- Redirect only once port 81 serves the archive (`g_served`, atomic), else 503 + `Retry-After: 10`; IPv6-safe Host.
- Page: on 4 s of silence the page goes offline at once (`goOffline()`: inputs released, pads off, reconnect) instead of waiting for the browser's close; on `welcome` / `body_online` it only re-sends **lock on** (RC mode or its own LOCK) and never while a bench owns the link — it no longer drops another phone's lock with "off".
- Comments: the known tiny fd-reuse window after `complete()` + `trigger_close` (accepted; the reverse order failed on the tank); `g_buf` belongs to the port-81 task.
- Repo: `.superpowers/` and `.playwright-mcp/` ignored; CLAUDE.md index and roadmap brought up to date.

## R4. Motion service — TURN and DRIVE_RATE on the bridge (spec 02 Part E, owner 2026-10-15)
Scope of this revision: **TURN by / to (spin)** and **DRIVE_RATE** for a body without those capabilities (Uno Lite), capability routing, and the 50 Hz telemetry. MOVE, arcs with radius and pose come with the encoders (later revision). Everything new in `core/` is host-tested; `net/link_task` only wires it.

### R4.1 Classes
```mermaid
classDiagram
  class MotionRouter { <<core>> +route(kind, bodyCaps) Route }
  class Route { <<enum>> Forward · Local · Unavailable }
  class MotionService { <<core, host-tested>>
    +startTurn(owner_fd, TurnCmd, now) Start
    +driveRate(owner_fd, v, rate_dps, now) Start
    +cancel(reason)
    +onTelemetry(TelemSample, now) MotionOut
    +tick(now) MotionOut
    +active() bool
    +progressPct() uint8 }
  class TurnController { <<core>> +begin(start_cdeg, target_cdeg, speed_pct) +step(yaw_cdeg, rate_ddps, now) TurnStep }
  class RateLoop { <<core>> +reset() +step(target_dps, rate_ddps, dt_ms) int8 w }
  class TelemSample { yaw_cdeg · rate_ddps · flags · fresh }
  class MotionOut { send bool · v int8 · w int8 · ended bool · end PrimitiveEnd }
  class PrimitiveEnd { kind turn/rate · ok bool · reason Reason }
  class Reason { <<enum>> Done · Cancelled · Stop · NotOwner · Stalled · Timeout · Link · Deadman }
  class LinkTask { <<net>> parses turn / drive_rate / cancel · owner check · feeds TELEM_FAST · sendDrive(v, w) · broadcasts primitive_done }
  MotionService *-- TurnController
  MotionService *-- RateLoop
  MotionService ..> TelemSample
  MotionService ..> MotionOut
  MotionOut *-- PrimitiveEnd
  LinkTask ..> MotionRouter
  LinkTask ..> MotionService
```
- **`MotionRouter`** (pure): `turn` → Forward if HELLO caps has `kTurn`, else Local; `drive_rate` → Forward if `kDriveRate`, else Local; `move` and `turn` with `radius_cm > 0` → Forward if `kMove` / encoders, else **Unavailable** (`nack UNAVAILABLE`, "needs encoders"). Forward = today's frame path (`TURN` / `DRIVE_RATE` frames, acked by the body) — designed now, exercised when a full-firmware body exists.
- **`MotionService`** (Local path) owns at most one primitive, on behalf of one WebSocket client (`owner_fd`, src human / ai as for `drive`). It produces a `DRIVE {v, w}` every new TELEM_FAST (50 Hz = 20 ms) while active, and one `w = 0` + STOP when it ends.
- **`welcome.tank.caps`** reports the effective capabilities: `turn` and `drive_rate` = body caps **or** the local service (true on the Uno Lite now); `move` = body `kMove` only (until encoders).

### R4.2 Gateway commands (spec 01 §4, now parsed)
| WS | Fields | Ack |
|---|---|---|
| `turn` | `by` ° (±1…720) **or** `to` ° (0…359), `speed` % (10…100, default 40), `radius_cm` (0 / omitted = spin), `id` | `ack id` on start; `ev primitive_done{kind:"turn", ok, reason, id}` at the end |
| `drive_rate` | `v` % (−100…100), `yaw_rate` °/s (−180…180, + = CCW / left) | streaming like `drive` (≤ 20 Hz, no ack; rejection reported once) |
| `cancel` | `id`? | `ack` (also when nothing runs) |
Errors: both `by` and `to`, or neither → INVALID_COMMAND; out-of-range → INVALID_COMMAND; not owner → NOT_OWNER; OTA → BUSY; body offline → BODY_OFFLINE.

### R4.3 TURN controller (spin)
- Angles in centi-degrees, yaw wrapped 0…36000; `to` takes the shortest way; `by` keeps its sign and may exceed 180°.
- Remaining error `e = wrap(target − yaw)`; **latency-compensated** `e_p = e − rate × 80 ms` (link + one telemetry period).
- Command `w = sign(e_p) × clamp(Kp × |e_p|, w_min, speed)` with `Kp = 1.0 %/°`, `w_min = 12 %` (the Uno's deadband start PWM already breaks the tracks loose). When `e_p` changes sign the command reverses at `w_min` (small correction).
- **Done (R4.16, floor test):** enter the window at `|e| ≤ 1.5°` when the heading's own average rate over 200 ms is < 15 °/s; stay while `|e| ≤ 2.5°` (heading only); **w = 0 inside**; done after 300 ms in the window with < 2° net movement (else the hold restarts). *(Was: `|rate| < 5 °/s` for 200 ms — hunted on marble.)*
- **Timeout:** `|angle| / 20 °/s + 3 s`. **Stalled:** `|w| ≥ w_min` and `|rate| < 2 °/s` for 1.5 s.
- Expected ±1–2° (acceptance: 10 × 90° on the floor, owner measures; gyro log as evidence). Gains are constants in `motion_config.h` for floor tuning (not settings yet).

```mermaid
stateDiagram-v2
  [*] --> Idle
  Idle --> Turning: turn (owner ok, route Local) / ack id
  Turning --> Settling: |e| ≤ 1.5° and 200 ms heading-average rate < 15 °/s / w = 0
  Settling --> Turning: |e| > 2.5°
  Settling --> Settling: 300 ms hold with ≥ 2° net movement / restart the hold
  Settling --> Idle: 300 ms hold, < 2° net movement / primitive_done ok
  Turning --> Idle: cancel · STOP (anyone) · owner's drive / turn · owner change (IR, other) · timeout · stalled · body offline · owner socket closed / STOP + primitive_done(reason)
```

### R4.4 DRIVE_RATE loop
- Target `r` from the client stream; `v` passed through. `w = ff × r + Kp × err + Ki × ∫err`, `err = r − rate`; `ff = 0.45 %/(°/s)` (floor data 2026-10-15: w 60 % spin ≈ 110–137 °/s), `Kp = 0.3`, `Ki = 0.6 /s`; `w` clamped to ±100 with anti-windup (integration stops while saturated); reset on start and on a sign change of `r`.
- If the client's stream stops for 300 ms → STOP and end (`deadman`) — the same rule as `drive`.
- **Guards:** `diverged` — |w| ≥ 95 % while turning > 5 °/s the wrong way for 0.5 s (R4.11); **`stalled` — |w| ≥ 95 % while |rate| < 2 °/s for 1.5 s** (jammed track, or the Uno's safety gate cutting the PWM — never hold a stalled track, design-notes §56; final review I1, R4.17).
- The Uno receives ordinary `DRIVE {v, w}`: its angle mix, obstacle brake and caps apply; the loop simply asks for more `w` until the gyro agrees.

### R4.5 Sequence (local TURN)
```mermaid
sequenceDiagram
  participant P as Phone / hub
  participant L as LinkTask
  participant M as MotionService
  participant U as Uno Lite
  P->>L: {"t":"turn","by":90,"speed":40,"id":5}
  L->>L: owner check (as drive), route = Local
  L->>M: startTurn(fd, by 90, 40 %)
  L-->>P: {"t":"ack","id":5}
  loop every TELEM_FAST (50 Hz)
    U-->>L: TELEM_FAST yaw, yaw_rate
    L->>M: onTelemetry
    M-->>L: send v 0, w ±12…40
    L->>U: DRIVE (src human, v 0, w)
  end
  M-->>L: ended (done)
  L->>U: DRIVE (0, 0) then STOP
  L-->>P: ev primitive_done {kind turn, ok true, id 5}
```

### R4.6 Wiring rules in `link_task`
- A primitive keeps the owner's drive alive: every service DRIVE goes through `g_owner.onDrive(owner_fd, now)`; a non-`Send` decision ends it with `NotOwner`.
- Ends it: `stop` from anyone (fast path), the owner's `drive` / `turn` / `drive_rate` / `cancel`, `control_changed` away from the owner, `body_offline`, the owner's socket closing, OTA start.
- Telemetry watchdog: no TELEM_FAST for 200 ms while active → end (`Link`) and STOP (the Uno's own link-loss and deadman also stop it).
- `tf.primitive` = `{"kind":"turn","pct":nn}` while active (spec 01 §6.1); the page's tf stays 10 Hz (every 5th of the 50 Hz frames).

### R4.7 Uno side (Uno Lite LLD §18)
`telemetryFastDue` 50 ms → **20 ms** (50 Hz), Lite and full firmware; nothing else. TURN / DRIVE_RATE / MOVE frames keep answering `UNAVAILABLE` on the Lite (that is what routes them to the bridge).

### R4.8 Tests
Host (`test_motion_service`, `test_motion_router`, `test_ws_codec`, `test_ws_json`): router table; codec for turn / drive_rate / cancel (valid, both / neither of by-to, ranges); **closed-loop simulation** against a simple tank model (first-order turn response, 80 ms delay, ±3 °/s noise): `by 90`, `by −90`, `to` across 0°, `by 360` end within ±2° and before the timeout; cancel / STOP / owner loss / telemetry gap end with the right reason and a final `w = 0`; stall detection; drive_rate converges to ±10 % of target within 1 s and stops after 300 ms without updates; welcome caps on the Lite show turn / drive_rate true, move false.
Hardware: 10 × 90° (left and right) on the floor, owner measures; a drive_rate check (stick → steady turn rate on two surfaces).

### R4.9 No MOVES button (owner, 2026-10-15)
Measured moves are for the AI engine, Tank Logo and the hub; a human steers with the stick. The phone page therefore keeps **MOVES hidden** even when `caps.turn` is true (the button and placeholder sheet are removed from the page). TURN / DRIVE_RATE are tested by script (WebSocket client + tape measure), as the floor tests of 2026-10-15.

### R4.10 Implementation notes (Plan H Tasks 1–6, 2026-10-15)
- **Sign:** `turn by` + = CCW / left (the Uno's yaw); Tank Logo `RIGHT a` maps to `by −a`. `to` = shortest way; exactly opposite → +180°.
- **Done window with hysteresis:** enter at |e| ≤ 1.5° (and |rate| < 5 °/s), leave only beyond 2.5° — no hunting around the target at `w_min`.
- **Multi-turn:** the controller integrates the wrapped yaw steps, so `by 360` / `by −720` turn the full amount.
- **Wire format:** `primitive_done` carries the primitive in `"prim"` (`"turn"` / `"rate"`) because `"kind"` is the event kind: `{"t":"ev",…,"kind":"primitive_done","prim":"turn","ok":true,"reason":"done","id":5}`; reasons `done, cancelled, stop, not_owner, stalled, timeout, link, deadman`. `tf.primitive = {"kind":"turn","pct":n}` while active.
- **Routing for now:** Forward (a body that reports TURN / DRIVE_RATE) and Unavailable both answer `UNAVAILABLE` (code 3003); the frame path is left for when a full-firmware body exists. `move` stays an unsupported command until the encoder plan.
- **Ends without extra frames** when a STOP is already on its way (STOP fast path, owner socket close, OTA, body offline), when the owner's own `drive` follows, and on `not_owner` (a bridge STOP would also stop the IR driver).
- **Simulation result** (tank model: 2.2 °/s per %, 8 % static friction, 150 ms lag, 80 ms round trip, ±3 °/s noise): 30 committed runs (10 cases × 3 seeds: ±90°, across 0° both ways, 360°, −720°, 10°, 180°, speeds 12 and 100) all within 0.8°, 90° in ≈ 2 s. Floor acceptance is Task 7.

### R4.11 Review fixes (Plan H review, 2026-10-16)
- **AUTO source (C1):** the motion service sends `DRIVE src = AUTO` (protocol enum `Source.AUTO = 3`). The Uno (Lite and full) never applies car-style reverse steering to AUTO frames, so `drive_rate` with `v < 0` no longer runs away. IR input clears the flag.
- **MotionLink (I1):** `core::MotionLink` sits between `link_task` and `MotionService` and owns the frame policy: `LinkOut{drive, v, w, stop, event, end}`. Its frames use `LinkOwner::keepDriving(fd, now)` — check-only, refreshes the hand-back timer, **never takes ownership**; if the client no longer owns the tank the primitive ends `not_owner` with no frames. `release` ends the primitive; STOP is sent on an end only while the client still owns the tank. No redundant DRIVE 0/0 before the STOP (STOP purges the queue).
- **Diverged guard:** a drive_rate that commands |w| ≥ 95 while the body turns > 5 °/s the other way for 500 ms ends with reason `diverged`.
- **Codec:** `turn speed` ≥ 12 % (the minimum that breaks the tracks loose), `|by|` 1–720°, range checks before casts.
- **Caps rule:** the welcome caps report `turn` / `drive_rate` as available only when the bridge runs them locally (body lacks the cap). `UNAVAILABLE` is the bridge reason 3003; for `drive_rate` it is reported once per stream. `drive_rate` shares the 25/s stream budget with `drive`.
- **Rate loop:** the integral resets when the target rate is 0.
- **Tests:** MotionLink cases (release, forgotten release, IR mid-primitive, bench after release, event frame policy, done before last frame, telemetry gap), reverse drive_rate converges with the car flip modelled, diverging body ends.

### R4.12 Deferred small items cleared (2026-10-16, owner: "fix the small items")
Branch `small-fixes` (on top of `plan-h-motion`). Fixed:
- **Bridge:** `parseWsCommand` split into `readField` / `complete`; `handleWsText` split into one handler per command (behaviour unchanged, codec guard test added). Stream viewers: **two worker tasks created once at start-up** and fed through a queue (no task create / delete per connection) — to be checked on the tank (two phones, reconnects).
- **Page:** a camera drag started while the head is still slewing begins from the page's last target, not the moving position.
- **Uno (Lite and full):** stick distance by an **exact square root** (Lite: integer `isqrt16`; full: `sqrtf`) — the outer track never exceeds MAX (the old estimate `max + 3/8·min` was up to ~7 % over near 20°). Spec 02 §A4.1 and the Lite LLD updated.
- **Uno (full):** a setting changed while a save runs stays dirty (`Settings::changes()` / `markSaved()`); DRIVE_RATE refused for an unusable IMU sends a REJECTED event.
- **Uno Lite:** settings loaded from EEPROM are range-checked like `SETTING_SET` (out of range → defaults); `sendRaw` counts `tx_dropped` (also full); I2C `begin()` sets the PORTC pull-ups one bit at a time (atomic `SBI`), so the A0 buzzer's tone toggle is never lost.
- **Smoke tool:** the termios2 fallback also sets the input speed (CIBAUD); `close()` sends its STOP even while paused.
- Already done earlier (found while clearing): settings `loadBlock` buffer sized from the structs; WHO_AM_I accepts MPU-6500 / 9250.

Still open (need hardware or a design decision): **drag-to-look for the full firmware's camera ranges** — the page cannot know the body's pan/tilt limits (HELLO has no profile or ranges; a protocol change to decide with the owner, low priority while the full firmware waits for its board); PCINT2 ISR duration and WS2812 timing — measure on hardware.

### R4.13 Fallback AP after 10 s (owner, 2026-10-16)
The bridge opens its own network `conqueror-bridge` **10 s** after it cannot reach the home WiFi (was 30 s): at boot, or 10 s after the home WiFi drops. A normal join takes ~2 s (logs 2026-10-16: 1.6–1.8 s), so 10 s leaves 5× margin; 5 s was rejected because some routers need 3–6 s for the WPA login plus DHCP. Opening the AP too early is harmless: while no client is connected the bridge retries the home WiFi every 60 s and switches back. `core::kStationTimeoutMs` = 10000; host tests `test_fallback_ap_after_10s`, `test_station_lost_reconnects`; help page updated.

### R4.14 Camera clock 10 MHz — the camera was drowning the WiFi (owner, 2026-10-16)
Symptom (from 2026-10-15, with the same main firmware that had worked): station joins with a strong signal (−35…−47 dBm) but most traffic is lost — 93–100 % ping loss, 1–2 s delays, phones dropped after 3–7 s ("silent for 3 s"); the same with the bridge's own AP and a phone next to it, on battery and on USB. Bisected with a throw-away test sketch over USB (home WiFi, channel 6):

| Sketch | Pings | Median |
|---|---|---|
| WiFi only, TX 19.5 dBm | 40/40 | 5 ms |
| WiFi only, TX 15 dBm | 40/40 | 6 ms |
| + camera, XCLK 20 MHz (bridge settings) | 12/23 | 431 ms |
| + camera, XCLK 10 MHz | 37/37 | 36 ms |
| Full bridge (main + 10 MHz), camera on | 14/20 (Mac), 10/10 (Linux) | 0.2–0.7 s; `/info` 1–6 s |
| Full bridge, camera **not started** | 30/30 | 15 ms; `/info` 0.03 s |

So the radio, antenna and the rest of the bridge are fine and the running camera interferes; 10 MHz only reduces it. The same camera worked at 20 MHz until 2026-10-15, so a **physical cause is most likely** (camera module / ribbon moved, damaged or touching the module) — to inspect; why it started now is not proven (ribbon cable moved nearer the antenna, or the router's auto channel now on 6 where a 20 MHz harmonic, 2440 MHz, sits mid-channel). Fix: `board::kCamXclkHz` = **10 MHz**. Cost: fewer frames per second from the sensor (to measure; 16 MHz is the fallback if it is too slow). Also route the camera ribbon away from the module's antenna end.

**R4.14 follow-up (same day, more runs).** Results vary strongly from one boot to the next with the *same* firmware, so single runs mislead:
- **Camera not running: clean every time** (5 boots: test sketch at 19.5 / 15 dBm, bridge with the camera not started ×2, mode cycle "off" while the link was good).
- **Camera running: bad on most boots, clean on some** — at 10 MHz and 20 MHz, QVGA / VGA / SVGA, frames in PSRAM or DRAM, continuous or capture-on-request; a bad state can outlast stopping the camera by ~40 s.
- Bridge variants (no Uno link task, no TCP poll, UART without task, 10 ms link tick) were each good on one boot and bad on another — **none is proven**; the "link task" lead is withdrawn.
- Conclusion: the running camera is the trigger and the strength of its effect changes between boots — an electrical / RF coupling problem on the board or camera (module, ribbon, power), not a firmware feature. Options for the owner: replacement camera module or ribbon, shielding / ferrite / routing, an external-antenna board; in firmware, run the camera only while someone watches (sensor powered down otherwise) so control never depends on it.

### R4.15 Camera off for now (owner, 2026-10-16)
Owner decision: run **without the camera** until the module is replaced; the camera comes back with the AI work, so video is not needed meanwhile. `board::kCameraEnabled = false`: the bridge never starts the camera (log `camera: disabled`); port 81 still serves `/source.tar.gz`, `/stream` and `/capture` answer 503 "camera unavailable", the page shows its no-video state, `welcome.caps.sensor` is `"none"`. To re-enable: set it to `true` (XCLK stays 10 MHz, R4.14).

### R4.16 Turn settling on a slippery floor (Plan H Task 7 floor test, 2026-10-16, owner approved)
Floor test on marble: `turn by 90` at speed 40 reached 90° in ~1.1 s (peak 120 °/s), then **shook left-right** for 6 s until the 7.5 s timeout. Cause: the done window required the *momentary* gyro rate < 5 °/s, which a jerking tank never shows (±55 °/s while the heading stayed within ±2°), and outside the window the latency term (e − rate · 80 ms) turned those jerks into a phantom ±4.4° error and ±12 % corrections — a limit cycle.
Fix (`TurnController`):
- **Enter** the window at |e| ≤ 1.5° only if the **heading's own average rate over the last 200 ms** is < 15 °/s (still sweeping through at speed → keep braking). The average comes from the unwrapped heading history (16 samples), so a shaking gyro averages out.
- **Stay** while |e| ≤ 2.5°, by heading only; **inside, w = 0** — no corrections at all.
- **Done** after **300 ms** in the window with **< 2°** net movement over it (average < 6.7 °/s); otherwise the hold restarts (a real drift is not "done" and corrects once it leaves the window).
- Constants `kWindowEnterRateDdps` 150, `kAvgRateMs` 200, `kWindowHoldMs` 300, `kSettleMoveCdeg` 200 (`kWindowRateDdps` removed). Host tests: `test_turn_shaking_at_target_finishes_without_corrections` (RED before: −12 %), `test_turn_slow_drift_is_not_done`, the hold / hysteresis tests now arrive at a stand-still; the 30 closed-loop runs stay within 2°.

### R4.17 Final review fixes (2026-10-16)
Final review of 25749de..a7409f0 (report `.superpowers/sdd/2026-10-15-plan-h-motion-service/final-review.md`): 0 Critical, 1 Important, 14 Minor.
- **I1 fixed — drive_rate stall end:** saturated (|w| ≥ 95 %) with |rate| < 2 °/s for 1.5 s ends `stalled` (as TURN). Tests `test_rate_stalled_body_ends` (RED before: held 100 % for 15 s), `test_rate_straight_is_not_stalled`.
- R4.3 turn diagram updated to the R4.16 window (review minor 13).
- Minors deferred for the owner (listed in the ledger and the hand-over): turn by ≤ 1.5° ends done without moving; stream workers created with the camera disabled; uint8 settings change counter; unknown end reason maps to "done"; stale comments; drive_rate rate 0 with v ≠ 0 alternates with the Uno's heading hold; a missing "arrive while sweeping" unit test; the 10 s AP timeout also applies to a mid-session WiFi drop; IR-mid-turn hardware check; **a full TX queue ends a primitive "link" without a STOP** (Uno deadman bounds it); **no protocol-version bump for `Source::AUTO`** (a new bridge with an old Uno could flip reverse drive_rate — caught by the diverged guard after 0.5 s).
- **Owner-approved minor fixes (2026-10-17):** (12) a DRIVE that cannot be queued while the body is still synced ends the primitive `link` **with a STOP** (`MotionEvent::kTxFull`; `kBodyOffline` only when the body is gone) — test in `test_link_events_frames_policy`; (14) **protocol version 3** (`protocol/defs/meta.yaml`): a new bridge marks an old Uno *incompatible* and never syncs it, so AUTO frames cannot reach a body that would car-flip them. Both boards and the Linux smoke tools' protocol copy must move to 3 together.

---

## Revision 5 — Debug metrics over WiFi (owner approved 2026-10-17, design-notes §61)

### R5.0 Why and scope
Floor tests need the body's raw numbers (encoder counts, applied PWM, measured speed, heading, loop health) without a USB cable and S1 flipping. The Uno already sends them in `TELEM_FAST` (50 Hz) and `TELEM_SLOW` (1 Hz); the bridge forwards only the phone subset (`tf` 10 Hz, `ts`). Revision 5 adds an **opt-in per-client debug stream** — bridge only: **no Uno change, no protocol (frame) change**, no extra load for clients that do not ask. Developer feature like the rest of the bridge (no authentication, home network).

### R5.1 WebSocket API (spec 01 §5 / §6.5)
- **Command** `{"t":"debug","on":true|false,"hz":10|50,"id"?}` — any role (read-only data; no ownership). `hz` optional, default 10; anything else → INVALID_COMMAND. `on:false` stops it. Acked when `id` is given. Counted in the client's command budget (not the stream budget).
- **`{"t":"td",…}`** fast debug, sent to that client only, at 10 Hz (every 5th TELEM_FAST) or 50 Hz (every frame):
  `{"t":"td","seq":n,"uno_ms":u,"enc":[l,r],"pwm":[l,r],"cmd":[l,r],"act":[l|null,r|null],"yaw":d,"rate":d,"pitch":d,"roll":d,"dist_mm":m|null,"closing":c,"pan":d,"tilt":d,"flags":raw,"prim":k,"pct":p}`
  — units: `enc` counts (rising edges, 960 / wheel turn, §56); `pwm` −255..255 applied; `cmd` / `act` % (`act` null = unknown, −128 on the wire); `yaw` 0..360°, `rate` °/s, `pitch`/`roll` °; `dist_mm` null = no echo (65535) or fault (65534, then `"dist_fault":true`); `closing` cm/s; `pan`/`tilt` °; `flags` = raw `TELEM_FAST.flags` (FastFlagBit); `prim`/`pct` = the body's own primitive fields. `seq` counts this client's `td`.
- **`{"t":"tds",…}`** slow debug, to the same clients once per new `TELEM_SLOW`:
  `{"t":"tds","uptime_s","reset_reason","batt_mv","driving","temp","owner","flags2","accel_var","loop_load","loop_max_us","free_ram","err_frames","err_i2c","settings_crc","env":[speed,accel,lock],"profile","cal":[a,b,c],"hw"}` — all raw `TELEM_SLOW` values.
- Not included (not in the frames): the PWM *asked* of the safety supervisor, and the bridge's own motion-service internals (the latter could follow later as `tdm`).

### R5.2 Classes
```mermaid
classDiagram
  class WsCommand {
    +WsCmdKind kind  %% + kDebug
    +bool on
    +uint8_t debug_hz  %% 10 or 50
  }
  class WsClients {
    +setDebug(fd, uint8_t div) bool
    +debugDiv(fd) uint8_t  %% 0 off, 1 = 50 Hz, 5 = 10 Hz
    +nextDebugSeq(fd) uint32_t
  }
  class WsJson {
    +jsonTd(out, cap, seq, TankSnapshot) size_t
    +jsonTds(out, cap, TankSnapshot) size_t
  }
  class LinkTask {
    -telemetry(now)
    -sendDebug(TankSnapshot, bool fast, bool slow)
  }
  WsCommand <.. LinkTask : parse "debug"
  LinkTask --> WsClients : div / seq per client
  LinkTask --> WsJson : td / tds
```
- `WsClients::Client` gains `uint8_t debug_div` (0 = off) and `uint32_t debug_seq`; both reset on `add` / `remove`, so a reconnecting client starts off.
- `parseWsCommand`: `"debug"` → `WsCmdKind::kDebug`; needs `on`; `hz` ∈ {10, 50} (default 10).

### R5.3 Sequence
```mermaid
sequenceDiagram
  participant R as Recorder (WS client)
  participant L as LinkTask
  participant U as Uno
  R->>L: {"t":"debug","on":true,"hz":50,"id":1}
  L-->>R: {"t":"ack","id":1}
  loop every TELEM_FAST (50 Hz)
    U->>L: TELEM_FAST
    L-->>R: {"t":"td",...} (if fast_count % div == 0)
  end
  U->>L: TELEM_SLOW (1 Hz)
  L-->>R: {"t":"tds",...}
  R->>L: {"t":"debug","on":false}
```

### R5.4 Load
`td` ≈ 230 B; at 50 Hz ≈ 12 KB/s per debug client (camera off, R4.15). JSON is built once per frame and sent to each debug client (fan-out like `tf`). `kWsJsonMax` (384 B) covers both messages (tests check the length).

### R5.5 Recorder tool (`tools/smoke/td_record.py`, Python 3.12, typed, ruff + pyright strict)
`uv run python td_record.py [--host conqueror-bridge.local] [--hz 50] [--seconds 10] [--out run.csv]`: connects as a viewer (never takes control), sends `debug on`, writes one CSV row per `td` (+ the latest `tds` values as columns), prints a summary (rows, achieved rate, encoder counts per side and per second, heading change, PWM range), sends `debug off`. Driving during a recording stays with the phone, IR or a test script; the recorder only watches.

### R5.6 Tests (host)
Codec: `debug` on/off, `hz` 10/50/default, bad `hz` / missing `on` → invalid. WsClients: set / clear / reset on remove and re-add, per-client seq. WsJson: exact `td` / `tds` strings for a known snapshot (incl. null `act` / `dist_mm`, `dist_fault`), length < `kWsJsonMax`. Link task wiring: hardware check — the recorder at 10 and 50 Hz shows ~10 / ~50 rows/s and encoder counts that move with the tracks.

### R5.7 Hardware check (2026-10-17)
Bridge `66bd0d4` over OTA, tank idle on the table: `td_record.py` received **81 rows in 8.0 s (10.1/s) at 10 Hz** and **399 rows in 8.0 s (50.1/s) at 50 Hz**, all fields filled, `tds` once a second (battery 8.3 V, free RAM 259 B). The recorder pings once a second — the bridge closes a client silent for 3 s (found on the first run). The Uno Lite reports `loop_load` / `loop_max_us` as 0 (not measured by the Lite). Driving check with encoder counts: next floor session.


---

## Revision 6 — Phone page: stall / fault stop banner (owner approved 2026-10-17, design-notes §67)

### R6.0 Why and scope
Plan I made the Uno stop **both** tracks and hold them stopped (MotionLatchLite) on a stall, an encoder fault or a steering runaway, until the driver releases (STOP, DRIVE 0/0, IR drive key up). The phone page only showed a short toast, so the driver saw a tank that "ignores the stick". Revision 6 is **page only** (`firmware/esp32/web/basic_drive.html`): no bridge C++, no Uno, no protocol change — the bridge already forwards the events (`ws_json.cpp`: `stall` / `encoder_fault` with `side`, `heading_fault` with `err_deg`).

### R6.1 Behaviour
- On `{"t":"ev","kind":"stall"|"encoder_fault"|"heading_fault"}` the page shows a **slim red one-line banner in the middle of the screen** (the driver watches the video, not the top bar) and vibrates 200 ms:
  - `Stopped: <side> track stuck - release to drive`
  - `Stopped: <side> encoder fault - check its wire`
  - `Stopped: steering ran away - check motor wiring`
- It stays up exactly while the Uno holds the stop: it clears when **this page sends** `stop` or `drive 0/0` (the same messages that free the Uno's latch; touching a stick sends 0/0 first, so the touch already releases). A second latch event replaces the text.
- Backups (another client or the IR remote released it): clears when `tf.spd_cmd` shows the tracks driven again for > 1 s after the event, or after 10 s while this page is not driving.
- The 1 Hz `ts` handler re-shows the latch text instead of clearing "bad" banners while the body is online; body-offline / S1 banners still take the (top) slot when they apply.
- **Every banner** (stall / fault stops, S1 "Uno can't hear the ESP32", body offline, protocol mismatch, busy) uses the same slim one-line style in the middle of the video (owner, after the S1 banner showed at the top). Text longer than 90 % of the width ends in "…".

### R6.2 Page parts
```mermaid
classDiagram
  class LatchBanner {
    -number latchAt  %% ms of the event, 0 = none
    -string latchText
    +showLatch(ev)
    +clearLatch()
  }
  class Banner {
    -string bannerKind  %% "", warn, bad
    +banner(kind, text)
  }
  class Socket {
    +send(obj)  %% stop / drive 0,0 -> clearLatch()
    +onMessage(m)
  }
  Socket --> LatchBanner : ev stall / encoder_fault / heading_fault
  Socket --> LatchBanner : tf (backup clear), ts (re-show)
  LatchBanner --> Banner
```

### R6.3 States
```mermaid
stateDiagram-v2
  [*] --> Hidden
  Hidden --> Shown : ev stall / encoder_fault / heading_fault
  Shown --> Shown : another latch event (text replaced) / ts (re-shown)
  Shown --> Hidden : page sends stop or drive 0/0
  Shown --> Hidden : tf tracks driven > 1 s after the event
  Shown --> Hidden : 10 s and this page not driving
```

### R6.4 Tests
Local browser with a fake WebSocket (Playwright, 844 × 390): event shows the centred banner (25 px tall); a `ts` keeps it; STOP clears it and sends one `stop`; a heading_fault shows the runaway text; touching the throttle clears it. Hardware (bridge `2ad6ed8`): held track on the stand — banner centred, cleared on release, repeatable (§67; a dead-stopped track on the stand reads as an encoder fault — slow it instead).

### R6.5 "Encoder off" note (owner, 2026-10-17)
An encoder fault stays until the Uno restarts (kept by design — owner: "keep restart"); that side then has no stall detection and no track sync. So the driver knows:
- **Bridge:** `jsonTs` adds `"encoder_fault"` to `ts.flags` while `TELEM_FAST.flags` bit `kEncoderFault` is set (test `test_ts_encoder_fault_flag`). No Uno or protocol change.
- **Page:** while that flag is in `ts`, a small amber line under the heading tape: `Right encoder off - restart the tank to re-arm` (side taken from the `encoder_fault` event if this page saw it, else `Encoder off - …`). It does not use the banner slot, so it stays visible after the red stop banner clears; it goes when the flag goes (restart).
- Checked in the local browser (fake WebSocket): note without / with side, stays after STOP, clears when the flag goes. **On the tank (bridge `9038193`, stand): dead-stopped track → red fault banner → amber note stayed after release → gone after a restart — "working" (owner).**

---

## Revision 7 — MOVE by distance + counts-per-cm calibration (Plan K; spec 02 Part G, design-notes §68)

### R7.0 Scope
Bridge only: the motion service gains a third primitive, `move`, run as `DRIVE {src AUTO, v, w = 0}` on every `TELEM_FAST`; `counts_per_m` lives in NVS with a `calib` WebSocket command; `tools/smoke/move.py` drives and calibrates. No Uno, body-frame or protocol-version change. Existing behaviour of `turn` / `drive_rate` unchanged (their tests stay green).

### R7.1 WebSocket API
- `{"t":"move","dist_cm":n,"speed"?:p,"id"?}` — `dist_cm` integer, 1 ≤ |n| ≤ 500; `speed` integer 10…100, default 40; any `heading` key → `INVALID_COMMAND` ("heading not supported"). Parsed into `WsCmdKind::kMove`, `WsCommand.move_cm` (int16), `WsCommand.speed`. Motion command: dropped behind a STOP like `turn` (`isMotion`).
- `{"t":"calib","counts_per_m"?:n,"id"?}` → `WsCmdKind::kCalib`, `has_cpm`, `cpm` (uint16). Without the field: reply `{"t":"calib","counts_per_m":n,"roll_mm":m,"roll_last":…,"roll_watched":…,"roll_read":…}` (R7.9) to that client (any role). With it: 3000…15000 else `INVALID_COMMAND`; sender must be the driver (`LinkOwner::driverFd()`) else `NOT_OWNER`; a running primitive → `BUSY`; saved → ack + the same `calib` reply.
- `primitive_done` gains `"prim":"move"`, reasons `"blocked"`, `"encoder_fault"`, and for moves `"moved_cm":x.x` (one decimal, counted at the end). `tf.primitive.kind = "move"` with its pct.
- `welcome.tank.caps.move` = body has `kMove` (forwarded, later) **or** (body has `kEncoders` and not `kMove`) — the motion service runs it.

### R7.2 Classes
```mermaid
classDiagram
  class MotionTelem {
    +uint16_t yaw_cdeg
    +int16_t rate_ddps
    +int32_t enc_l
    +int32_t enc_r
    +uint32_t flags  %% TELEM_FAST FastFlagBit
  }
  class MoveController {
    +begin(int32_t enc_l, int32_t enc_r, int16_t dist_cm, uint8_t speed, uint16_t cpm, uint32_t now)
    +step(MotionTelem t, uint32_t now) MoveStep
    +progressPct() uint8_t
    +movedMm() int32_t
    -int32_t m_start_l, m_start_r, m_target  %% counts, > 0
    -int8_t m_dir  %% +1 / -1
    -int32_t m_done  %% counts travelled (direction-signed)
    -int32_t m_last_progress, uint32_t m_progress_ms
    -uint32_t m_blocked_since, m_deadline
  }
  class MoveStep {
    +int8_t v
    +bool done
    +bool stalled
    +bool blocked
    +bool timeout
  }
  class MotionService {
    +startMove(int fd, MotionTelem t, int16_t cm, uint8_t speed, uint16_t cpm, int32_t id, uint32_t now)
    +onTelemetry(MotionTelem t, uint32_t now) MotionOut
    +cancel(EndReason) MotionOut
    -stepMove(MotionTelem, uint32_t) MotionOut
  }
  class PrimitiveEnd {
    +PrimKind kind  %% + kMove
    +EndReason reason  %% + kBlocked, kEncoderFault
    +bool has_moved
    +int32_t moved_mm
  }
  class MotionLink {
    +onTelemetry(MotionTelem t, uint32_t now) LinkOut
    +onEvent(MotionEvent e, uint32_t now) LinkOut  %% + kBodyStall, kBodyEncoderFault
  }
  class CountsPerM {
    <<namespace motion>>
    +kCpmDefault = 7560
    +kCpmMin = 3000
    +kCpmMax = 15000
    +validCpm(uint32_t) bool
  }
  class MotionStore {
    <<net, Preferences "cq_motion">>
    +load() uint16_t  %% default when missing / out of range
    +save(uint16_t cpm) bool
  }
  MotionService --> MoveController
  MotionService ..> MoveStep
  MotionLink --> MotionService
  MotionService ..> PrimitiveEnd
  MotionStore ..> CountsPerM
```
- `MotionTelem` is the argument of `MotionService::onTelemetry` / `MotionLink::onTelemetry`; the old `(yaw, rate)` form stays as a thin inline overload for turn / rate callers and tests (plan K: no churn in the Plan H tests).
- `routeMove(caps)`: `kMove` → Forward; `kEncoders` → **Local**; else Unavailable (was: Unavailable without kMove).
- Tuning constants in `motion_config.h`: `kMoveSlowCm = 10`, `kMoveCrawlPct = 15`, `kMoveSpeedMin = 10`, `kMoveSpeedDefault = 40`, `kMoveMaxCm = 500`, `kMoveStallMs = 1500`, `kMoveStallCm = 1`, `kMoveBlockedMs = 2000`, `kMoveTimeoutCmPerS = 5`, `kMoveTimeoutBaseMs = 3000`.

### R7.3 MoveController behaviour
- `begin`: target = |cm| × cpm / 100 counts (≥ 1); dir = sign(cm); deadline = now + |cm| × 1000 / 5 + 3000 ms; progress reference = 0 at now.
- `step`: travelled = ((enc_l − start_l) + (enc_r − start_r)) / 2 — raw deltas: the Uno's counts rise forward **and** reverse (review C1); never their absolute value, so a Uno restart (counts back to 0) gives a negative distance and ends `stalled`, not a false `done`. `dir` only signs v and `movedMm`.
  - travelled ≥ target → `done` (v 0).
  - remaining = target − travelled; slow zone = kMoveSlowCm × cpm / 100 counts; |v| = remaining ≥ slow ? speed : crawl + (speed − crawl) × remaining / slow (integer, never below crawl; speed < crawl → speed). v = dir × |v|.
  - progress: travelled grew by ≥ kMoveStallCm since the reference → new reference (now); else now − reference ≥ 1.5 s → `stalled`.
  - `blocked` flag (FastFlagBit::kBlocked) continuously for ≥ 2 s → `blocked` (its time also restarts the progress reference, so an obstacle ends as `blocked`, not `stalled`).
  - now ≥ deadline → `timeout`.
  - no progress for 1.5 s on a **forward** move with `dist_mm` < `kMoveObstacleMm` (250) → `blocked` instead of `stalled` (`MotionTelem.dist_mm` from TELEM_FAST; floor 2026-10-17: the Uno's slow-down stops the tank without its blocked flag).
- `progressPct` = min(100, travelled × 100 / target), 0 while travelled < 0; `movedMm` = travelled × 1000 / cpm.

```mermaid
stateDiagram-v2
  [*] --> Cruise : startMove
  Cruise --> SlowDown : remaining < 10 cm
  Cruise --> SlowDown : move shorter than 10 cm (from the start)
  SlowDown --> Done : travelled >= target
  Cruise --> Ended : stalled / blocked / timeout / Uno stall / encoder_fault / cancel / stop / not_owner / link
  SlowDown --> Ended : same ends
  Done --> [*] : DRIVE 0/0 + STOP, primitive_done ok
  Ended --> [*] : STOP (while owner), primitive_done reason
```

### R7.4 Uno events during a move
`handleLinkEvents`: EVENT `stall` → `MotionEvent::kBodyStall`, `encoder_fault` → `kBodyEncoderFault`. `MotionLink::onEvent` ends a running **move** with `stalled` / `encoder_fault` **and a STOP while the client is still the owner** (the Uno has already stopped both tracks; the STOP ends the primitive cleanly). For turn / rate these events change nothing (they keep their own stall checks — unchanged behaviour).

### R7.5 Sequence
```mermaid
sequenceDiagram
  participant T as move.py
  participant L as LinkTask
  participant S as MotionService / MoveController
  participant U as Uno
  T->>L: {"t":"move","dist_cm":100,"speed":40,"id":7}
  L->>L: route Local, encoders ok, onDrive(fd) = Send
  L->>S: startMove(fd, telem, 100, 40, cpm, 7)
  L-->>T: ack 7
  loop every TELEM_FAST (20 ms)
    U->>L: TELEM_FAST (enc, flags)
    L->>S: onTelemetry
    S-->>L: DRIVE v (40 -> crawl in the last 10 cm), w 0
    L->>U: DRIVE src AUTO
  end
  S-->>L: ended done, moved_mm
  L->>U: STOP
  L-->>T: primitive_done prim move ok moved_cm
  T->>L: debug td (0.5 s later: counts after roll-on)
```

### R7.6 Link task wiring
- `handleMove(fd, id, c, now)` (pattern of `handleTurn`): OTA → BUSY; `routeMove` ≠ Local → UNAVAILABLE; body offline / no telemetry → BODY_OFFLINE; `TELEM_FAST.flags` `kEncoderFault` → UNAVAILABLE; `onDrive` ≠ Send → its nack; end the old primitive (`kOwnerCommand`); `startMove(…, g_cpm, …)`; ack.
- `handleCalib(fd, id, c)`: as R7.1; `MotionStore::save` then `g_cpm = n`. `g_cpm` loaded once at boot (`MotionStore::load`).
- `runMotion(g_motion.onTelemetry(MotionTelem{…from snap.fast…}, now), now)`; `progressPct` / `PrimitiveView` include move.

### R7.7 Tool `tools/smoke/move.py`
Python 3.12, typed, ruff + pyright strict; uses `bridge_echo.WsClient` like `td_record.py`.
- `move.py CM [--speed P] [--host H]`: hello → debug on (10 Hz) → `move` → waits for `primitive_done` (prints reason, `moved_cm`) → 0.5 s → last `td` counts → prints counted / after-roll cm (with the bridge's `counts_per_m`, read by `calib`) and heading change → release.
- `move.py --calibrate [--speed P]`: loop: run `move 100`, ask "measured cm?" (blank = discard run), `cpm_i = counts_travelled_after_roll × 100 / measured`; print the running mean; "again / save / quit"; save → `calib` with round(mean).
- Pure helpers `counts_travelled(start, end, direction)`, `new_cpm(counts, measured_cm)`, `mean_cpm(runs)` unit-tested (`tools/smoke/tests/test_move_math.py`; pytest added as a dev dependency of `tools/smoke`).

### R7.8 Tests (host, `pio test -e native`)
- `test_move` (new suite): MoveController against a plant (counts follow v with a 60 ms lag, ~1 cm roll-on after v 0): 100 cm done at target; v = speed until 10 cm to go, then falls to the crawl; 5 cm move crawls; reverse (−50) counts down and ends done; progress 0 → 100; stalled (no counts 1.5 s); blocked flag 2 s → blocked (not stalled); timeout; `movedMm`.
- `test_motion` (existing suite: service, link, router): move start / replace by owner command; Uno stall / encoder_fault events end a move (STOP while owner) and leave a turn unchanged; cancel / STOP / not_owner / link ends for move; existing turn / rate tests updated to `MotionTelem`.
- `test_ws_codec`: move ranges (0, ±501, 9 / 101 speed, non-integer), default speed, `heading` refused, calib with / without value, range.
- `test_ws_json`: `primitive_done` move with `moved_cm` (e.g. 99.6), new reasons, `tf.primitive` move, `calib` reply, `caps.move` true for an Uno with encoders.
- (`test_motion`) routeMove with / without kEncoders / kMove.
- MotionStore is a thin Preferences wrapper (hardware): checked on the tank — save, reboot, read back.

### R7.9 Learned early stop (spec 02 §G6, owner 2026-10-17)
```mermaid
classDiagram
  class RollLearner {
    +begin(int32_t counts_at_stop, uint32_t now)
    +observe(int32_t counts, bool driven, uint16_t cpm, uint32_t now, int32_t& mm) bool
    +watching() bool
    +cancel()
    -bool m_on
    -bool m_zero_seen  %% the PWM dropped to 0 since the STOP
    -int32_t m_stop, m_last
    -uint32_t m_start_ms, m_change_ms
  }
  class MoveController {
    +begin(..., uint32_t now, uint16_t roll_mm = 0)
    -int32_t m_stop_at  %% max(target - roll counts, target / 2)
  }
  class MotionStore {
    +loadRoll() uint16_t  %% default 25, 0..80
    +saveRoll(uint16_t mm) bool
  }
  RollLearner ..> MotionStore : average saved when changed >= 1 mm
```
- `rollAverage(old_mm, reading_mm)` = (3 × old + reading + 2) / 4; constants `kRollDefaultMm 25`, `kRollMaxMm 80`, `kRollSettleMs 100`, `kRollWindowMs 600` (`motion_config.h`).
- `RollLearner::observe`: a non-zero PWM counts as "driven again" (discard) only **after** a 0-PWM frame was seen (`m_zero_seen`: frames in flight before the STOP took effect still carry the old PWM — floor 2026-10-17); at settle there is **no reading unless `m_zero_seen`** (still driving, e.g. a turn right after the move — review 2 I1).
- Any accepted non-zero `drive`, `turn`, `drive_rate` or `move` calls `g_roll.cancel()`.
- `MoveController::step`: `done` when travelled ≥ `m_stop_at`; progress still against the full target.
- Link task: when `runMotion` broadcasts a move `done`, `g_roll.begin(mean(enc_l, enc_r))`; on each TELEM_FAST while watching, `observe(mean, pwm_l ≠ 0 ∨ pwm_r ≠ 0, g_cpm, now, mm)` → `g_roll_mm = rollAverage(g_roll_mm, mm)`, `MotionStore::saveRoll` when it changed by ≥ 1 mm; `startMove(…, g_roll_mm)`; a new primitive cancels the learner. `jsonCalib(out, cap, cpm, roll_mm)` → `{"t":"calib","counts_per_m":n,"roll_mm":m}`; the link task appends learner diagnostics: `,"roll_last":mm|-1,"roll_watched":n,"roll_read":n}` (last reading, moves watched / readings taken since boot — the floor check that found the in-flight frames).
- Tests (`test_move`): learner — settles after 100 ms without change, gives up at 600 ms, discards when driven, discards > 80 mm, average maths; MoveController — stops `roll` early, never before half the target; `test_ws_json` calib with roll_mm.

---

## Revision 8 — Arcs, pivots, minimum drive_rate (Plan L; spec 02 Part H, design-notes §70)

### R8.0 Scope
Bridge only (no Uno or protocol change). The motion service gains two primitives — **arc** (`turn` + `radius_cm`, gyro-closed: ω = v_meas / R) and **pivot** (`turn` + `pivot`, the spin controller with the inside track at 0) — a radius / speed **band check** with a helpful refusal, and a **65 °/s minimum** for spinning `drive_rate`. Spin, drive_rate with v ≠ 0 and move are unchanged.

### R8.1 WebSocket API
- `turn` gains `"pivot":bool` (`WsCommand.pivot`); `pivot` with `radius_cm` > 0 → `INVALID_COMMAND`. Speed for every turn 12…100 (unchanged).
- A refused arc → `{"t":"nack","id"?,"code":"COMMAND_3006","reason":"INVALID_COMMAND","message":"radius 40 cm: use speed 43-64 %, or pivot"}` or `"... radius 20 cm too tight (min 31): use pivot"` (`jsonNackMessage`).
- `primitive_done` for arcs and pivots: `"prim":"turn"` (as the spin). `tf.primitive`: `{"kind":"turn"|"rate"|"move","pct":p,"limited"?:true}` — `limited` while a spinning drive_rate is clamped.
- Routing `routeTurn(caps, radius_cm, pivot)`: spin as before; arc or pivot → `kMove` cap: Forward; `kEncoders`: **Local**; else Unavailable. An arc is also UNAVAILABLE while `TELEM_FAST` shows `encoder_fault`.

### R8.2 Classes
```mermaid
classDiagram
  class ArcBand {
    +bool possible
    +uint8_t lo  %% speed %
    +uint8_t hi
  }
  class ArcLimits {
    <<functions>>
    +arcBand(uint16_t radius_cm) ArcBand
    +arcMinRadiusCm() uint16_t  %% 31 with the H1 model
    +arcRefusal(char* out, size_t cap, uint16_t radius_cm) size_t
  }
  class ArcController {
    +begin(MotionTelem t, int32_t delta_cdeg, uint16_t radius_cm, uint8_t speed, uint16_t cpm, uint32_t now)
    +step(MotionTelem t, uint32_t now) ArcStep
    +progressPct() uint8_t
    -RateLoop m_rate
    -int32_t m_delta, m_pos  %% 0.01°
    -counts / ms history  %% speed over 100 ms
  }
  class ArcStep {
    +int8_t v
    +int8_t w
    +bool done, stalled, blocked, timeout, diverged
  }
  class MotionService {
    +startArc(int fd, MotionTelem t, int32_t delta, uint16_t radius, uint8_t speed, uint16_t cpm, int32_t id, uint32_t now)
    +startPivot(int fd, uint16_t yaw, int32_t delta, uint8_t speed, int32_t id, uint32_t now)
    +driveRate(fd, v, rate, now)  %% v = 0: |rate| < 65 °/s -> 65, limited
    +limited() bool
    -stepArc() / stepPivot()
  }
  class PrimKind {
    <<enum>>
    kNone, kTurn, kRate, kMove, kArc, kPivot
  }
  ArcLimits ..> ArcBand
  MotionService --> ArcController
  MotionService --> TurnController : spin + pivot
  ArcController --> RateLoop
  ArcController ..> ArcStep
```
- Constants (`motion_config.h`, spec H1): `kTrackWidthCm 19`, `kTrackSpeedOffsetCmS 15.5`, `kTrackSpeedSlopeCmS 0.18`, `kTrackVMinCmS 17.7`, `kTrackVMaxCmS 33.5`, `kSpinMinDdps 650`, `kArcSpeedWindowMs 100`, `kArcStallMs 1500`, `kArcTimeoutCmPerS 5`, `kArcTimeoutBaseMs 3000`.
- `PrimitiveView` gains `bool limited`; `jsonNackMessage(out, cap, id, BridgeReason, message)` (message JSON-escaped).

### R8.3 Behaviour
- **Band:** k = B / 2R; lo = ⌈p(v_min / (1 − k))⌉, hi = ⌊p(v_max / (1 + k))⌋, p(v) = (v − 15.5) / 0.18; lo ≥ 12; possible = R > B/2 ∧ lo ≤ hi.
- **Arc step** (every TELEM_FAST): heading turned (unwrapped, 0.01°); measured centre speed v = Δ(mean counts) over the last ≥ 100 ms ÷ counts_per_cm; target ω = dir · 573 · v / R (0.1 °/s); w = RateLoop(ω, gyro rate, dt) with **`setFeedForward(kArcFfPctPerDps = 1.15)`** (measured: 0.85 °/s per % in an arc; the spin keeps 0.45); out v = speed, w.
  - done: heading still to go ≤ |rate| × 80 ms (`kLatencyDdpsToCdeg`).
  - stalled: < 1 cm of counts **and** < 2° of heading for 1.5 s; with the ultrasonic < 25 cm → blocked; the blocked flag for 2 s → blocked (as MOVE).
  - timeout: R · |θ| (rad) / 5 cm/s + 3 s. diverged: |w| ≥ 95 with the gyro > 5 °/s the wrong way for 0.5 s.
  - Uno `stall` / `encoder_fault` events end an arc as they end a move (`MotionLink::onEvent`, kinds kMove and kArc).
- **Pivot:** `TurnController::begin(yaw, delta, max(speed / 2, 12))`; each step **v = w for a left pivot, v = −w for a right pivot** (for both signs of w: a correction back past the target reverses the outside track and never swings round the other track — floor 2026-10-18, review M5; was v = |w|) (so L = v − w and R = v + w give the inside track 0, the outside 2|w| ≤ speed, or 24 % at the minimum); ends as the spin.
- **drive_rate clamp:** in `driveRate`, v = 0 ∧ 0 < |rate| < 650 → rate = ±650, `limited` = true; else false.

```mermaid
stateDiagram-v2
  [*] --> Refused : arc outside its band / R < 31 cm (nack with message)
  [*] --> Arc : turn + radius_cm in band
  Arc --> Arc : TELEM_FAST: v_meas -> ω = v/R -> rate loop -> DRIVE v, w
  Arc --> Done : heading to go <= rate x 80 ms
  Arc --> Ended : stalled / blocked / timeout / diverged / Uno stall / encoder_fault / cancel / stop / not_owner / link
  Done --> [*] : DRIVE 0/0 + STOP, primitive_done ok
  Ended --> [*] : STOP (while owner), primitive_done reason
```

### R8.4 Sequence (arc)
```mermaid
sequenceDiagram
  participant C as turn.py / phone
  participant L as LinkTask
  participant S as MotionService / ArcController
  participant U as Uno
  C->>L: {"t":"turn","by":90,"radius_cm":60,"speed":40,"id":3}
  L->>L: routeTurn Local, arcBand(60) = 31..74 ok, onDrive = Send
  L->>S: startArc(fd, telem, 9000, 60, 40, cpm, 3)
  L-->>C: ack 3
  loop TELEM_FAST 50 Hz
    U->>L: yaw, rate, enc
    L->>S: onTelemetry
    S-->>L: DRIVE v 40, w (rate loop toward v_meas / R)
    L->>U: DRIVE src AUTO
  end
  S-->>L: done
  L->>U: STOP
  L-->>C: primitive_done prim turn ok
```

### R8.5 Tool `tools/smoke/turn.py`
`turn.py DEG [--radius R | --pivot] [--speed P] [--host H]`: debug on (50 Hz), sends `turn`, waits for `primitive_done` (or prints the nack message), integrates the path from the `td` stream (mean counts → cm, yaw → direction) and prints the end heading change and the end position (forward x, left y in cm) next to the geometric arc point (R·sin θ, R·(1 − cos θ)). Pure helper `integrate(samples, counts_per_cm) -> (x, y)` unit-tested.

### R8.6 Tests (host)
- `test_arc` (new): band for R 31 / 40 / 49 / 60 / 100 / 150 against the spec H3 table, R 30 impossible, `arcMinRadiusCm` 31, refusal strings; ArcController against a plant (counts from v, yaw rate from w with lag): left / right arcs end within 2° of the target heading, ω tracks v / R, stalled / blocked / timeout / diverged ends, progress.
- `test_motion`: pivot output (inside track 0, outside ≤ speed), startArc / startPivot in the service and the link, Uno stall ends an arc but not a pivot, drive_rate clamp (50 → 650, −50 → −650, 0 → 0, v ≠ 0 untouched) and `limited()`, router with pivot.
- `test_ws_codec`: `pivot` field, pivot + radius invalid. `test_ws_json`: `tf.primitive.limited`, `jsonNackMessage`.

---

## Revision 9 — WiFi modes + `/settings` page (spec 02 Part I, design-notes §72)

### R9.0 Scope
Bridge only. WiFi: ≤ 3 saved networks in NVS (seeded from `secrets.h`), strongest-visible join, own-AP fallback (10 s) and a **forced AP** by double press or the page; every change from a client waits for a **button confirmation** (30 s). New WebSocket commands, Uno settings via the existing SETTING frames, a new `/settings` page. Spin / move / arcs unchanged.

### R9.1 Threads
- **Link task** (core 1): all WebSocket traffic (`wsSend` is link-task only), the Uno link, the button logic (`ButtonRouter`) and the confirmation gate (`ConfirmGate`).
- **Arduino loop** (`WifiService`, core 1 loop): the WiFi radio (`WiFi.*`, scans), NVS of the WiFi store.
- Between them two FreeRTOS queues: **`WifiRequest`** (link → loop: status, scan, apply save / forget / mode / ap password) and **`WifiResult`** (loop → link: status snapshot, scan list, applied / failed) — the link task turns results into JSON for the asking client.

### R9.2 Classes
```mermaid
classDiagram
  class WifiStore {
    <<core, pure>>
    +kSlots = 3
    +seed(ssid, pass, ap_pass)
    +save(int slot, ssid, pass) Result  %% slot -1 = first free
    +forget(int slot)  %% -1 = all
    +setApPassword(pass) Result
    +names(out) / count()
    +pickStrongest(ScanEntry*, n) int  %% slot or -1
    +encode(uint8_t* out) size_t / decode(in, n) bool
  }
  class WifiPolicy {
    <<core>>
    +begin(now) / step(now, sta_connected, has_clients) WifiAction
    +forceAp(now) WifiAction  %% kStartAp, no retries
    +forceHome(now) WifiAction  %% as boot
    +mode() WifiMode  %% + kForcedAp
  }
  class ConfirmGate {
    <<core>>
    +kWindowMs = 30000
    +begin(int fd, PendingChange c, now)  %% replaces a waiting one
    +onPress(now) PendingChange*  %% applies
    +tick(now) bool  %% true = expired (once)
    +waiting() bool
  }
  class DoublePress {
    <<core>>
    +kGapMs = 1000
    +onPress(now) bool  %% true = second press within 1 s
  }
  class ButtonRouter {
    <<core>>
    +onPress(now) ButtonAction  %% kConfirm / kToggleWifi / kNone
  }
  class PendingChange {
    +Kind kind  %% WifiSave, WifiForget, WifiMode, ApPassword, CalibReset, Setting
    +int8_t slot
    +char ssid[33], pass[64]
    +uint8_t setting_id
    +int32_t value
  }
  class WifiService {
    <<net, Arduino loop>>
    +begin(now) / step(now, has_clients)
    +post(WifiRequest) / poll(WifiResult&)
    -WifiStore m_store
    -WifiPolicy m_policy
  }
  ButtonRouter --> ConfirmGate
  ButtonRouter --> DoublePress
  ConfirmGate --> PendingChange
  WifiService --> WifiStore
  WifiService --> WifiPolicy
```
- `WifiStore` blob in NVS `cq_wifi` / `store` (version byte, 3 × {ssid 33, pass 64}, ap_pass 64); passwords never leave the bridge (no JSON field, no log line).
- `BodyLink` gains `sendLed(mode, r, g, b, period_ms, now, seq)`, `sendSettingGet(id)`, `sendSettingSet(id, value)`, `sendSettingsSave()` (acked slots like SOUND) and a `kSettingValue` link event from `SETTING_VALUE`.

### R9.3 Behaviour
```mermaid
stateDiagram-v2
  [*] --> Connecting : boot / forceHome (scan, strongest saved)
  Connecting --> Station : joined
  Connecting --> FallbackAp : 10 s
  FallbackAp --> Station : saved network back, no clients (60 s retries)
  Station --> Connecting : lost
  Station --> ForcedAp : double press / confirmed wifi_mode ap
  FallbackAp --> ForcedAp : double press / confirmed wifi_mode ap
  ForcedAp --> Connecting : double press / confirmed wifi_mode home
```
- **Button:** EVENT `button_press` → `ButtonRouter::onPress`: a waiting confirmation → **kConfirm** (apply it); else `DoublePress` → second press ≤ 1 s → **kToggleWifi** (Station / Connecting / FallbackAp → ForcedAp; ForcedAp → Connecting). Toggling sends `SOUND` (jingle) + `LED` (blue home, white AP, 3 s).
- **Confirmation:** a change command → `ConfirmGate::begin` + `{"t":"confirm","what","secs":30}`; press → apply → `{"t":"confirmed","what"}` (+ result: `wifi_status`, `calib`, `setting`); `tick` expiry → `{"t":"confirm_expired","what"}` to that client; the client closing drops it.
- **Uno setting:** `setting` get → SETTING_GET → SETTING_VALUE → `{"t":"setting","id","value"}`; set (allowlist: 66 `track_balance`) → confirm → SETTING_SET → SETTINGS_SAVE → reply. Read allowlist: 66, 11 `obstacle_stop`, 12 `obstacle_slow`, `encoders_enabled`.
- **Restart:** `restart` → ack → the loop restarts after 0.5 s (refused BUSY while a primitive runs or OTA).
- **Page:** `web/settings.html` → `/settings` (pack_web, own budget); drive page menu gets a "Settings" link.

### R9.4 Sequence (add a network)
```mermaid
sequenceDiagram
  participant P as /settings page
  participant L as LinkTask (ConfirmGate)
  participant U as Uno
  participant W as WifiService (loop)
  P->>L: {"t":"wifi_save","ssid":"Office","password":"…"}
  L-->>P: {"t":"confirm","what":"wifi_save","secs":30}
  U->>L: EVENT button_press
  L->>W: WifiRequest save(slot, ssid, pass)
  W->>W: WifiStore.save + NVS
  W-->>L: WifiResult applied + status
  L-->>P: {"t":"confirmed","what":"wifi_save"} + wifi_status
```

### R9.5 Tests (host)
`test_wifi_store` (seed, save new / edit / full, forget one / all, password rules, encode / decode, corrupt blob → empty, pickStrongest), `test_confirm` (gate: confirm, expire once, replace; DoublePress gap; ButtonRouter: press with waiting = confirm, two presses = toggle, a confirming press never starts a double), `test_wifi_policy` (forced AP: no retries, home after toggle), codec + JSON (all new commands; **no password in any JSON**), the setting allowlist.

### R9.6 STOP hold (safety fix, design-notes §72, owner 2026-10-18)
A STOP from a device that is **not** the driver used to stop the tank for one frame only: `LinkOwner::onStop` kept the driver, whose next DRIVE (20 Hz while its stick is held) restarted the tank. Now:
- `LinkOwner::onStop(fd)` while driving: `m_stop_hold = (fd != driver)` — another device's STOP holds; the driver's own STOP (its page's STOP / stick release) clears a hold.
- `LinkOwner::onDrive(fd, now, out, moving)`: while held, the driver's **moving** frames (`v ≠ 0 ∨ w ≠ 0`) → `Decision::kNackStopped` → `nack STOPPED` (code 3011, once per stream); a 0/0 frame or a new primitive (`turn` / `move` / `drive_rate`, `moving = false`) clears the hold. The driver keeps control while held (its timer is refreshed) so a handback can never let it retake and drive.
- Drive page: `nack STOPPED` → the red centred banner "Stopped by another device - release the stick to drive again" (cleared by the page's own STOP / 0/0, as the stall banner).
- Tests (`test_link_owner`): held until the stick is released; the driver's own STOP never holds; a new primitive or the driver's STOP releases.

## Revision 10 — Bench TCP passthrough removed (owner 2026-10-18, design-notes §74)
Plan D (the bench tool) was retired without being executed, so its TCP 3333 passthrough (R2.7, R2.8, R2.11) was an unused, unauthenticated second way to the motors that skipped the motion service and the STOP hold. Removed.

### R10.1 What goes, what stays
| Removed | Stays |
|---|---|
| `net/TcpPassthrough` (TCP 3333 listener), `core/FrameAligner` + `AckSwallow`, `test_frame_aligner` | `core/FrameTx` — the single UART writer, urgent STOP slot (`test_frame_tx`) |
| `LinkState::kTcpPassthrough`, `Admit`, `LinkOwner::onTcpConnect / onTcpClose`, `Actions::kInjectStop` | `LinkOwner` web states, STOP from anyone in every state, STOP hold (R9.6), IR beats all, 5 s handback |
| `BodyLink::injectStop`, `pendingStopSeq`, `stopPending` (STOP has one path: `sendStop`, own seq, resent until the ACK) | `BodyLink` master / idle switch: no web client → the bridge stays silent → Uno link-loss stop |
| `board::kTcpPort`, mDNS `_cqbridge._tcp`, `/info` `clients.tcp`, `tcp_refused`, `last_refusal`, `ports.bench_tcp`, status `tcp_*` | `/info` `clients.ws`, `clients.stream`, `ota_allowed` |
| `bridge_echo.py tcp` / `tcp-busy`, the bench half of `ws-owner` | `bridge_echo.py` `WsClient` (used by `move.py`, `td_record.py`), new `no-tcp` check |

### R10.2 Classes (after)
```mermaid
classDiagram
  class LinkOwner {
    -LinkState m_state
    -int m_driver
    -bool m_stop_hold
    -uint8 m_ws
    -bool m_synced
    -bool m_ir
    +onWsOpen(fd) Actions
    +onWsClose(fd) Actions
    +onDrive(fd, now, out, moving) Decision
    +keepDriving(fd, now) Decision
    +onCamera(fd) Decision
    +onStop(fd) Actions
    +onRelease(fd) Actions
    +onSynced(bool) Actions
    +onUnoOwner(Owner) Actions
    +tick(now) Actions
    +otaAllowed() bool
  }
  class Actions {
    kStartMaster
    kStopMaster
    kSendStop
    kHintNone
    kHintHuman
    kOwnerChanged
  }
  class BodyLink {
    +startMaster(now)
    +stopMaster()
    +sendStop(now) uint8
    +onUartBytes(bytes, n, now)
    +step(now)
  }
  class FrameTx {
    +push(chunk) bool
    +pushUrgent(frame)
    +clear()
  }
  class LinkTask {
    -LinkOwner g_owner
    -BodyLink g_link
    -FrameTx g_tx
    +apply(Actions, now)
  }
  LinkTask --> LinkOwner : decisions
  LinkTask --> BodyLink : executes Actions
  BodyLink --> FrameTx : frames (STOP via urgent slot)
  LinkOwner ..> Actions : returns
```

### R10.3 Link states (after)
```mermaid
stateDiagram-v2
  [*] --> Idle
  Idle --> WebHandshake : first WebSocket opens / StartMaster
  WebHandshake --> WebReady : Uno synced
  WebReady --> WebDriving : first drive (owner)
  WebDriving --> WebReady : release / 5 s without drive / driver closes (SendStop)
  WebReady --> WebHandshake : Uno sync lost
  WebDriving --> WebHandshake : Uno sync lost (driver dropped)
  WebHandshake --> Idle : last WebSocket closes (SendStop + StopMaster)
  WebReady --> Idle : last WebSocket closes
  WebDriving --> Idle : last WebSocket closes
  note right of WebDriving : STOP from anyone in every state;\nfrom a non-driver it holds (R9.6)
```

### R10.4 OTA start
Always `BodyLink::sendStop` (resent until the ACK), then `stopMaster` — the old bench branch (clear the queue, close the bench, inject a STOP) is gone.

### R10.5 Tests
Native suite 228/228: the 16 bench-only tests were removed (`test_frame_aligner` 9, `test_link_owner` 6, `test_body_link` 1); `test_motion` "after release ends without frames" keeps its check without the bench connect. Tank: `bridge_echo.py no-tcp` → `port 3333 closed`; drive page, STOP and a STOP from a second device on the stand.

## Revision 11 — Hidden pages hold no link (design-notes §77, 2026-10-18)
A browser slows repeating timers in a hidden tab (Chrome: once a minute), so an open drive page's 1 s ping stopped, the bridge reaped it after 3 s, and its one-shot reconnect timer brought it straight back — every ~4 s the Uno synced (white + "ready" sound) and lost the link (blue).
- `basic_drive.html`: `connect()` returns while `document.hidden` (or while a socket is open / opening). `visibilitychange` → hidden: `releaseAll()`, `stop`, `stopVideo()` (MJPEG `src` removed, retry timer cleared), `ws.close()` (the STOP is queued before the close frame); visible: `retryMs = 1000`, `connect()`, `startVideo()`.
- `settings.html`: the same guard in `connect()`; hidden → `ws.close()`, visible → `connect()`.
- Unchanged: the bridge's 3 s silence reap and the Uno's link-loss stop stay the safety net for pages that vanish without an event.
- **Amended 2026-11-04 (design-notes §201): the hide / close STOP only when this page might be driving.** `hideStop()` (on `visibilitychange` → hidden and on `pagehide`) sends `stop` unless someone else clearly drives: the owner (welcome / `ts` / `control_changed`) is set, is not `human` with `owner_client === you`, and this page holds no control and has no drive timer. Unknown owner (nothing heard yet) or no owner → `stop` as before. A page that only watches no longer ends another device's program or skill when it is minimised or closed. The red STOP button still stops everything from any device (§72); the link-loss stop of the driving page is unchanged.
- Test: page test with a stand-in WebSocket — hide → `stop`, `close`, no reconnect for 6 s, no video `src`; show → `open /ws`, `hello`.

```mermaid
stateDiagram-v2
  [*] --> Connected : page shown
  Connected --> Hidden : visibilitychange hidden / STOP, close socket + video
  Hidden --> Connected : visibilitychange visible / connect, start video
  Connected --> Reconnecting : socket closed or silent 4 s
  Reconnecting --> Connected : connect (only while shown)
  Reconnecting --> Hidden : page hidden (no reconnect)
```

## Revision 12 — Camera back on with a gentle clock edge (owner 2026-10-18, design-notes §76)
Supersedes R4.15 ("camera off") and explains R4.14: the camera clock (XCLK, GPIO15, 10 MHz square wave from LEDC) switched with sharp edges at the driver's default **drive strength 2**; on this board those edges couple into the WiFi antenna (83–100 % ping loss with the camera on, 16–54 % with only the clock and no camera). At **drive 0** (weakest) the camera streams at 20–25 fps with 0 % loss (bench tests, design-notes §76).
- `cameraBegin()`: right after `esp_camera_init` — on success **and** on failure (a failed init can leave the clock running) — `gpio_set_drive_capability(board::kCamXclk, GPIO_DRIVE_CAP_0)` (`board::kCamXclkDrive`), read back and logged.
- `board::kCameraEnabled = true`; XCLK stays 10 MHz (R4.14).
- The staged start stays (camera after the station is up, design-notes §38).
- Safety unchanged: driving never depends on video; if the camera ever disturbs the WiFi again, the deadman / link-loss stops still stop the tank.

```mermaid
sequenceDiagram
  participant M as main loop
  participant C as CameraService
  participant D as esp32-camera
  participant G as GPIO15 (XCLK)
  M->>C: cameraBegin() (WiFi up or 10 s)
  C->>D: esp_camera_init(config)
  D->>G: LEDC 10 MHz, drive 2 (driver default)
  C->>G: gpio_set_drive_capability(DRIVE_CAP_0)
  C->>C: log "xclk drive 0"
```
Tank check: 3 boots — pings + drive page with video; a short stand drive with video on (drive, release, STOP).

## Revision 13 — The tank app (Plan O; UX `docs/design/bridge-ux.md`, design-notes §80, §85, §89–§91) — APPROVED (owner, 2026-10-19) — BUILT (see R13.7)
Builds the designed app except Logo and AI: the ☰ menu on Drive, `/settings` in four tabs (WiFi · Tank · Tune · Log) with the new cards, and the bridge pieces behind them. Facts from the code (2026-10-19) that shape it are listed in design-notes §90.

### R13.1 Pages

> **Retired by R27 (design-notes §200, Plan Z2b-1 Task 12):** the Settings "AI address" (`app_set ai_url`, the `tank` reply's `ai_url`, NVS `cq_app/ai`) is gone - the menu's AI item opens the tank's own `/ai` page, which learns the engine's address from `ai_at`. The saved key is removed once at boot (`net::appForgetAiUrl`).
- **Drive (`basic_drive.html`):** the ⚙ SET chip becomes **☰ MENU**; a sheet with **LOGO** (greyed, "coming soon" until Plan N4), **SETTINGS**, **AI** (greyed "not set up" until an address is saved; when set, opens it in a new tab), **HELP**. STOP stays above the dimmed screen. **Camera chip** (design-notes §94): size · fps from `tank` (asked every 2 s while visible), amber below 8 fps; its **CAMERA** sheet sends `camera_set` (size, fps_cap) and links to Settings → Tank → Camera.
- **Settings (`settings.html`, budget raised 24 → 36 KB gzipped):** four tabs; the tab is remembered in the URL hash (`/settings#tune`).
  - **WiFi** — unchanged.
  - **Tank** — 01 Bridge, 02 Uno body (battery bar, encoders), **03 Live sensors** (distance ahead, heading, turn rate from `tf`; encoder counts and track speed from `td` at 10 Hz while the tab is open; *tilted / lifted* alarms from `ts` — no tilt angles or temperature on the Uno Lite, design-notes §92), **04 Self-test** (last result per check: motion sensor, distance sensor, battery, settings; *locked* when a critical check failed; **RUN THE CHECKS AGAIN** → `selftest` command → CALIBRATE `SELF_TEST`, tank standing still), **05 Camera** (live picture while the Tank tab is open — design-notes §93; viewers n / 2, frame rate and data rate now; picture size QVGA / VGA / SVGA / HD, quality 10–40, frame-rate limit max / 15 / 10 / 5, brightness and contrast −2…+2, low-light mode (night mode + 32× gain ceiling + exposure +1, design-notes §96), flip, mirror, reset to defaults — saved on the bridge), **06 Child play** (read-only now: shows the current envelope from `ts`; the checklist and *turn on* come with the child-play safety design), 07 Safety (read only), 08 Track model, 09 Maintenance (+ the AI address field).
  - **Tune** — **01 Live graphs** (track speed L/R in cm/s from `td` encoder deltas × counts-per-metre, heading from `tf`, balance = right/left speed ratio in ‰; last 60 s; HOLD; CSV), 02 Distance (moved from Tank: counts per metre, roll-on, resets), 03 Straight driving (moved: track-balance stepper), **04 Calibration wizard** (distance step: DRIVE 1 m + STOP → measured cm → new counts per metre shown → SAVE confirmed by the tank's button; the balance step uses the stepper; roll-on is learned).
  - **Log** — filters ALL / STOPS / WIFI / SYSTEM, newest first, CSV; polls while the tab is open.

### R13.2 Bridge pieces
| Piece | Where | What |
|---|---|---|
| `EventLog` | `core/event_log.h/.cpp` (pure, host-tested) | ring of **200** `LogEntry {seq, t_ms (bridge uptime), uno_ms, kind, a, b, client[12]}`; `add()`, `since(seq, out[], max)`; cleared on restart |
| log sources | `net/link_task.cpp` | every Uno EVENT the Lite sends (incl. today's dropped ones: SELFTEST, IMU_FAULT, US_FAULT, ENVELOPE_CHANGED, SETTINGS_SAVED/RESET, REJECTED), primitive ends other than *done*, STOP hold (*stopped by another device*, with both client names), client silent / closed while driving (*link lost*), body online / offline, WiFi mode changes (posted by `WifiManager` through its result queue), restart asked, OTA start, the ESP32 boot reason (first entry) |
| `SelfTestRecord` | `core/body_link` | keeps the last EVENT SELFTEST (mask, locked, `uno_ms`) and `hw` from TELEM_SLOW |
| `CameraSettings` | `net/camera_service` + NVS `cq_cam` | `{size: QVGA/VGA/SVGA/HD, quality 10–40, fps_cap 0/15/10/5, brightness −2…2, contrast −2…2, low_light, vflip, hmirror}`; applied at run time with the sensor's setters (on the camera's own task, through a queue); the stream server honours `fps_cap` and counts frames / bytes for the page; defaults = today's constants |
| self-test request | `core/body_link` `sendCalibrate(script)` | `{"t":"selftest","id"}` → CALIBRATE `SELF_TEST` (acked); BUSY while driving; the result arrives as EVENT SELFTEST → `SelfTestRecord` + log |
| `AppSettings` | NVS `cq_app` | `ai_url` (≤ 96 chars, `http://…` only) |
| calibration save | `link_task` `handleCalib` | a `calib` **set** from any client now waits for the tank's button (`ConfirmGate`, like Plan M changes) — also for `tools/smoke/move.py` (owner: yes) |

### R13.3 WebSocket additions
| Client → bridge | Reply |
|---|---|
| `{"t":"tank"}` | `{"t":"tank","selftest":{"seen":bool,"mask":n,"locked":bool,"age_s":n},"hw":{"encoders","imu","us"},"camera":{"size","quality","vflip","hmirror","viewers"},"ai_url":"…"}` |
| `{"t":"log","since":n,"id"?}` | `{"t":"log","entries":[{"seq","age_s","kind","a","b","client"}…],"last":n}` — at most 25 per reply; the page asks again until it has them all |
| `{"t":"camera_set","size"?,"quality"?,"fps_cap"?,"brightness"?,"contrast"?,"low_light"?,"vflip"?,"hmirror"?,"reset"?,"id"}` | `ack` / `nack INVALID_COMMAND`; then `tank` to the sender (with `fps` and `kbps` measured) |
| `{"t":"selftest","id"}` | `ack` / `nack BUSY` (driving) / `BODY_OFFLINE`; the result later in `tank.selftest` and the log |
| `{"t":"app_set","ai_url":"…","id"}` | `ack` / `nack INVALID_COMMAND` (bad URL) |

### R13.4 Classes
```mermaid
classDiagram
  class EventLog {
    +static kCap = 200
    +add(kind, a, b, client, uno_ms, now_ms) uint32
    +since(seq, LogEntry* out, max) uint8
    +last() uint32
  }
  class LogEntry {
    uint32 seq
    uint32 t_ms
    uint32 uno_ms
    LogKind kind
    int32 a
    int32 b
    char client[12]
  }
  class SelfTestRecord {
    bool seen
    uint8 mask
    bool locked
    uint32 at_ms
  }
  class CameraSettings {
    uint8 size
    uint8 quality
    uint8 fps_cap
    int8 brightness
    int8 contrast
    bool low_light
    bool vflip
    bool hmirror
    +load() / save()
    +applyTo(sensor_t*)
  }
  class AppSettings {
    char ai_url[97]
    +appAiUrlLoad() / appAiUrlSave()
  }
  class WsCodec {
    +appUrlValid(url) bool
  }
  EventLog --> LogEntry
  LinkTask --> EventLog : add()
  LinkTask --> SelfTestRecord
  LinkTask ..> CameraSettings : camera_set (queue)
  LinkTask ..> AppSettings : app_set
```

### R13.5 Sequences
```mermaid
sequenceDiagram
  participant P as /settings (Log tab)
  participant L as link task
  participant E as EventLog
  P->>L: {"t":"log","since":0}
  L->>E: since(0, 25)
  L-->>P: {"t":"log","entries":[…25],"last":57}
  P->>L: {"t":"log","since":25}
  L-->>P: {"t":"log","entries":[…25],"last":57}
  loop every 2 s while the tab is open
    P->>L: {"t":"log","since":57}
    L-->>P: {"t":"log","entries":[],"last":57}
  end
```
```mermaid
sequenceDiagram
  participant P as /settings (Tune wizard)
  participant L as link task
  participant U as Uno
  P->>L: {"t":"debug","on":true,"hz":10}
  P->>L: {"t":"move","dist_cm":100,"speed":40,"id":1}
  L->>U: DRIVE src AUTO (motion service)
  L-->>P: ack 1 · td (encoder counts) · ev primitive_done
  P->>P: measured cm → counts per metre = counts × 100 / cm
  P->>L: {"t":"calib","counts_per_m":7295,"id":2}
  L-->>P: {"t":"confirm","what":"calib","secs":30}
  U->>L: EVENT button_press
  L-->>P: {"t":"confirmed","what":"calib"} · calib
```

### R13.6 Tests
Host: `test_event_log` (ring wrap at 200, `since` paging, seq gaps after wrap, client name truncation), `test_ws_codec` / `test_ws_json` (tank, log, camera_set, app_set — URL validation, size / quality ranges), `test_body_link` (SelfTestRecord from EVENT SELFTEST). Page tests with a stand-in WebSocket: menu, tabs + hash, live sensors from fake `tf`/`td`/`ts`, graphs, the wizard flow, log paging. Tank: menu links, camera settings change the stream, log shows a STOP from another device and a WiFi switch, wizard on the floor.

### R13.7 As built (design-notes §93–§97, 2026-10-19)
Differences found on the stand checks and in the firmware review; the code is authoritative where these differ from R13.1–R13.6.
- **Big replies:** `wsSend` keeps a 384-byte queue for ordinary messages; `tank` and `log` replies (up to `kWsBigMax` = 3584 B) go through their own 2-slot queue in `net/http_server.cpp` (before this they were dropped silently). `jsonLog` always closes the reply and adds whole entries oldest first, stopping at the first that does not fit (no holes).
- **`tank` reply** carries the full camera block: `size, quality, fps_cap, brightness, contrast, low_light, vflip, hmirror, viewers, fps, kbps` (`fps` counts the frames of all viewers; the pages divide by `viewers`).
- **`SelfTestRecord`** is `{seen, mask (failed checks), locked, at_ms (bridge time)}`; the reply sends `age_s`.
- **`CamSettings`** (net/camera_service) is `{size, quality, fps_cap, brightness, contrast, low_light, vflip, hmirror}`; `low_light` = night mode + 32× gain ceiling + exposure +1 (§96); `vflip` defaults on for the OV3660.
- **AI address:** the validation `appUrlValid()` lives in `core/ws_codec` (parse time, also refuses a too-long address); `net/app_settings` only loads and saves (NVS `cq_app` "ai").
- **Log sources:** every Uno EVENT except `button_press` and `unblocked` (too frequent to be useful).
- **Confirmation gate:** a change from another device while one waits for the tank's button is refused `BUSY` (`ConfirmGate::busyFor`).
- **Pages:** live camera picture in the Settings camera card (§93); camera chip + sheet on the Drive page (§94).
- **Link:** one master, always on (R14, §95).

## Revision 14 — One master, always on (design-notes §95) — APPROVED (owner, 2026-10-19)
Replaces the Idle part of **R2.7** (the bench tool and TCP 3333 are retired, §74). The ESP32 bridge is the only master of the Uno link and holds it from boot; WebSocket clients never change the link.

**LinkOwner rules**
- `begin()` (called once when the link task starts) → state `WebHandshake`, action `StartMaster` (HELLO_REQ, then HEARTBEAT every 100 ms).
- `onWsOpen(fd)` only counts the client.
- `onWsClose(fd)` — the driver → `dropDriver(true)` (STOP + hint none + owner changed); anyone else → nothing. The last client leaving does **not** stop the master.
- `onSynced(false)` (Uno silent / restarted) → driver dropped, back to `WebHandshake` (the bridge re-handshakes, as before).
- OTA unchanged: `link_task` stops the master itself (`g_link.stopMaster()`); the bridge restarts after the update and `begin()` runs again.
- `Idle` stays only as the state before `begin()`.

```mermaid
classDiagram
  class LinkOwner {
    +begin() Actions
    +onWsOpen(fd) Actions
    +onWsClose(fd) Actions
    +onDrive(fd, now, out, moving) Decision
    +onSynced(synced) Actions
    +tick(now) Actions
    -m_state LinkState
    -m_driver int
    -m_ws uint8
  }
  class BodyLink {
    +startMaster(now)
    +stopMaster()
    +synced() bool
  }
  LinkTask --> LinkOwner : begin() at start
  LinkTask --> BodyLink : StartMaster / StopMaster (OTA only)
```

```mermaid
stateDiagram-v2
  [*] --> Idle
  Idle --> WebHandshake : begin() at boot (StartMaster)
  WebHandshake --> WebReady : Uno synced
  WebReady --> WebDriving : first drive from a phone
  WebDriving --> WebReady : release / 5 s handback / driver's phone closed (STOP)
  WebReady --> WebHandshake : Uno lost
  WebDriving --> WebHandshake : Uno lost (driver dropped)
  note right of WebReady : phones connecting or leaving never change the link
```

**Tests** (`test_link_owner`): `begin()` starts the master once; a client opening starts nothing; the last client closing keeps the master and sends no STOP when nobody drove; the driver's phone closing sends STOP and keeps the master; drive before sync → BODY_OFFLINE (unchanged). Tank check: double press with and without a phone connected → jingle + blink both times; a page connecting / leaving adds no *link lost* rows to the Log.


## Revision 15 — Bridge structure: controllers and ports (design-notes §97, §98) — APPROVED (owner, 2026-10-19; incl. R15.5 queueing, R15.10 limits, 3 s watchdog)
`net/link_task.cpp` (1176 lines, 34 globals, 53 functions) held the composition root, all application logic and the I/O glue; none of its rules were host-tested. This revision moves the logic into **application controllers** (`app/`) that reach the outside only through **ports** (`ports/`), keeps the pure **deciders** in `core/` (owner's choice "A with B"), and leaves `link_task.cpp` as the root and loop. **Behaviour is unchanged** — no Uno, protocol-byte, WebSocket-JSON or page change — except the one noted in R15.5.

### R15.1 Rules (also in `docs/standards/coding-standards.md` §3)
- `net/link_task.cpp` is the link task's **composition root and loop only**: static objects, wiring, the UART pump, the command queue, ticking the controllers. No handler logic.
- **Every new behaviour names its controller in the LLD** before it is planned; a plan that adds logic to `link_task.cpp` is refused at design time.
- Controllers depend on ports (headers; real versions in `net/`, fakes in `test/support`, chosen at **link time** — no `virtual`, standard §1.1) and on `core/` deciders; never on Arduino / ESP-IDF headers.
- A pre-commit **size check** (R15.10) enforces the standard's sizes.

### R15.2 Layers and files
```
net/link_task.cpp   composition root + loop (~200 lines)
app/                command_router · uno_channel · drive_controller · motion_controller · settings_controller ·
                    tank_app_controller · uno_event_router · telemetry_publisher      (host-tested)
ports/              client_out.h · motion_store.h · wifi_control.h · camera_control.h · system_control.h
core/               deciders as today: BodyLink, LinkOwner, MotionLink, ConfirmGate, ButtonRouter, AckedOps, EventLog,
                    WsClients, StopBarrier, RollLearner, ws_codec (by table), ws_json (split by page)
net/                port implementations (http_server, motion_store, app_settings, wifi_manager, camera_service, …)
test/support/       fake ports that record every call
```

### R15.3 Ports (1–5 functions each)

> `AppStore` (`loadAiUrl` / `saveAiUrl`) retired by R27 (design-notes §200).
| Port | Functions | Real version |
|---|---|---|
| `ClientOut` | `sendTo(fd, json, len)`, `broadcast(json, len)`, `close(fd)` | `net/http_server` (`wsSend`, `wsClose`) |
| `MotionStore` | `loadCpm()`, `saveCpm(v)`, `loadRoll()`, `saveRoll(v)`; later also coast (R18.2), gyro scale (R19), the game cap (R34), `logo_lib` (R37.1) - 12 functions, over §1.1's 5: to split into motion / game / developer stores when next touched (review 2026-12-24) | `net/motion_store` |
| `AppStore` | `loadAiUrl(out, cap)`, `saveAiUrl(url)` | `net/app_settings` |
| `WifiControl` | `post(request)`, `poll(result)`, `snapshot(out)` | `net/wifi_manager` |
| `CameraControl` | `post(settings)`, `settings()`, `defaults()`, `stats(now)`, `viewers()` | `net/camera_service`, `net/stream_server` |
| `SystemControl` | `restart()`, `resetReason()` | ESP-IDF |
The UART stays in `BodyLink`/`FrameTx` (already pure, fed by the loop). Time is passed as `now`.

### R15.4 Controllers
| Controller | Responsibility | Owns |
|---|---|---|
| `CommandRouter` | one table `WsCmdKind → handler`; admission (rate limit, STOP barrier) before the handler | — |
| `UnoChannel` | every frame to the Uno that waits for an answer; one queue of requests; STOP keeps BodyLink's urgent slot | `BodyLink`, `FrameTx`, `AckedOps` (grown to all requests), stop waiters |
| `DriveController` | drive, STOP (+ hold, log), release, camera stick / home, silent-client reaping, owner actions | `LinkOwner`, `StopBarrier` |
| `MotionController` | turn, drive_rate, move, cancel, primitive ends, roll-on learning, counts per metre | `MotionLink`, `RollLearner`, cpm, roll |
| `SettingsController` | WiFi commands, calib / setting, confirmations, the tank's button, feedback, restart | `ConfirmGate`, `ButtonRouter` |
| `TankAppController` | tank, log, camera_set, selftest, app_set | AI address |
| `UnoEventRouter` | Uno events and link changes → the right controller + the Log | — |
| `TelemetryPublisher` | ts / tf / td / tds broadcasts, status for `/info` | sequence counters |
Shared domain objects handed in by the root: `EventLog`, `WsClients`.

```mermaid
classDiagram
  class LinkTaskRoot {
    +loop() 2 ms tick
  }
  class CommandRouter {
    +dispatch(cmd, now)
  }
  class UnoChannel {
    +request(UnoRequest) bool
    +stop(fd, id, now)
    +onLinkEvent(ev)
    +tick(now)
  }
  class DriveController {
    +onDrive() onStop() onRelease()
    +onCamJoy() onCamHome()
    +onClientClosed(fd) tick(now)
  }
  class MotionController {
    +onTurn() onMove() onDriveRate() onCancel()
    +onTelemetry(now)
  }
  class SettingsController {
    +onSettingsCommand() onButtonPress()
    +tick(now)
  }
  class TankAppController {
    +onTank() onLog() onCameraSet() onSelfTest() onAppSet()
  }
  class UnoEventRouter {
    +route(LinkEvent)
  }
  class TelemetryPublisher {
    +tick(now)
  }
  class ClientOut {
    <<port>>
  }
  LinkTaskRoot --> CommandRouter
  LinkTaskRoot --> UnoEventRouter
  LinkTaskRoot --> TelemetryPublisher
  CommandRouter --> DriveController
  CommandRouter --> MotionController
  CommandRouter --> SettingsController
  CommandRouter --> TankAppController
  DriveController --> UnoChannel
  MotionController --> UnoChannel
  SettingsController --> UnoChannel
  TankAppController --> UnoChannel
  UnoEventRouter --> UnoChannel
  DriveController ..> LinkOwner
  MotionController ..> MotionLink
  SettingsController ..> ConfirmGate
  DriveController ..> ClientOut
  TankAppController ..> ClientOut
```

### R15.5 UnoChannel — one owner of the answer slot
Today three things guard BodyLink's single acked slot (`m_cam_pending`, the camera waiter, the `AckedOps` queue) with two timeouts and ACKs routed in two places. `UnoChannel` owns it alone:
- every acked frame (cam_home, cam_lock, sound, audio_mode, LED, setting get / set / save, calibrate) is an `UnoRequest {kind, payload, fd, id}` in **one FIFO of 8**; one in flight; **one timeout** (BodyLink's 200 ms); the answer goes to `fd` (ack / nack) when `fd ≥ 0`, feedback requests have `fd = -1`.
- STOP is not a request: it keeps BodyLink's urgent slot, resent until the Uno's ACK; stop waiters are answered from `onLinkEvent(kStopResult)`.
- link lost / OTA → every queued request answered (`BODY_OFFLINE` / `BUSY`) and dropped.
- **The one behaviour change:** a drive-page sound / audio / camera-lock / camera-home that arrives while another request is in flight **waits in the queue** instead of being refused `BUSY`; `BUSY` only when the queue is full.

```mermaid
sequenceDiagram
  participant P as phone (drive page)
  participant R as CommandRouter
  participant D as DriveController
  participant C as UnoChannel
  participant B as BodyLink
  participant U as Uno
  P->>R: {"t":"stop","id":7}
  R->>D: onStop(fd, 7) (never rate limited, STOP barrier set)
  D->>D: LinkOwner.onStop → hold if not the driver · log stop_hold
  D->>C: stop(fd, 7, now)
  C->>B: sendStop (urgent slot, queued motion purged)
  B->>U: STOP (resent until ACK)
  D->>MotionController: end primitive (MotionEvent::kStop)
  U-->>B: ACK
  B-->>C: LinkEvent kStopResult
  C-->>P: {"t":"ack","id":7}
```
```mermaid
sequenceDiagram
  participant S as SettingsController
  participant P as phone
  participant C as UnoChannel
  participant U as Uno
  S->>C: request(sound jingle, fd -1) · request(LED blink, fd -1)
  P->>C: request(cam_home, fd 3, id 9)
  C->>U: SOUND (in flight)
  U-->>C: ACK → next
  C->>U: LED
  U-->>C: ACK → next
  C->>U: CAM_HOME
  U-->>C: ACK
  C-->>P: {"t":"ack","id":9}
```

### R15.6 Command parsing by table (`core/ws_codec`)
One table entry per command: `{name, WsCmdKind, field reader, completeness check}` (marked `VARIANT POINT`); each command parses into its own small struct inside a tagged `WsCommand` instead of one struct holding every field. Adding a command = one table row + its reader + its handler row in `CommandRouter`. The 35 parser tests stay unchanged and must pass.

### R15.7 `ws_json` by page, generated names
`ws_json.cpp` (500 lines, 24 builders) becomes `ws_json_drive`, `ws_json_motion`, `ws_json_settings`, `ws_json_tank` + a small shared `ws_json_util` (fmt, escape). The protocol generator also writes `name(EventKind)`, `name(Owner)`, `name(AckStatus)` for C++ (and Python); `ws_json` uses them — no hand-copied name lists.

### R15.8 Task watchdog
The link task and the Arduino loop task subscribe to the ESP-IDF task watchdog and feed it every tick / loop; **3 s** without a feed → restart. Camera and stream tasks are not subscribed; core 0's idle-task check stays on (owner, design-notes §99 - it was on before Plan P). The loop leaves the watchdog when an OTA upload starts. Safety does not depend on it (a stuck bridge already stops the tank through the Uno's link-loss stop); it brings the bridge back by itself.

### R15.9 What does not change
Uno firmware; protocol bytes; WebSocket JSON (except R15.5's queueing); the pages; `tools/smoke`; the STOP urgent slot; LinkOwner / ConfirmGate / AckedOps rules; R14 (one master, always on).

### R15.10 Guards
- `scripts/size_check.py` in the pre-commit hook (`lizard` via `uv`): `firmware/esp32/src` and `firmware/uno/src` (generated code excluded) — file ≤ **400** lines, function ≤ **40** lines of code, cyclomatic complexity ≤ **10**. Today's offenders start on an allow-list (`scripts/size_allow.txt`) that this plan empties for the bridge; the Uno list stays as it is and is reported.
- Every final review reports whole-file numbers (largest files, longest functions), not only the diff.

### R15.11 Tests
- Fake ports (`test/support/fake_*`) record calls; one test file per controller (`test_drive_controller`, `test_motion_controller`, `test_settings_controller`, `test_tank_app_controller`, `test_uno_channel`, `test_command_router`, `test_telemetry_publisher`).
- **Drive / STOP pinned before the drive code moves:** STOP from anyone is sent and resent until ACK, answered to every waiter; STOP hold for a non-driver; 5 s handback; driver's phone closing → STOP; a primitive ends on STOP and when its owner leaves; drive before sync → BODY_OFFLINE; STOP never rate limited; motion posted before a STOP is dropped.
- Existing 246 host tests keep passing throughout.
- Tank (end): stand — drive, STOP, STOP from a second phone, camera stick / home, sounds, tank button confirm, WiFi double press with and without a phone, Log, camera settings; floor — 1 m move, a 90° turn.

### R15.12 As built (Plan P, design-notes §99, 2026-10-19)
The code is authoritative where it differs from R15.1–R15.11:
- **Files:** `app/` command_router, drive_controller, motion_controller, settings_controller, tank_app_controller, telemetry_publisher, uno_channel, uno_event_router, replies; `ports/` client_out, log_out, motion_store, wifi_control, camera_control, system_control; real ports in `net/ports_esp32.cpp`; fakes in **`src/fakes/`** (compiled only in `env:native`, excluded from the firmware by `build_src_filter`); `core/json_reader`, `core/ws_codec_keys` + `ws_codec_internal.h`, `core/ws_json_{reply,drive,motion,settings,tank,util}`; `core/wifi_types.h`, `core/cam_settings.h`; generated `src/generated/cq_protocol_names.h` (event / ack-status names, bridge only).
- **`net/link_task.cpp` 215 lines** (was 1176): objects, wiring (`wire*` functions with captureless lambdas), the 2 ms loop.
- **R15.5 timeouts:** BodyLink's 200 ms timeout answers a request; AckedOps' 600 ms backstop stays (BodyLink resets its slot without an event on start / stop master). A confirmed setting needs 3 free request slots (SET + SAVE + GET together, final review I1).
- **R15.6:** parsing is table-driven (one reader per key, one check per command), but `WsCommand` stays one flat struct (Plan P ruling: per-command structs would rewrite every parser test and handler for no behaviour gain).
- **Host tests:** 324 (was 246); drive / STOP rules pinned in `test_drive_controller` (checked by mutation).
- **Size check:** the bridge has no entries in `scripts/size_allow.txt`.
- **DRIVE and STOP bypass `UnoChannel` on purpose (Plan K7, review F12, R41):** DRIVE leaves through BodyLink's gate
  (streamed, not acked, a new one every tick replaces the last), and STOP from its four places
  (`DriveController::applyOwner` for LinkOwner's actions - a page's STOP, the deadman, an owner lost; `startOta`;
  `MotionController` when a primitive ends; the Logo program's `stop_tank`) goes straight to `BodyLink::sendStop` -
  a STOP must never wait behind the acked queue. Everything
  else that asks the Uno for something goes through `UnoChannel`.
- **Tank checks done 2026-10-23** (design-notes §122): the stand list of R15.11 passes, the floor list is covered by later runs, and the `CQ_WDT_TEST` watchdog check restarts the bridge with reason `task_wdt`.

## Revision 16 — Tank Logo on the bridge (Plan N3, Tank Logo LLD §20, design-notes §102-§105) — APPROVED (owner, 2026-10-19) — BUILT, stand-checked
- **Partitions:** the `logo` LittleFS area (256 KB at 0x7B0000), app slots 2.875 MB (table in R2.2). One USB flash done 2026-10-19 (order: partitions + app, then the source archive).
- **LogoController** (`app/logo_controller.*`, link task): `logo_run` / `logo_step` / `logo_stop`; runs the Tank Logo RunController each tick; moves through `MotionController::startLogo` (ordinary primitives, id −2, R4.6 rules), light / sound / tune / camera through UnoChannel (`kLed`, `kSound`, `kTone`, `kCamSet`, `kCamHome`, fd `core::kLogoClient`), waiting for the Uno's ACK; events `logo_started / logo_line / logo_pose / logo_say / logo_note / logo_ended`.
- **Who drives:** the program keeps the drive with `LinkOwner::keepDriving` each tick (no 5 s handback); a takeover (IR) or the body gone ends it; the ending's STOP frame only while it still owns the drive. A running program counts as its page's primitive (`MotionController::ownedBy`), so STOP, release, page closed, OTA, body offline, stall and the owner's own drive commands all end it. Uno `batt_critical` → 7042, `tilted` / `lifted` → 7043.
- **HTTP:** `/logo/check`, `/logo/programs[/<name>]` are esp_http_server **async jobs** on the logo worker task (core 0, prio 2, 16 KB stack) - the web server task (and every WebSocket incl. STOP) is never held up; one job at a time (`503 busy`). Request bodies are read with a limit (2 receive timeouts) and unused bodies drained.
- **Refusals:** bridge-only codes 3016 `CHECK_AGAIN`, 3017 `NOT_RUNNING`. `LinkStatus::logo_running` (no saving / deleting while a program runs). Log kind `logo`. `max_uri_handlers` 20, wildcard URI matching.
- **Memory:** check workspace ≈ 319 KB PSRAM; running program + Vm ≈ 36 KB (PSRAM, internal RAM fallback).

## Revision 17 — One clock for camera frames and telemetry (Plan Q1, Spec 7 §3, AI engine LLD §2) — BUILT, tank-checked 2026-10-20
- **Why:** the AI engine pairs each camera picture with the tank's pose at the moment it was taken; WiFi delays vary, so both are stamped on the ESP32 with the same timer (`esp_timer_get_time()`, µs since boot). esp32-camera stamps every frame with that timer (checked in the library: `cam_hal.c` uses `esp_timer_get_time`).
- **Telemetry stamp:** `BodyLink::onUartBytes(data, len, now_ms, now_us)`; the link task passes `esp_timer_get_time()` per UART read (every 2 ms); a `TELEM_FAST` frame keeps the stamp of the chunk that completed it in `TankSnapshot::fast_bus_us`. `td` gains `"bus_us"` after `uno_ms`, `tf` after `tank_ms` (64-bit numbers printed with `core::u64Str` — the bridge's printf has no `%llu`).
- **Frame stamp:** every MJPEG part carries `X-Frame-Us: <capture µs>` and `X-Frame-Seq: <n>` (per viewer, from 1) — `core::mjpegPartHeader`; `/capture` carries `X-Frame-Us`. An empty part header would end the HTTP chunked stream, so the worker stops that viewer instead.
- **Pong:** `{"t":"pong","t0":…,"tank_ms":…,"bridge_us":<n>}` — `CommandRouter::setClockUs` (a function pointer, like `setHello`'s sensor name; unset → 0).
- **Wire note for clients:** `/stream` is HTTP **chunked** (esp_http_server always chunks `httpd_resp_send_chunk`); browsers de-chunk, programs must too (the AI engine does).
- **Tests:** `test_stream_header` (u64 beyond 32 bits, the part header), `test_body_link` (arrival time kept, not changed by TELEM_SLOW), `test_ws_json` (`td` / `tf` / `pong` fields), `test_command_router` (pong with and without the clock). Native 585/585.
- **On the tank (owner, 2026-10-20):** OTA flash `d91910a`; `/capture` `X-Frame-Us` = uptime; `td` / `tf` `bus_us` and `pong` `bridge_us` on the same clock; the phone's camera (Drive, Settings) unaffected; flash 44.2 %.

## Revision 18 — Turns that slow down and end in one smooth stop (design-notes §112) — APPROVED (owner, 2026-10-21)
### R18.0 Why
Recorded on the floor (design-notes §112): every 90° spin approaches well (~0.9 s to ~72° at ~90 °/s), then wobbles at the end for 1.9-6.6 s with 8-25 alternating pushes, and settles 1-2.5° off. In a Logo square one wobble ran long enough to end "a track got stuck" (7044). Cause: the controller's smallest command (`kTurnWMin` 12 %) is still PWM ≈ 109 — the motor deadband — so the tracks keep ~50 % of their speed: the tank **coasts 3.5-3.8° past the target**, and every correction swings it 4-6°, more than the done window (enter ±1.5° nearly still, stay ±2.5°). The tracks and the gyro are fine (left = right, smooth readings).

### R18.1 The rule: approach, slow to the slowest smooth spin, cut at the predicted stop, at most one nudge (owner: "slow smoothly as you approach", 2026-10-21)
A full PID onto the target is not possible on this hardware: below PWM ~100 the tracks do not move at all, the lowest power that moves them still spins the tank at ~90 °/s, and the slowest *smooth* spin is ~65 °/s (`kSpinMinDdps`, Plan L) — slower is stick-slip. So the turn slows down as far as the motors allow, then lets the tank glide onto the target:
- **Approach:** as today (proportional to the angle still to go, latency-compensated, clamped to the asked speed and `kTurnWMin`) while more than **25°** remain (`kTurnSlowZoneCdeg` 2500; a turn smaller than that starts in Slow).
- **Slow:** the last 25° under **rate control** — the existing `RateLoop` (DRIVE_RATE's feed-forward + P + I) holds the turn rate at **65 °/s** toward the target (`kSpinMinDdps`). Arriving at a known, steady slow rate makes the coast short and repeatable.
- **Cut:** when the **predicted stop** reaches the target — `|pos| + |rate| × T_coast ≥ |delta|` — **w = 0**; the tank glides onto the target.
- **Coast:** w = 0 until stopped (the heading's own average rate < 6.7 °/s for 300 ms — today's settle test).
- **One nudge, only if needed:** stopped more than **3°** off → one push toward the target under the same rate control (65 °/s) and the same predicted-stop cut, then coast again. **Never a second nudge.**
- **Done:** stopped after the coast (or after the nudge's coast) — whatever the final error; the end message carries the heading actually reached, as today. Stall (1.5 s), timeout and every other ending stay as they are.
- Applies to everything that uses `TurnController`: spin TURN (Logo RIGHT / LEFT, the phone's turn) and PIVOT. Arcs (`ArcController`) are not changed.
- **Later, for truly slow precise turns:** more low-speed motor torque (the pending motor-power item), less track friction, or two-channel encoders.

### R18.2 Learning the coast (as MOVE's roll-on, spec 02 §G6)
- `T_coast` (ms) = how long the tank keeps turning at its cut-off rate. Each turn measures it: `coast_cdeg = pos at stop − pos at cut`, `T = coast_cdeg × 100 / |rate at cut|` (0.01° and 0.1 °/s → ms); a reading counts only when the cut rate was ≥ 30 °/s and T is within 20-400 ms.
- Kept as `(3 × old + reading + 2) / 4` (the roll-on average), saved in NVS (`cq_motion` key `coast_ms`), loaded at boot; default **60 ms** (the data: ~90 °/s cut, 3.5-3.8° beyond the target with the motors still driven — with w = 0 at the cut the coast is shorter; the first turns learn the real value). Reset with the roll-on's reset (Settings → Tune).
- Learned from the first coast only (the nudge is short and slow).

### R18.3 Classes
```mermaid
classDiagram
  class TurnController {
    +begin(start_yaw, delta, speed, coast_ms, now)
    +step(yaw, rate, now) TurnStep
    +progressPct() uint8_t
    -phase: Approach | Slow | Coast | Nudge | NudgeCoast
    -rate: RateLoop (Slow and Nudge at 65 deg/s)
    -cut_pos, cut_rate
    -nudged: bool
  }
  class TurnStep {
    +w: int8
    +done: bool
    +timeout: bool
    +stalled: bool
    +coast_ms_reading: int16  (0 = none)
  }
  class MotionService {
    +turn(...) uses TurnController
  }
  class MotionController {
    -m_coast_ms
    +onTurnCoast(reading) saves the average
  }
  TurnController --> TurnStep
  MotionService --> TurnController
  MotionController --> MotionService
```
- `TurnController` stays pure (`core/`, host-tested); `coast_ms` comes in through `begin`; a reading comes out once in `TurnStep` when the first coast has stopped. `MotionController` (`app/`) keeps the average and saves it (the roll-on's NVS port gets a `coast` pair).

```mermaid
stateDiagram-v2
  [*] --> Approach : begin (> 25 deg to go)
  [*] --> Slow : begin (<= 25 deg to go)
  Approach --> Slow : 25 deg to go (rate control at 65 deg/s)
  Slow --> Coast : predicted stop reaches the target (w = 0, remember cut)
  Coast --> Done : stopped and |error| <= 3 deg (coast reading out)
  Coast --> Nudge : stopped and |error| > 3 deg (coast reading out)
  Nudge --> NudgeCoast : predicted stop reaches the target (w = 0)
  NudgeCoast --> Done : stopped (whatever the error)
  Approach --> Stalled : no turn while driven for 1.5 s
  Slow --> Stalled
  Nudge --> Stalled
  Approach --> Timeout
  Slow --> Timeout
  Coast --> Timeout
  Nudge --> Timeout
  NudgeCoast --> Timeout
```

### R18.4 Tests
- **Host, with a simulated tank:** a small model of the spin — the command → track speed with the motor deadband (below the minimum PWM nothing, at the minimum ~50 % speed), momentum (speed decays at a fixed rate when w = 0), the gyro at 50 Hz. Cases: a 90° turn **slows to ~65 °/s in the last 25°**, ends with **no direction change after the cut** and within ±3°; a 15° turn starts in Slow; a turn that stops 5° short gets **exactly one** nudge; a 360°, a 10°, a pivot; the learned `T_coast` moves toward the model's true coast over a few turns; a bad reading (slow cut, out of range) is ignored; stall and timeout still end a turn; today's done-window tests updated to the new rule.
- **Floor (owner, the same recording as §112):** RIGHT 90 ×3, LEFT 90 ×3, a 360°, a Logo square — expected: the rate drops to ~65 °/s near the end, one smooth stop per turn (no alternating pushes in the 50 Hz recording), within ±1-2° once learned, no 7044.

### R18.5 Details settled while drafting Plan R1 (2026-10-21)
Found by running the drafted controller against the host tank models; each one is pinned by a test in Plan R1.
- **Within 3° and not turning = already there.** A turn that starts (or arrives) within 3° of its target while turning slower than 30 °/s cuts at once, with no push. The slowest spin glides 3-4° on its own, so a push would only end further off; without this rule the predicted stop stays short and the turn pushes until it stalls. Covers a `to` turn already facing its heading and a `by` of 0-3°. Matches the nudge rule: 3° is "close enough".
- **The cut is judged along the way it drives.** After an overshoot the nudge drives back, so the cut test uses the nudge's own direction. Measured along the turn's sign, the nudge back would cut at once and never move.
- **Pivots keep the spin's feed-forward (0.45 %/°/s).** A pivot sends v = w, so its outside track runs at 2w: per % of w it turns at about the spin's rate (the floor track model, `motion_config.h`). The rate loop's P and I correct the rest. No separate constant.
- **Learned only from a turn or pivot that ended done**, never from a cancelled, stalled or timed-out one, even if its first coast had already stopped.
- **The coast reset rides on the roll-on's reset:** `SettingsController::Hooks` gets a `coast_ms` pointer (last member, `nullptr` = not wired).
- **Two host tank models.** The existing smooth model glides on a 150 ms lag (~170 ms of coast), and its closed-loop test now passes that coast. A new realistic model (`setRealistic`, after §112) has the deadband lift (nothing below 8 %, 50 °/s from 8 %, +1.4 °/s per %) and a fixed-deceleration glide (1000 °/s², ~2° from 65 °/s plus the 40 ms command delay; that is ~65 ms of coast). In it every turn ends with one cut, at most one nudge, no wobble, within 3°. From the default 60 ms against a slipperier floor (500 °/s², ~103 ms), about ten turns learn the coast, and the turns then end within ~0.6° with no nudge.
- **Slow and Nudge keep to the asked speed** (final review of Plan R1). Their rate-loop command is clamped like the approach's: to the asked speed, never below 12 % (`kTurnWMin`); for a pivot, that is its half speed. While clamped, the integral is frozen (`RateLoop::step(..., limit_pct)`). Without this, a stuck tank climbed to 100 % before the 1.5 s stall ended the turn, and a short slow turn kicked at 49 %. A low asked speed now turns slower than 65 °/s near the end; the cut works at any rate of 30 °/s or more.
- **Names as built** (they replace the sketch in R18.3): `begin(start_yaw, delta, speed, now, coast_ms = 60)`; `TurnStep::coast_ms` (0 = none); `TurnPhase` with `phase()`; `core::coastAverage(old, reading)`; `PrimitiveEnd::coast_ms`; `MotionController::learnFrom(end, now)` (roll-on start for a move, coast average for a turn or pivot); ports `loadCoast` / `saveCoast`.

### R18.6 As built and floor results (Plan R1, 2026-10-21)
- **Built:**
  - `TurnController` rewritten (phases, rate-controlled Slow / Nudge clamped to the asked speed, predicted-stop cut, `coastAverage`); `RateLoop::step(..., limit_pct)`; `PrimitiveEnd::coast_ms`;
  - `MotionController` loads, learns (`learnFrom`) and saves `cq_motion/coast_ms`; the roll-on reset also resets it.
  - **601 host tests**, among them a realistic tank model (`setRealistic`: deadband lift, fixed-deceleration glide).
- **Floor** (design-notes §113): after about five learning turns, every turn is **one push, no nudge, no wobble**, ending +1.5-2.3° past; a 360° ends at +2.0°; the Logo square runs with no 7044 (corners 91.5-91.7°).
- **The model missed one thing: the Uno's command ramp-down.** The real coast is ~150 ms (the ramp ~60-80 ms + the 40 ms link + the glide), so the 60 ms default made the first turns overshoot, and their nudge overshoot back.
- **Open** (owner to decide): a 150 ms default, and a half-frame cut lead to centre the remaining ~1.7°.

### R18.7 A 150 ms default coast and a half-frame cut lead (owner: "do a and b", 2026-10-21)
- **(a) Default coast 150 ms** (`kCoastDefaultMs`, was 60). That is the floor's real coast (design-notes §113: the Uno's ramp-down ~60-80 ms + the 40 ms link + the glide), so a fresh bridge, or a reset from Settings → Tune, no longer starts with about five long turns. A saved, learned value still wins at boot.
- **(b) Cut half a frame early** (`kCutLeadMs` 10): `left = error − rate × (T_coast + 10 ms)`. The bridge checks the predicted stop once per 20 ms frame and cuts on the first frame where it has reached the target, so on average it cut half a frame late (0–1.3° past at 65–80 °/s). Leading by half a frame centres the stop. The coast reading still measures from the actual cut, so the learning is unchanged.
- **Test model:** the realistic tank model gains the Uno's ramp (`setUnoRamp`: up 4 %, down 8 % per frame, as recorded). With a 400 °/s² glide it reproduces the floor: ~150 ms of coast; with the old 60 ms default the first turn ends 8.2° short (floor: 9.6°).
- **New tests** in that floor model: from the default coast, the first turn takes one push and ends within 2°; once learned, the turns land centred (mean within ±0.4°; it was +0.9° without the lead).
- **No separate plan:** a two-constant change approved directly by the owner, done test-first on branch `plan-r2`.
- **Floor** (design-notes §114): after a reset, four 90° turns ended within 0.1-1.0° with one push each; the Logo square ended 0.9° off its start heading (it was 7.1°).

## Revision 19 — a gyro scale on the bridge (approved by the owner, 2026-10-22)

### R19.0 Why
- The Uno's gyro (MPU6050) under-reads turns by about **2.3 %** (design-notes §116: 4-turn spins against a floor strip, left ~2.7 %, right ~1.9 %). Its factory tolerance is ±3 %.
- Every turn stops where the gyro says, so the tank really turns ~92° for 90°. A square ends ~8° off, arcs and Logo paths bend, and the AI map would bend the same way.
- R18 made the turns end exactly where the gyro says; R19 makes the gyro say the truth.

### R19.1 The rule: one scale, applied where the heading arrives
- **One number, `gyro_scale`,** in parts per 10 000 (`10230` = ×1.0230), range **9000-11000**, default **10000** (no correction).
- **`BodyLink`** (`core/`), where every TELEM_FAST is unpacked (`body_link.cpp`, the `kTelemFast` case), corrects the heading before anyone reads it:
  - **The heading:** each frame's change `d = wrap(yaw_raw − last_raw)` (−180..180°) is added scaled, `corrected += d × gyro_scale / 10000`, and `snapshot().fast.yaw` holds the corrected heading, wrapped to 0..359.99°.
  - **Integers only:** the sum is kept in 1/10 000 of a 0.01° step (an `int32`; one full turn is 3.6 × 10⁸ < 2³¹), so the rounding never builds up.
  - **The rate:** `fast.yaw_rate = yaw_rate × gyro_scale / 10000`.
  - **The raw heading stays available** as `snapshot().yaw_raw`, for diagnostics.
- **Anchoring:** the first frame after boot, and the first frame after a real Uno restart, set `corrected = raw` with no change. A restart is recognised by the Uno's clock (`uno_ms`) going back, since a restarted Uno's heading starts again at 0. Today's jump at an Uno restart is unchanged.
  - A HELLO alone does not re-anchor: the Uno also sends one after a link hiccup (300 ms), in answer to HELLO_REQ, and every 500 ms until acked, with its heading running on. Re-anchoring then would throw away the correction built up so far (final review of Plan R2).
  - The clock rule also covers a restart whose HELLO was lost.
- **Who gains, with no change of their own:**
  - turns and pivots (R18: their learned coast just re-learns once);
  - arcs;
  - `turn to` headings;
  - Logo odometry and the drawn path;
  - the phone's heading;
  - `td` / `tf`, recordings and the AI engine.
- **Not affected:** the Uno's own straight-driving heading hold (it works on its own gyro, holding the rate at 0, where the scale does not matter); the Uno's heading-fault limit (30°, its own check).

### R19.2 Setting it
- **NVS:** `cq_motion` key `gyro_scale` (`uint16`), loaded at boot, out of range → 10000. Saved like `counts_per_m`.
- **WebSocket:**
  - **Set:** `{"t":"calib","gyro_scale":10230,"id":n}` → the tank's button confirms (as counts_per_m, Plan O), driver only, not while a primitive runs.
  - **Reset:** `{"t":"calib","reset":"gyro_scale"}` → 10000, button-confirmed.
  - **Read:** the `calib` reply gains `"gyro_scale":n`.
- **First value:** 10230, from §116, set with `tools/smoke/move.py --gyro-scale 10230`; then measured again (R19.5).
- **Not in R19:** a Tune-page wizard ("spin 4 turns, say how far it ended off"). Later, if the owner wants it.

### R19.3 Classes
```mermaid
classDiagram
  class HeadingScale {
    +setScale(scale_e4: uint16)
    +scale() uint16
    +reset()  anchor on the next frame
    +apply(yaw_raw: uint16, rate_raw: int16, yaw: uint16&, rate: int16&)
    -m_sum_e4: int32  (corrected heading, 1e-4 of 0.01 deg)
    -m_last_raw: uint16
    -m_anchored: bool
  }
  class BodyLink {
    +snapshot() TankSnapshot
    +setGyroScale(scale_e4)
    -m_heading: HeadingScale
  }
  class TankSnapshot {
    +fast: TelemFastMsg  (yaw, yaw_rate corrected)
    +yaw_raw: uint16
  }
  class MotionController {
    +gyroScale() uint16&
  }
  class SettingsController {
    +onCalib(gyro_scale set / reset, button confirm)
  }
  BodyLink --> HeadingScale
  BodyLink --> TankSnapshot
  SettingsController --> BodyLink : setGyroScale after a confirmed save
  MotionController --> BodyLink : reads the corrected heading
```
- `HeadingScale` is pure (`core/heading_scale.{h,cpp}`) and host-tested; `BodyLink` owns one and calls `apply` in its TELEM_FAST case, and `reset` when the Uno's clock goes back (a restart).
- The motion store port gets `loadGyroScale` / `saveGyroScale`. `link_task` loads the scale at boot and hands it to `BodyLink`; the settings controller saves a confirmed value and hands it on (a `Hooks` pointer, as R18's `coast_ms`).

```mermaid
sequenceDiagram
  participant Uno
  participant BL as BodyLink
  participant HS as HeadingScale
  participant M as Turns / arcs / Logo / phone
  Uno->>BL: TELEM_FAST (yaw_raw, rate_raw)
  BL->>HS: apply(yaw_raw, rate_raw)
  HS-->>BL: yaw, rate (scaled)
  BL->>BL: snapshot.fast.yaw = yaw, .yaw_rate = rate, .yaw_raw = yaw_raw
  M->>BL: snapshot()
  Note over M: unchanged code, now the true heading
```

### R19.4 Tests
- **Host:**
  - `HeadingScale`: 10000 passes the heading through unchanged; 10230 turns 4 × 360° of raw frames (in 3° steps, both directions) into 1473.1°, wrapped right; no build-up of rounding over 100 000 frames; the anchor after `reset`; a jump of more than 180° between frames is taken the short way, like `wrapDeltaCdeg`; the rate is scaled.
  - `BodyLink`: the snapshot carries the corrected yaw and the raw one.
  - calib set / reset with the button, the reply's `gyro_scale`, NVS load out of range → 10000.
  - The R18 tests still pass with the scale at 10000.
- **Floor (owner):** set 10230, then the 4-turn spins left and right against the strip with photos, as §116. Expected: each ends within ~5° of the strip, where it was 39° / 28° off. Then a Logo square. The turn coast re-learns over the first few turns, because the corrected rate is 2.3 % higher.

### R19.5 As built and floor results (Plan R2, 2026-10-22)
- **Built:**
  - `HeadingScale` (`core/heading_scale.{h,cpp}`); `BodyLink` applies it to every TELEM_FAST and keeps `snapshot().yaw_raw`.
  - Re-anchoring happens when the Uno's clock goes back, not on every HELLO (final review; R19.1).
  - `calib` `gyro_scale` set / reset with the tank's button; NVS `cq_motion/gyro_scale`; `jsonCalib` shows it; `move.py --gyro-scale N`.
  - 614 host tests.
- **Value found on the floor: 10310 (×1.031)**, in steps 10230 → 10330 → 10280 → 10310 (design-notes §117), saved on the tank.
- **Floor result:** the 50 cm Logo square ends "almost straight", 1.5 cm right of its start (before R19: visibly facing right, 4 cm right). Left and right differ by about 0.1-0.3 %, a small fixed gyro error while turning, below a single turn's ±1°.
- **Deferred** (final review minors):
  - `calib` with both keys saves only the gyro scale (consider a refusal);
  - the `set_gyro_scale` hook's result is not checked;
  - `yaw_raw` is not in `td` yet;
  - a reset asked for during a turn is refused only at the button press (as the cpm reset).
- **Later, if wanted:** a Tune-page wizard for the scale.

## Revision 20 — the GO primitive (approved by the owner 2026-10-22; Tank Logo LLD §22, Spec 5 Revision 3)
- **`PrimKind::kGo`** in `MotionService`: drive straight on at a speed until told otherwise.
  - **`startGo(fd, speed, id, now)`:** each TELEM_FAST step sends v = speed, w = 0. The Uno's heading hold keeps it straight, as a MOVE does.
  - **`keepGo(now)`:** the owner refreshes it. More than **300 ms** without one ends it as `kDeadman`, the DRIVE_RATE rule (R4.4, `kRateDeadmanMs`).
  - **`goSpeed(speed)`:** changes the speed at once.
  - **`hold(now)`:** ends it as `kDone`, with STOP to the Uno.
- **Endings:**
  - **`kBlocked` when something is in the way, as for a MOVE:**
    - at once when the Uno's obstacle-brake flag is set (a MOVE waits 2 s for the flag, because its target is still ahead; a GO has none);
    - **or after 1.5 s without progress with an obstacle closer than 25 cm ahead** (`kMoveStallMs`, `kMoveObstacleMm`). Near an obstacle the Uno's own slow-down (50 → 15 cm) stops the tank before the flag ever comes on (floor 2026-10-17), which is why a MOVE has this rule too.
    - Progress = the counts move 1 cm, or the distance ahead shrinks 1 cm, so the rule also works without encoders. Added by the final review of Plan N5: without it, `GO WAIT UNTIL BLOCKED?` would wait in front of the wall until the 5-minute limit.
  - **`kStalled`** from the Uno's own stuck-track check (its EVENT stall, Plan I: speed below 30 % of the command), the event that already ends a MOVE or an arc (`MotionLink::onEvent`). That needs the encoders; without them there is no stall check, as with driving by hand.
    - Settled while drafting Plan N5: this replaces a separate bridge-side count check. It is the same protection with less code.
  - **Unchanged:** `kLink` (a telemetry gap), owner loss / STOP / cancel / IR takeover, and the Uno's own safety.
  - **No timeout of its own:** the program's 5-minute limit bounds it.
- **Replacing it:** any `start…` while a GO runs replaces it with no end event, so the next Logo motion takes over smoothly from driving.
- **No new WebSocket message yet:** `{"t":"go"}` / `{"t":"hold"}` come with the AI engine's Logo runner (Tank Logo LLD §22.6).
- **Tests:** `test_motion` (Tank Logo LLD §22.5).

## Revision 21 — pushing but not moving (approved by the owner 2026-10-22; design-notes §119)

### R21.0 Why
- **On the floor (§119)** a `GO` pressed one track against a table leg the sensor could not see. For 4.7 s the left track slipped at ~23 cm/s, the right crawled at ~4 cm/s, the gyro read 0 °/s and the distance ahead stayed at ~43 cm.
- **Nothing noticed:**
  - The bridge's no-progress rule averages the tracks, and the slipping one looks like progress.
  - The Uno's stall check sees a turning track.
  - The obstacle rules need the sensor to see the obstacle.
- **`FORWARD` has the same gap.** Out of the sensor's view, the tank would push until the move's timeout (FORWARD) or the 5-minute program limit (GO).

### R21.1 The rule
- **Physics:** tracks that really move at different speeds turn the tank: `expected rate = (v_right − v_left) / B` (`B` = `kTrackWidthCm` 19 cm). If the gyro does not see that turn, a track is slipping and the tank is held.
- **Check, every window of `kSlipWindowMs` 500 ms** during a straight drive (a `GO`, or a `FORWARD` / `BACK`):
  - `v_left`, `v_right` = the counts each track moved in the window ÷ `counts_per_m`, per second. The counts rise in both directions (the Uno counts rising edges), so only sizes are compared, the same forward and in reverse (final review of Plan R3).
  - `expected` = (v_right − v_left) / B, in °/s.
  - `measured` = the mean gyro rate over the window.
  - **A slipping window:** `|expected| ≥ kSlipExpectedDdps` (30 °/s) **and** `|measured| < |expected| / 3`.
- **Held:** `kSlipHoldMs` (1500 ms, three windows in a row) of slipping windows. A window longer than 2 × 0.5 s (frames missing) is not judged: it starts again, so no single window can reach the hold (final review of Plan R3). The primitive then ends as **`kBlocked`**: `BLOCKED?` is TRUE in a program that uses it, otherwise 7024 "Something is in the way", like an obstacle in front.
- **Not checked:** spins, pivots, arcs and DRIVE_RATE. They turn on purpose, and their own stall rules stay.
- **Checked only with encoders.** `GO` and `FORWARD` need them; an encoder fault already ends both.
- **On the recording of §119:** the slipping windows begin at 26.8 s, so it would have ended at ≈ 28.3 s, instead of when the leg came into view at 31.9 s. A normal straight drive keeps the tracks within ~2 % (≤ 2 °/s expected), far below 30 °/s.

### R21.2 Classes
```mermaid
classDiagram
  class SlipWatch {
    +reset()
    +step(enc_l, enc_r, rate_ddps, cpm, now) bool  held
    -m_win_start_ms, m_win_l, m_win_r
    -m_rate_sum, m_rate_n
    -m_slip_since, m_slipping
  }
  class MoveController {
    -m_slip: SlipWatch
    +step(telem, now) MoveStep  (blocked when held)
  }
  class MotionService {
    -m_go_slip: SlipWatch
    -stepGo(telem, now)  (kBlocked when held)
  }
  MoveController --> SlipWatch
  MotionService --> SlipWatch
```
- `SlipWatch` (`core/slip_watch.{h,cpp}`) is pure and host-tested. Its constants (`kSlipWindowMs`, `kSlipExpectedDdps`, `kSlipHoldMs`) go in `motion_config.h`.
- `MotionService` gives a GO the `counts_per_m` in use: `startGo` gains a `cpm` input, as `startMove` already has.

```mermaid
stateDiagram-v2
  [*] --> Watching : reset (a straight drive starts)
  Watching --> Slipping : a window with |expected| >= 30 deg/s and |gyro| < expected / 3
  Slipping --> Watching : a window without
  Slipping --> Held : 1.5 s of slipping windows
  Held --> [*] : the drive ends kBlocked
```

### R21.3 Tests
- **Host (`test_slip_watch`):**
  - the §119 numbers (left 1750 counts/s, right 330, gyro 0) → held after 1.5 s, not before;
  - the same track speeds with the gyro turning at the expected rate → never held;
  - equal tracks → never held;
  - a slip shorter than 1.5 s → not held;
  - reversing (both counts negative) works.
- **`test_motion`:** a GO and a MOVE end `kBlocked` with a slipping track; a turn never uses it.
- **Floor (owner):** `GO` with one track against a table leg, out of the sensor's view. Expected: within ~2 s the program backs off and turns (`FOREVER [ GO WAIT UNTIL BLOCKED? BACK 10 RIGHT 90 ]`).

### R21.4 As built and floor results (Plan R3, 2026-10-23)
- **Built:** `SlipWatch` (`core/slip_watch.{h,cpp}`), used by `MoveController` and the GO primitive (`startGo` takes the `counts_per_m`). 654 host tests.
- **Final-review fixes:** sizes only, no direction input (the counts rise both ways); a window longer than 1 s is not judged; a turn never uses it (test).
- **Floor (design-notes §121):**
  - a track against a table leg out of the sensor's view → the GO ended blocked ~2 s after contact (before: 4.7 s of pushing);
  - `move 200` unchanged (2 m, ~1.5 cm right);
  - a track on a rug edge → no false stop.

## Revision 22 — `cam_set`: the camera to exact angles (approved by the owner 2026-10-23; design-notes §124)

### R22.0 Why
- **Today, from a page:** the phone and the AI engine can move the camera only with the stick (`cam_joy`) or send it home (`cam_home`). Exact angles exist only inside the bridge, for Logo's `LOOK` (Tank Logo LLD §10).
- **Who needs them:**
  - the calibration tool (AI engine LLD §8: the servo step, the tilt study);
  - later, module 2's driving tilt;
  - any page that wants "look 20° down".
- **The owner chose a real command over running Logo programs** (design-notes §124).

### R22.1 The message
- **Request:** `{"t":"cam_set","pan":p,"tilt":t,"id":n}`, in **degrees from the centre, right / up = +**, 0.1° steps. The convention is Logo's `LOOK`: `0, 0` is straight ahead and level, the servos' 90° / 90°.
- **Range** (owner: refuse, so the sender knows the limit):
  - **pan −90…+90°**;
  - **tilt −20…+60°**, the servo range the Uno allows (`CamLite` 300…1100 = +60° up … −20° down);
  - anything outside → `nack` **3018 `OUT_OF_RANGE`** "Out of range - pan -90..90, tilt -20..60 degrees" (a bridge-only code, like 3016 / 3017);
  - a missing input, or one that is not a number → 3006 `INVALID_COMMAND`.
- **Who may send it:** the rule of `cam_joy` / `cam_home` (`LinkOwner::onCamera`).
  - While someone drives, only the driver; when nobody drives, any client. It never takes ownership.
  - `BODY_OFFLINE` before the Uno is synced; `BUSY` during OTA or when the Uno request queue is full.
- **What happens:**
  - The bridge converts each angle to the Uno's servo value with `LOOK`'s rule: `dd = 900 − deg × 10` (right / up are the smaller angles).
  - It queues the existing `AckedOp::kCamSet`, which becomes the `CAM_SET` frame.
  - It answers **`ack`** after the Uno's ACK (`nack` `COMMAND_TIMEOUT` / `BODY_OFFLINE` as for other Uno requests).
  - The servos move at 120 °/s and stay there: no return home, the stick overrides it, HOME returns. They are released after 2 s still, as now.
- **Seen in telemetry:** `tf` / `td` `pan` / `tilt` already carry the angle reached. No protocol, Uno or generated-file change.

### R22.2 Classes
```mermaid
classDiagram
  class WsCommand {
    +kind: kCamSet
    +cam_pan_dd: int16
    +cam_tilt_dd: int16
  }
  class DriveController {
    +onCamSet(fd, id, cmd)
  }
  class LinkOwner {
    +onCamera(fd) Decision
  }
  class UnoChannel {
    +request(AckedOp kCamSet)
  }
  class BridgeLink_py {
    +cam_set(pan_deg, tilt_deg) awaits ack
  }
  DriveController --> LinkOwner : the camera rule
  DriveController --> UnoChannel : AckedOp kCamSet (pan_dd, tilt_dd)
  BridgeLink_py ..> DriveController : {"t":"cam_set"} over /ws
```

```mermaid
sequenceDiagram
  participant C as client (tool / AI / page)
  participant B as bridge (DriveController)
  participant U as Uno
  C->>B: {"t":"cam_set","pan":0,"tilt":-15,"id":7}
  alt out of range / not allowed
    B-->>C: nack OUT_OF_RANGE / NOT_OWNER / BUSY
  else ok
    B->>U: CAM_SET pan 900 tilt 1050
    U-->>B: ACK
    B-->>C: ack 7
    U-->>B: TELEM_FAST pan / tilt as the servos move
  end
```

### R22.3 Tests
- **`test_ws_codec`:** `cam_set` with both inputs → kCamSet with servo values (pan +15 → 750, tilt −15 → 1050); a missing input → invalid; pan 91 / tilt 61 / tilt −21 → out of range (refused with its own reason); decimals keep 0.1°.
- **`test_drive_controller`:**
  - queued as `kCamSet` with the right values; ack after the Uno's ACK;
  - refused `NOT_OWNER` while another client drives; allowed with nobody driving;
  - `BUSY` during OTA; `BODY_OFFLINE` before sync.
- **`test_ws_json`:** the 3018 `OUT_OF_RANGE` nack text.
- **AI engine (`test_domain` / a fake bridge):** `BridgeLink.cam_set` sends the message and returns on the ack; a nack raises with its reason.
- **On the stand (owner):** set (0, 0), (30, 0), (0, −15) and (0, 50) from the laptop → the camera moves and stays; `tf` shows the angles; (0, −30) → `OUT_OF_RANGE`.

### R22.4 As built (Plan Q2 Task 1, 2026-10-23)
- **As designed (R22.1-R22.3).** One addition from the final review: an input beyond ±1000° is clamped before the conversion (no overflow) and still refused as `OUT_OF_RANGE`.
- Bridge suite 660/660.
- **On the tank:** the calibration session used `cam_set` throughout:
  - the pan trim at +2, +4 and +5° (design-notes §125);
  - the 35-view lens sweep (pan 5 ± 12°, tilt ± 9°);
  - the camera held its angle between pictures.

## R23. Camera centre on the Settings page (owner 2026-10-23, design-notes §128, Uno Lite LLD §22 — approved 2026-10-23)
### R23.0 Why
The trim lives on the Uno (Uno Lite LLD §22). The owner sets it by eye, watching the picture, so the Camera card needs a way to step it and save it. Today a page may change only `track_balance` (id 66), and every change waits for the tank's button.

### R23.1 The message
- **Read:** `{"t":"setting","setting_id":27}` / `{"t":"setting","setting_id":28}` → `SETTING_GET` → the value (ids 27 and 28 join the readable list).
- **Try (new):** `{"t":"setting","setting_id":27,"value":v,"try":true,"id":n}`.
  - Only ids 27 and 28, with v −300…300 → `SETTING_SET` alone (RAM, not saved) → `ack` after the Uno's ACK. The camera moves to the new centre at once.
  - **No button:** a try only moves the camera, and a restart forgets it.
  - **Who:** the camera rule (`LinkOwner::onCamera`: only the driver while someone drives, anyone when nobody drives).
  - Another id, or v out of range → 3006 `INVALID_COMMAND`.
- **Save:** `{"t":"setting","setting_id":27,"value":v,"id":n}` with no `try`. Ids 27 and 28 join `track_balance` as page-writable:
  - the tank's button confirms, as now;
  - then `SETTING_SET` + `SETTINGS_SAVE`.
  - The Uno saves its whole block, so a tried tilt trim is saved with the pan one. The page sends Save once for pan, and once for tilt only if tilt changed.

### R23.2 The Camera card
- A new row under the live picture: **Camera centre**
  - ◀ ▶ (pan) and ▲ ▼ (tilt), 0.5° per press;
  - the two trims shown (e.g. "pan −5.0° · tilt 0.0°");
  - **Save** (asks for the tank's button, like the other saved changes);
  - **Undo** (goes back to the saved values with a try).
- **Directions in picture terms:** ▶ makes the picture look further right, so `pan_trim` goes down by 5 (right = a smaller servo angle). ▲ makes it look further up, so `tilt_trim` goes down by 5 (up = a smaller tilt angle on this tank, design-notes §45).
- **Before the first step** the page sends `cam_home`, so the camera sits at its centre while being trimmed.
- Hint line: "// Line the picture up with something straight ahead, then Save (press the tank's button)."

### R23.3 Classes
```mermaid
classDiagram
  class WsCodec {
    +decode("setting") WsCommand   + try flag
  }
  class WsCommand {
    +uint8 setting_id
    +int32 value
    +bool has_value
    +bool try_only (new)
  }
  class SettingsController {
    +onSetting(fd, id, cmd, now)
    -settingReadable(id) bool   + 27, 28
    -settingWritable(id, v) bool   66 ±100; 27 / 28 ±300
    -onTry(fd, id, cmd)   camera rule, SETTING_SET only
  }
  class LinkOwner {
    +onCamera(fd) bool
  }
  SettingsController ..> WsCommand
  SettingsController ..> LinkOwner : try only
  WsCodec --> WsCommand
```

### R23.4 Tests
- **`test_ws_codec`:** `setting` with `try: true` → `try_only`; without it → false.
- **`test_settings_controller`** (or the drive controller suite where `setting` lives):
  - try 27 = −50 → `kSettingSet` queued and no confirm asked; acked after the Uno's ACK;
  - try 66 → INVALID_COMMAND; try 27 = 301 → INVALID_COMMAND;
  - try while another client drives → NOT_OWNER;
  - save 27 = −50 → a confirm is asked, then SET + SAVE;
  - read 27 → `kSettingGet`.
- **Page (`node --test` / Playwright as for the other pages):** ▶ sends a try with the trim minus 5; Save sends the plain setting.
- **On the tank:** step the pan until the picture is dead ahead, Save with the button, restart the tank. HOME, the stick's return and `cam_set 0 0` all look dead ahead, and telemetry pan reads 90.

### R23.5 As built (Plan S, 2026-10-23; design-notes §129)
- **Bridge as designed (R23.1, R23.3).** One difference: `onTry` checks the camera rule through the `driver_fd()` hook, not `LinkOwner::onCamera`. They are the same because the driver is set only while a web client drives. With the Uno offline, a try times out (`COMMAND_TIMEOUT`) instead of `BODY_OFFLINE`.
- **The page's camera trims (final review fixes):**
  - The page keeps **`uno`**: the value the Uno last confirmed, from a read or an acked try.
  - Once every reply for a trim is in, the readout shows `uno`. A refused step, or two quick refused steps, never leaves a value the Uno does not have.
  - **Any confirmed setting save** (a trim, or track balance) marks both trims saved from `uno`, because the Uno saves its whole block.
  - A refused or expired Save marks nothing.
  - **A new WebSocket link** forgets pending replies and sends `cam_home` again before the next step.
- **Tests:**
  - bridge native 664/664 (`test_camera_trim_*` four, `test_ws_codec` `try_only`);
  - `web/test/camera_centre_check.js` (Playwright): steps, Save, Undo, the ±30° stop, refusals, quick refusals, a track-balance save, a reconnect, phone width.
- `/settings` is 21 957 B gzipped (budget 36 KB).
- **On the tank:** the owner stepped the pan on the phone to −5.0° and saved it with the button. After a power cycle the camera looks dead ahead at rest, after HOME, after the stick's return and after `cam_set 0 0`.

## R24. Camera: the gain limit fix, low light for driving, white balance (owner 2026-10-24, design-notes §140 — approved 2026-10-24)

### R24.0 Why
- **The night test (design-notes §139):** with the room lights on, the QVGA picture's median brightness was 44 / 255, too dark for YOLO.
- **The cause is a bug from §96.** `applyTo` passes the library's `GAINCEILING_4X` / `GAINCEILING_32X` (enum values 1 / 4) to `set_gainceiling`. The **OV3660 driver writes that number straight into its gain-limit registers** 0x3A18 / 0x3A19, a raw 10-bit gain where 16 = 1× and the maximum 0x3FF ≈ 64× (esp32-camera `sensors/ov3660.c`). So the auto gain was capped at about the lowest possible value in both modes.
- **Low light also turns on night mode** (`set_aec2`, register 0x3A00 bit 2), which lengthens exposures by lowering the frame rate. That's wrong for the map (≥ 10 pictures a second) and for blur while driving.
- **No white-balance control:** the picture has a colour cast (§109 magenta in daylight; green under the room lights).

### R24.1 What changes
- **`core/cam_tuning.h` (pure, new):** `sensorTuning(const CamSettings&) → CamTuning { gain_ceiling_raw, ae_level, night, wb_mode }`. The one place that maps settings to OV3660 values, host-tested:
  - **gain ceiling (raw OV3660 units):** normal **248 (15.5×, the sensor's own default 0x3A19 = 0xF8; the final review found it, the first draft said 128)**, low light **512 (32×)**;
  - **ae_level:** low light +1, else 0;
  - **night** (`set_aec2`): only when the new `night` setting is on, independent of low light;
  - **wb_mode:** 0 auto, 1 sunny, 2 cloudy, 3 office, 4 home (the OV3660's presets). Auto = the sensor's own white balance; the presets set fixed colour gains (0x3406 = 1).
- **`applyTo`** uses `sensorTuning`. `set_gainceiling(s, static_cast<gainceiling_t>(t.gain_ceiling_raw))` makes the raw value explicit, with a comment pointing at the driver.
- **`CamSettings`** gains `uint8_t wb = 0` and `bool night = false` at its end.
- **Saved settings carried over (owner):** NVS `cq_cam` / `s` holding the old 8-byte block (size, quality, fps_cap, brightness, contrast, low_light, vflip, hmirror) is read into the first 8 bytes. The new fields take their defaults, and the settings are saved again in the new size. Anything else → defaults, as now.
- **WebSocket:**
  - `camera_set` takes `"wb":"auto"|"sunny"|"cloudy"|"office"|"home"` and `"night":true|false`. An unknown wb name → `INVALID_COMMAND`, the same rule as `size` (upper / lower case as given: the names are lower case).
  - The `tank` reply's `camera` object gains `"wb":"…"` and `"night":…`.
- **The Camera card** (`/settings`):
  - a **White balance** segmented row (Auto / Sunny / Cloudy / Office / Home);
  - a **Night (slow)** toggle with the hint "longer exposures, fewer pictures - for looking, not for driving";
  - the existing **Low-light** toggle's hint becomes "more gain for dim rooms; keeps the frame rate".
  - Reset to defaults resets these too.

```mermaid
classDiagram
  class CamSettings {
    +size, quality, fps_cap
    +brightness, contrast
    +low_light, vflip, hmirror
    +wb (new) 0..4
    +night (new)
  }
  class CamTuning {
    +gain_ceiling_raw
    +ae_level
    +night
    +wb_mode
  }
  class cam_tuning {
    +sensorTuning(CamSettings) CamTuning
    +wbName(uint8) const char*
    +wbOf(name, out) bool
  }
  class camera_service {
    -applyTo(sensor, CamSettings)
    -loadSettings(CamSettings&) bool   carries the 8-byte block over
  }
  class TankAppController { +merge(CamFields) CamSettings }
  camera_service ..> cam_tuning
  TankAppController ..> CamSettings
  cam_tuning ..> CamTuning
```

### R24.2 Tests
- **`test_cam_tuning`:**
  - normal → 128, ae 0, night off;
  - low light → 512, ae +1, night still off;
  - night on → night;
  - each wb name ↔ mode; an unknown name refused.
- **`test_ws_codec`:** `camera_set` with `wb` / `night`; a bad wb → invalid.
- **`test_tank_app_controller`:** merge of wb / night; reset → auto / off; the `tank` reply carries them.
- **`test_cam_settings_load`** (the carry-over, pure: a function on a byte buffer): an 8-byte old block → the old values + wb auto, night off; a new block round-trips; another size → defaults.
- **Page (Playwright):** the white-balance row sends `wb`; the night toggle sends `night`; both show the tank's values.
- **On the tank** (the brightness numbers are written down):
  - dark room and daylight, QVGA: median picture brightness and YOLO's person score before (§139: 44 / 255) and after, with low light off and on;
  - the frame rate with low light on (must stay ≥ 10 / s);
  - the owner picks the white balance by eye.

### R24.3 As built (Plan X, 2026-10-24; design-notes §141)
- **As designed, with the final review's changes:**
  - **normal gain ceiling 248** (15.5×, the OV3660's own default 0x3A19 = 0xF8) instead of 128; low light 512 (32×);
  - the raw ceiling is written straight to **0x3A18 / 0x3A19 with `set_reg`** (no out-of-range `gainceiling_t`);
  - a saved block whose on / off bytes aren't 0 / 1 is refused;
  - the redundant `set_awb_gain` was dropped. Auto = the sensor's AWB; the presets set fixed colour gains.
- **The tank's source archive leaves out `docs/superpowers/plans/**`** (`.gitattributes`). At 2 036 920 B it no longer fit the 1 966 080 B partition, so main couldn't build the bridge. Now ~1.22 MB. The plans are history (with their diffs), kept in git; the code, specs, LLDs and design notes stay in the archive.
- **Tests:** bridge native 673/673 (`test_cam_tuning` 7); the page check (`web/test/camera_tuning_check.js`) passes. Flash 44.5 %, `/settings` 22.2 KB gzipped.
- **On the tank:** §141.

## R25. One shared icon file for the tank's pages (owner 2026-10-24, design-notes §148 — approved 2026-10-24)

### R25.0 Why
- **Drive and Settings** use Lucide icons (lucide-static 0.460.0, ISC). Each page has its own hand-pasted copy: 21 on Drive, 45 on Settings, about 55 different icons. A few were hand-trimmed and no longer match Lucide exactly.
- **The Logo page** uses text characters instead:
  - the WiFi as `HOME ▂▄▆█`;
  - the battery as plain volts;
  - `● UNO ONLINE`;
  - `▶ RUN`.
- **The owner wants standard icons everywhere, from one place.**

### R25.1 What changes
1. **`firmware/esp32/web/icons.json`, the one icon file.**
   - Format: `{"source": "lucide-static 0.460.0", "licence": "ISC, (c) Lucide Contributors", "icons": {"<name>": "<svg body>", …}}`.
   - Names are Lucide's own (`wifi-high`, `trash-2`, `step-forward` …). The body is everything inside the `<svg>` of `lucide-static/icons/<name>.svg`, copied unchanged.
   - It holds only the icons the pages use.
2. **`tools/icons/add_icon.py <name>…`** fetches `https://unpkg.com/lucide-static@0.460.0/icons/<name>.svg`, takes its body, and adds it to `icons.json` sorted by name. The version is pinned in the script. Only a developer runs it; the build never touches the network.
3. **Fixed icons in a page:** `<!--icon:NAME-->`, or with attributes, `<!--icon:NAME id="icStick" class="hidden"-->`.
   - `pack_web.py` replaces it with `<svg viewBox="0 0 24 24"` + the attributes + `>` + the body + `</svg>`. That's the same tag the pages use today, so their CSS (`svg { … }`, `#stop svg`) still applies.
4. **Changing icons:** a page's script contains `/*CQ:ICONS wifi wifi-high wifi-low wifi-zero wifi-off*/` (an explicit list, since names like `"wifi-" + level` are built at run time).
   - `pack_web.py` replaces it with `var ICONS = {…only those…}; function icon(n) { return '<svg viewBox="0 0 24 24">' + ICONS[n] + "</svg>"; }`.
   - At most one per page.
5. **An unknown name fails the build:** `pack_web: /logo uses icon "wifi-hi", which is not in web/icons.json`. So does a marker without a name, or a second `CQ:ICONS`.
6. **Drive and Settings:** every inline `<svg viewBox="0 0 24 24">…</svg>` becomes a marker, and Drive's `WIFI_ICON` table becomes `CQ:ICONS`.
   - A hand-trimmed copy becomes the real Lucide icon. That can change a few pixels; the page check compares screenshots and lists them.
7. **Logo** (Tank Logo LLD §23.9):
   - **top bar:**
     - WiFi = Drive's five WiFi icons, by the same signal rule;
     - battery = `battery-full` / `-medium` / `-low` / `-warning` with the volts (Drive's charge curve: ≥ 70 % / ≥ 35 % / ≥ 10 % / below), or `plug` on USB;
     - Uno = `cpu` with ONLINE / OFFLINE;
   - **buttons:** RUN `play`, STEP `step-forward`, STOP `octagon-x`, HIDE `eye-off`, SHOW CAMERA `camera`, ‹ DRIVE `chevron-left`, ☰ `menu`, NEW `plus`, SAVE `save`, RENAME `pencil`, DELETE `trash-2`;
   - **the sonar** on the picture: `radar` + cm;
   - **budget:** `/logo` 26 KB gzipped (was 24).
8. **The status line's ● dots stay text:** they are status lights in the sentence, not icons.

### R25.2 Classes
```mermaid
classDiagram
  class IconSet {
    +source str
    +icons dict~str,str~
    +load(path) IconSet
    +body(name) str
  }
  class IconExpander {
    <<pure, scripts/icons.py>>
    +expand_markers(text, icons, page) str
    +expand_table(text, icons, page) str
    +used(text) set~str~
  }
  class PackWeb {
    <<scripts/pack_web.py>>
    +assemble_page(name) bytes
    +build(project)
  }
  class AddIcon {
    <<tools/icons/add_icon.py>>
    +fetch(name) str
    +add(names)
  }
  class IconError {
    <<SystemExit>>
    +page
    +name
  }
  PackWeb --> IconExpander : every page
  IconExpander --> IconSet
  IconExpander ..> IconError : unknown name
  AddIcon --> IconSet : writes icons.json
```

```mermaid
sequenceDiagram
  participant D as developer
  participant A as add_icon.py
  participant J as web/icons.json
  participant P as pack_web.py (build)
  participant X as icons.expand_*
  D->>A: add_icon.py radar plug
  A->>A: GET unpkg lucide-static@0.460.0/icons/radar.svg
  A->>J: add the bodies, sorted
  D->>P: pio run (pre-script)
  P->>X: expand_markers(page, icons) · expand_table(page, icons)
  alt every name known
    X-->>P: the page with inline <svg>
    P->>P: gzip, budget check, web_assets.h
  else an unknown name
    X-->>P: SystemExit "uses icon … not in web/icons.json"
  end
```

### R25.3 Tests
- **`firmware/esp32/scripts/test_icons.py`** (stdlib `unittest`, run with `python3 -m unittest`):
  - a marker becomes the `<svg>` with its body;
  - attributes are kept in order;
  - an unknown name fails, naming the page;
  - a bare `<!--icon:-->` fails;
  - `CQ:ICONS` becomes a table holding only the listed icons, plus `icon()`;
  - a second `CQ:ICONS` fails;
  - `icons.json` itself: every body parses as SVG elements and no name is duplicated;
  - every page packs: no marker left and no unknown name.
- **Screenshots before and after:** Drive (tank idle) and Settings (each tab) on the fake tank, compared pixel for pixel. The few hand-trimmed icons that change are listed and looked at.
- **Logo:**
  - the N6 laptop and N4 phone checks still pass;
  - a new check line: the WiFi chip's icon changes with `wifi_status` RSSI (−50 → `wifi`, −80 → `wifi-zero`, Drive's rule; corrected in R25.5);
  - the battery icon follows `ts.batt_v` (8.2 V → full, 7.0 V → low; USB → `plug`).
- **Size:** each page is within its budget; the change in gzipped bytes is recorded.
- **On the tank:** all three pages, with a look at each icon. The top-bar battery / WiFi readouts and the sonar update (design-notes §149 open item).

### R25.4 Not in this revision
- An icon font or SVG sprite file served separately (one more request per page, and no gain at this size).
- The 192 px home-screen icon (`png_icon`) stays as it is.

### R25.5 As built (Plan N7, 2026-10-24; design-notes §150)
- **Files:**
  - `scripts/cq_icons.py` (the expander; renamed from `icons.py` by the final review);
  - `scripts/test_icons.py` (21 tests);
  - `web/icons.json` (63 Lucide 0.460.0 icons, ~11.7 KB);
  - `tools/icons/add_icon.py`;
  - `pack_web.py` `assemble_page` (every page);
  - `web/test/icons_check.js`.
  - `fake_tank.py` serves `/`, `/settings` and `/logo` packed, and the Settings camera checks use it.
- **Sizes (gzipped):**

  | Page | Before | After |
  |---|---|---|
  | `/` | 20 016 B | 20 217 B |
  | `/settings` | 22 164 B | 22 921 B |
  | `/logo` | 22 990 B | 24 885 B (budget 26 KB) |

  Bridge flash 44.6 %.
- **Checks:**
  - Node 56/56;
  - the browser checks pass: icons, both Settings camera checks, Logo laptop and phone;
  - before/after screenshots of Drive (3 views) and Settings (4 tabs) are pixel-identical except three icons: AI → `sparkles`, Save & connect → `send`, distance wizard → `ruler`.
- **Rulings while drafting (the plan):**
  1. Settings also gets Drive's Lucide WiFi-strength and battery icons; its CSS bars and hand-drawn battery are gone.
  2. The three hand-drawn icons became the nearest Lucide ones.
  3. Logo's DELETE uses `trash` (as Settings), not `trash-2`.
  4. `pack_web.py` finds the expander without `__file__` (SCons).
  5. The camera checks load the packed page.
  6. Each browser check runs in a fresh browser.
  7. Logo's six markers were committed with Task 4.
- **The final review** (no Critical) changed:
  - **The build now refuses what it can't read:**
    - a marker or `CQ:ICONS` table in any other spelling (`<!-- icon:x -->`, `<!--Icon:x-->`, `/* CQ:ICONS …*/`) or with `<` / `>` in an attribute;
    - `icon()` used without a table;
    - a literal `icon("x")` whose name isn't in the page's table.
  - **`icon()`** logs an unknown name (`console.error`).
  - **The duplicate-name test** can now fail (`object_pairs_hook`).
  - **`add_icon.py`:**
    - refuses a bare `--from` or no names;
    - writes the `source` field from its `VERSION`;
    - prints "replaced" for an icon it overwrites.
  - **Logo and Settings follow Drive's rules exactly:**
    - no WiFi reading = `wifi-zero`;
    - battery full from 7.87 V (70 % on Drive's curve);
    - the battery icon uses a 10-reading average that starts again between USB and the pack;
    - the warning colour comes from the tank's `batt_low` / `batt_critical` flags.
  - **Logo's WiFi chip** starts as `wifi-zero`, not `wifi-off`.
- **Owner's change while fixing:** Settings' Uno chip has the `cpu` icon too, and its battery chip starts with its icon (the same "● text" icons the owner raised).
- **On the tank (owner, 2026-10-24):** "all good". Drive, Settings and Logo all show the Lucide icons, with live battery / WiFi / Uno values.


## R26. The skill server and the drive lease (owner 2026-10-25, revised for Plan Z2a 2026-11-03; spec 8 Revision 2 §4.4, design-notes §191, §197 — built and floor-checked 2026-11-04, design-notes §202)

> Revision 1 (2026-10-25) had `find` / `goto` for `"ball` only. Replaced: the skills `find` / `wander` / `explore` / `setxy`, places relative to the tank, the play area, the server's list of things and names, the new failure reasons. The `/ai` page's data relay is Plan Z2b (R27, later).

### R26.1 What changes
- **The AI engine can register as the skill server.**
  - A client whose hello says `"client": "ai-skills"` becomes the bridge's one skill server (`SkillHub`). A second one gets `nack BUSY`.
  - Its hello registers it with no things. It then sends the things it knows and their everyday names in `skill_things` parts (below; again later when the list changes - teach it a word, Z2b). `SkillHub` keeps the list within fixed bounds (≤ 48 words, ≤ 8 names each, ≤ 24 bytes each over all the parts; more → `nack TOO_BIG`, the old list kept), for the checker (Tank Logo LLD §24.1).
  - While it's connected, Tank Logo's `Caps::ai` is true (from its hello) and `Caps::things` points at the committed list (empty until the first list is complete). The Logo worker copies it under a lock when a check starts (`copyForCheck`).
  - Its close (or the 3 s silent-client rule, §142) ends any skill with "the AI helper stopped answering" (7052).
- **A drive lease lets the skill server drive while a Logo program runs an action word.**
  - Today a `drive_rate` from a second client gets NOT_OWNER, or, from the owner's own fd, ends the program as 7045.
  - The lease is a new, separate path: the program's owner stays the phone that pressed RUN, and the server's `skill_drive` frames feed a new motion primitive, `PrimKind::kSkill`.
  - **Nothing changes on the Uno.** Frames still go out as `DRIVE` (source kAuto) through the safety supervisor. The obstacle brake, stall, battery, tilt, link loss and the child-play limits end a skill exactly as they end a `GO`.
- **The lease is only valid while all of these hold:**
  - the program is running an action word;
  - the server is the one it was given to, with that skill's `id`;
  - `skill_drive` arrives at least every 300 ms (`kRateDeadmanMs`, the same deadman as `drive_rate`).
- **The lease ends at once on:** STOP from any device; the page going away or the program ending; the owner touching the stick; the deadman; the server closing or going silent. The bridge then stops the tank and sends `skill_end {id, why}`.
- **While a lease is held, the server may move the camera** (`cam_set`): `onCamera` treats the lease holder like the driver.
- **Questions need no lease:** `skill_ask` / `skill_answer` work whenever a server is connected; an answer after the runner's 300 ms is dropped.

### R26.2 Messages (`/ws`, JSON)
| Direction | Message | Meaning |
|---|---|---|
| engine → bridge | `{"t":"hello","client":"ai-skills","proto":1}` | register as the skill server (no things in the hello: the WS path holds 200-byte messages) |
| engine → bridge | `{"t":"skill_things","part":i,"of":n,"things":[{"word":"toy","names":["car","racing car"]},…]}` | the list, in parts: 1 ≤ part ≤ of ≤ 48, each frame ≤ 190 B; sent after hello and whenever the list changes (Z2b) |
| bridge → engine | `{"t":"skill_ask","id":n,"q":"see?"\|"howfar","thing":"toy"}` | a question word; answer within 300 ms |
| engine → bridge | `{"t":"skill_answer","id":n,"value":true\|false\|cm}` | `howfar`: cm, −1 if not seen |
| bridge → engine | `{"t":"skill_start","id":n,"skill":"find"\|"wander"\|"explore"\|"setxy", …}` | an action word; the lease is granted with it |
| | `find`: `"thing":"toy"`; `wander`: `"s":30`; `setxy`: `"to":{"fwd_cm":-50,"left_cm":0}`; any: `"area":{"r_m":2,"fwd_cm":-30,"left_cm":0}` | places relative to the tank now, from the bridge's odometry |
| engine → bridge | `{"t":"skill_drive","id":n,"v":%,"yaw_rate":°/s}` | streamed ≤ 20 Hz, ≥ every 300 ms; only during the lease |
| engine → bridge | `{"t":"skill_done","id":n}` / `{"t":"skill_failed","id":n,"reason":r,"thing":"toy"}` | r: `not_found`, `lost`, `outside_area`, `no_way`, `blocked`, `unknown_thing`, `stale` |
| bridge → engine | `{"t":"skill_end","id":n,"why":"stop"\|"deadman"\|"page"\|"owner"\|"ended"}` | the lease ended from the tank's side; the engine stops at once |

- **Parts:** a word may appear again in a later part to add names. `SkillHub` stages the parts in a second `ThingNames` (`add` merges a repeated word; the 48 / 8 / 24 bounds are checked over everything staged so far). Part 1 restarts the staging. A part out of order, `of` changing mid-way, or part > of → `nack BAD_FIELD`; over the bounds → `nack TOO_BIG`; either drops the staging and keeps the committed list. When `part == of` the list is ready and the link task commits it (`tryCommit`: a flip of the live / staging sets, the lock held only for the flip and taken with a 2 ms bound - a busy lock is retried next loop, the link task never waits on a check). A close drops the staging and empties the live list at the next commit.
- A `skill_drive` with a wrong `id`, or with no lease, gets `nack NOT_OWNER`, once per stream (as `streamReject`).
- Rate limits as `drive_rate` (`WsClients::admit`). Unknown fields are ignored, bad ones refused (`nack BAD_FIELD`).

### R26.3 Classes
```mermaid
classDiagram
  class SkillHub {
    <<core, pure>>
    +onHello(fd) Decision
    +onThingsPart(fd, part, of, things) Decision
    +tryCommit(lock) bool
    +onClose(fd) SkillEnd?
    +server() fd?
    +things() ThingNames*
    +ask(id, q, thing) Json
    +start(SkillCall, id, now) Json
    +onAnswer(fd, id, value) Answer?
    +onEnd(fd, id, done|failed, reason) SkillEnd?
    +leaseOk(fd, id, now) bool
    +tick(now) SkillEnd?
    -m_server_fd
    -m_sets[2]: ThingNames (live, staging)
    -m_lease: id, granted_ms, last_drive_ms
  }
  class ThingNames {
    <<fixed arrays>>
    +set(list) bool
    +add(word, names) bool
    +copyFrom(other)
    +resolve(name) word?
  }
  class LinkOwner {
    +onCamera(fd) Decision
    +leaseHolder(fd)
  }
  class MotionService {
    +startSkill(id, now)
    +skillDrive(v, rate, now)
    +endSkill(why)
    -stepSkill(telem, now) MotionOut
  }
  class SkillPushWatch {
    <<core, pure>>
    +reset()
    +commanded(v, w, now)
    +step(telem, dt, now, cpm) bool
    -Track l, r: dir, flip_ms, carry
    -m_push_ms, m_push_fwd, m_min_mm
    -m_slip: SlipWatch
  }
  class MotionController {
    +onSkillDrive(fd, id, v, rate, now)
  }
  class LogoController {
    +setSkillHub(hub)
    +onSkillAnswer(fd, id, value, now)
    +onSkillEnd(fd, id, SkillEnd, now)
    +onClientClose(fd, now)
    +tick(now) runs hub.tick, ghost close
    -ask(action, now)
    -startSkill(action, now)
    -endLease(tell, why, motion, now)
    -skillPrimitiveEnded(end, now)
    -Hooks.start_skill(fd, id, now, why&) bool
    -Hooks.end_skill(EndReason, now)
    -m_skill_id
  }
  class relative {
    <<logo/relative.h, free function>>
    +relative(pose, x_run_mm, y_run_mm) FwdLeft
  }
  SkillHub --> ThingNames
  SkillHub <.. LogoController
  LogoController ..> relative
  SkillHub <.. MotionController : leaseOk
  MotionController --> MotionService
  MotionService --> SkillPushWatch : kSkill only
  LinkOwner <.. SkillHub : lease holder may cam_set
```
- **`SkillHub` (pure, host-tested):** the registration, the things list, the one lease and its deadman.
- **`ThingNames`:** fixed arrays (no heap after start), lower-cased; `resolve` maps a word or any of its names to the word.
- **`PrimKind::kSkill` in `MotionService`:** like `kGo`, but with a turn rate. Same ending rules (brake → blocked, stall, link, deadman 300 ms); `w` is held by the bridge's gyro loop, as in `drive_rate` (R4.4).
  - **As built (Plan Z2a Task 5):** `startSkill(fd, id, now, cpm)` takes the Logo program's phone as `fd` (it holds the body; `MotionLink::keepDriving` checks it) and the lease `id` (the end carries it); `skillDrive(v, yaw_rate_dps, now)` does nothing while no skill runs (a late frame never starts one); `endSkill(why)` ends a running skill only. The spin below 65 °/s is clamped as in `drive_rate`. The Uno's stall / encoder-fault events end it as they end a `GO` (`MotionLink::onEvent`).
  - **A skill's "pushing but not moving"** (the GO's progress rule, rebuilt for turns; `core/skill_push_watch`, `SkillPushWatch`, Task 5 round 4 ruling). Forward travel is measured, not raw counts, and taken conservatively:
    - each track's edges are signed by the direction it was commanded (plain mix L = v - w, R = v + w; 0 keeps the last, as `logo::Odometry`);
    - a track's counts are taken as 0 for 200 ms (`kCoastMs`, round 5; 100 ms let a short spin's reversed tail through before a longer creep) after its commanded direction flips (it may still coast the old way - with motor inertia a spin's coast would otherwise count as forward after every spin → creep change);
    - the frame's forward travel is the **smaller** of the two tracks' (a spin, one track backward, gives ≤ 0); a track's forward counts are summed until the other's match them (a slow creep's edges arrive one track at a time - no per-frame truncation), and a backward track, a coasting track or a frame that does not push drops the unmatched counts (one spin's forward track is never matched with the opposite spin's);
    - a frame **pushes** when the frame before it sent `v > 0` (the counts it carries come from that command). This pairing assumes one frame of latency: with an instant motor plus extra delay and one-frame pulses the counts land on the wrong frames, which can give a false blocked (the safe side);
    - pushing time is accumulated across stretches (no snapping, no rebase); when it passes `kMoveStallMs` with less than 1 cm of net forward travel and the **nearest** sonar distance over the window within 25 cm, the skill ends blocked (else the window restarts). The sonar's own change is not used (turning changes it);
    - a not-pushing stretch (standing, a spin, backing) adds nothing, and one lasting `kMoveStallMs` forgets the window;
    - what the tests pin (`test_motion`, a causal motor model: each track's speed follows the command by a follow factor alpha per 20 ms frame, after 0-2 extra frames of delay). All of these end blocked by 1.56 s (measured 1.54 s, the first pushing window), with a v 1 / 90 °/s spin against a stalled v 40 creep 16 cm from a wall:
      - equal halves of 150 / 200 / 300 ms at alpha 0.3 (no extra delay) and at alpha 0.5 with 1 frame of delay;
      - equal halves of 60 / 150 ms with the spin direction alternating, at alpha 0.3;
      - a short spin of 60 / 100 ms and a longer creep of 140 / 260 / 380 ms, at alpha 0.2 with 1 or 2 frames of delay and alpha 0.3 with 2, with one or both spin directions.
    - Also pinned, none of which ends: a pulsed real creep (3 cm/s 200 / 200 ms, 5 cm/s 20 / 20 ms, at alpha 0.3 and with an instant motor), a pure spin (v 0) and a slow straight creep whose edges come one track at a time. A motor slower than alpha 0.2 (more than ~5 frames to follow) is outside what the tests pin;
    - accepted cost: a tight arc near a wall (the inner track slow or backward) may end blocked (7024, the safe side).
    - The Uno's brake flag ends it at once whatever `v` is (the first frame's flag is ignored, as a GO).
  - `MotionController::onSkillDrive(fd, id, v, rate_ddps, now)` needs `Hooks::lease_ok` (`SkillHub::leaseOk`) **and** a running skill with that id, else `nack NOT_OWNER` once per stream. `startSkill` is refused like a counted Logo motion (OTA busy, body offline, no encoders / encoder fault: UNAVAILABLE). A skill's end reaches the program through `logo_end` (kind `kSkill`, `id` = the lease); `primitive_done` names it `"prim":"skill"`. The owner's stick (`drive_rate` on the program's fd) ends it as `kOwnerCommand`, which `logo_event` turns into 7045.
  - A skill cannot back out of a brake inside itself: the Uno's brake flag ends it (blocked) whatever `v` is, and the engine then starts a new word.
  - The slip watch (R21, its own `SlipWatch` inside `SkillPushWatch`) runs on a pushing-time clock (pushing frames as above) with the counts of the not-pushing stretches left out, so a pause neither restarts nor dilutes its window (the GO's and MOVE's slip watch is unchanged). Accepted limit: a push shorter than 1.5 s followed by a rest of 1.5 s or more, repeated, is not caught by this rule; the Uno's brake, its stall-by-speed check and the rate loop's stall guard remain. `onSkillDrive` checks the running skill's id before `leaseOk`, so a refused frame never refreshes the hub lease's deadman.
  - `LinkOwner::setLeaseHolder(fd)` / `clearLeaseHolder()`: `onCamera` lets the holder move the camera; it never lets it drive, and its close clears it.

### R26.4 One skill run
```mermaid
sequenceDiagram
  participant P as Phone (/logo, owner)
  participant R as RunController
  participant L as LogoController
  participant H as SkillHub
  participant E as AI engine (skill server)
  participant M as MotionService
  participant U as Uno
  P->>L: logo_run "AREA 2  FIND "car"
  Note over L: checker: "car" -> toy (H.things)
  R-->>L: act skill find toy, area 2 m here (state Skill)
  L->>H: start(find toy, area {2, 0, 0}, id 7) - lease to E
  H->>E: skill_start id 7
  M->>M: startSkill(7)
  loop every ~100 ms
    E->>M: skill_drive id 7 v 50 rate 12 (leaseOk)
    M->>U: DRIVE v, w (kAuto), gyro-held
  end
  E->>H: skill_done id 7
  H-->>L: SkillEnd done
  L->>M: endSkill(done) - STOP to the Uno
  L->>R: onSkillEnd(done) - the program goes on
```
- **As built (Plan Z2a Task 6):**
  - `LogoController` holds the link task's `SkillHub` (`setSkillHub`) and does the hub's side itself (`app/logo_skills.cpp`, host-tested): `skill_ask` from `SkillHub::ask`, `skill_start` after `newId` → the drive primitive → `SkillHub::start`, the places from `logo::relative()` (`logo/relative.h`; `core::FwdLeft` is `logo::FwdLeft`). Its hooks are only the motion side: `start_skill(fd, id, now, why&)` (`MotionController::startSkill` + `LinkOwner::setLeaseHolder(server)`; false with why as `start_motion`: 7021 / 7034) and `end_skill(EndReason, now)` (`clearLeaseHolder` + `MotionController::endSkill`). No server when the word runs → 7052.
  - Before `skill_start` a HOLD goes to the motion layer (it ends a GO; nothing otherwise), since `startSkill` replaces a primitive without its end.
  - **Every end of a live lease goes through one `endLease()`**, once: the hub forgets the lease, `skill_end {id, why}` goes to the server unless the server ended the skill (`skill_done` / `skill_failed`) or closed, the skill's drive ends and the holder loses the camera. The lease id is cleared first, so the skill's own end (which calls back into `onPrimitiveEnd`) is dropped.
  - why: `logo_stop` / STOP / cancel → `stop`; the page's close → `page`; the owner's release, stick or another driver → `owner`; the deadman → `deadman`; everything else (program end, battery, tilt, brake, stall, link) → `ended`.
  - A skill's drive ended by the motion layer: blocked → the runner's `onSkillEnd(kBlocked)` (7024, or `BLOCKED?` goes on); stalled / timeout / diverged 7044, link 7034, encoder fault 7021, not owner 7045, as a move. A STOP / cancel end waits for the `MotionEvent` that `MotionController::end` sends right after it (it tells page from owner from stop); were none to come, the server's frames are refused and the hub's deadman ends the lease.
  - **The lease's deadman ends the program 7052** (the helper stopped answering; ruling, design-notes §197), from the hub's 300 ms or the motion layer's own, whichever fires first in the loop (the other finds no lease): a WiFi drop is only ever seen by the deadman (Review Focus 3). The Uno's own deadman and link loss stay 7034.
  - The server's close: `LogoController::onClientClose(fd)` runs before `DriveController::onClientClose` (`SkillHub::onClose`; a running skill ends 7052 with no `skill_end`). A server reaped as silent without a `kWsClose` (DriveController's ghost path) is seen by `tick()`: the hub's server no longer in `WsClients`.
  - `LogoController::tick()` runs `SkillHub::tick` every loop, after the telemetry step; the link task calls `tryCommit(logoThingsLock())` after it while `commitPending()`, and `logoBindSkillHub(&linkSkillHub())` is called in `setup()` (after `g_wifi.begin`, before the HTTP server and the worker exist).
  - The router: `hello` with `client: "ai-skills"` registers the server (another fd: `nack BUSY`, no welcome); `skill_things` is parsed from a 200-byte copy into a `ThingList` member (never on the link stack): a bad list → `BAD_FIELD`, over a bound → `TOO_BIG`, not the server → `NOT_OWNER`, else `ack`. `skill_drive` counts as a stream (25 / s, as `drive_rate`) and is dropped behind a STOP handled first.
  - The odometry is updated every tick (the 10 Hz is only `logo_pose`'s), and `RunTelem.pose` carries it.
  - `SkillHub`'s server fd is a `Shared<int>` (an atomic that keeps the hub copyable): `copyForCheck` reads it on the worker outside the lock. `logoBindSkillHub(&linkSkillHub())` is called in `setup()` right after `g_wifi.begin`, before the HTTP server and the worker exist.
  - A stream's refusals (`streamReject`) are reported once per stream **per reason**, so a rate-limited server still hears a later NOT_OWNER.

```mermaid
sequenceDiagram
  participant M as MotionController
  participant L as LogoController
  participant H as SkillHub
  participant E as skill server
  participant R as RunController
  alt STOP / cancel / page / owner (MotionController::end)
    M->>L: onPrimitiveEnd(kSkill, kStop | kCancelled) - waits
    M->>L: onMotionEvent(e)
    L->>L: endLease(why = stop | page | owner)
    L->>H: endLease()
    L->>E: skill_end {id, why}
    L->>M: end_skill (holder cleared; the drive already ended)
    L->>R: onMotionEvent(e) - 7040 / 7046 / 7045
  else logo_stop, or another driver (tick: keep lost)
    L->>L: endLease(stop | owner) then the runner ends it 7040 / 7045
  else the motion layer ends the drive (brake, stall, link, deadman)
    M->>L: onPrimitiveEnd(kSkill, reason)
    L->>E: skill_end {id, ended | owner | deadman}
    L->>R: blocked 7024 / stall 7044 / link 7034 / deadman 7052
  else the hub's deadman (tick, after the telemetry step)
    L->>H: tick(now) returns the lease id (lease ended)
    L->>E: skill_end {id, deadman}
    L->>M: end_skill(kDeadman) - STOP
    L->>R: onSkillEnd(kStale) - 7052
  else the server closes (kWsClose) or is reaped silent (tick: not in WsClients)
    L->>H: onClose(fd) returns the lease id
    L->>M: end_skill - STOP (no skill_end: it is gone)
    L->>R: onSkillEnd(kStale) - 7052
  else the program ends any other way (finished, error, battery, tilt, time)
    L->>L: finish(): endLease(ended) before stop_tank
    L->>E: skill_end {id, ended}
  else skill_done / skill_failed (current id, from the server)
    E->>L: onSkillEnd(fd, id, e)
    L->>M: end_skill(kDone | kCancelled) - no skill_end
    L->>R: onSkillEnd(e) - goes on, or 7050-7055 / 7024
  end
```

### R26.5 Tests (host, C++)
- **`test_skill_hub`:**
  - one server only (a second gets BUSY);
  - the things list in parts: staged and committed on the last part, a repeated word merges, out-of-order / changed `of` / too big drop the staging with the committed list kept, a busy lock retried, a close empties it; `copyForCheck` copies inside the lock;
  - ask / answer matching by id; a late answer dropped;
  - `start` builds each skill's message (thing / s / to / area);
  - `leaseOk` only for the holder with the right id;
  - the 300 ms lease deadman;
  - a close ends the lease with 7052.
- **`test_motion`:** `kSkill` sends v and w; the brake ends it as blocked; no `skill_drive` for 300 ms → deadman; STOP ends it; a phone stick during a skill ends the lease and the program (7045).
- **`test_link_owner`:** the lease holder's `cam_set` is allowed during the lease and refused after it.
- **`test_ws_codec`:** the new messages parse; bad fields are refused.
- **`test_logo_controller`:** places relative to the tank (a run point 50 cm behind after `FORWARD 50` → `fwd_cm −50`; after `RIGHT 90` → `left_cm`).

- **As built (Plan Z2a, floor-checked 2026-11-04, design-notes §202):** the things list goes in `skill_things` parts (each ≤ 190 B; the WS path holds 200-byte messages); the lease deadman ends the word 7052 (not 7034); the Uno brake ends a skill as it ends a `GO`; a phone that is not the program's owner is refused (`NOT_OWNER`) - 7045 comes only from the program's own client or the IR remote; a watching drive page no longer stops someone else's run when hidden (R11 amended, design-notes §201).

## R27. The `/ai` page: on the tank, the AI feed from the engine (owner 2026-11-04; spec 8 Revision 2 §4.5, design-notes §197-§199, AI engine LLD §22 — approved 2026-11-04, design-notes §200)

> Plan Z2b. **[Z2b-1]** first (the page's frame, the Play tab, teach a word); **[Z2b-2]** the Room and Inside tabs. The first draft of this section (2026-11-03: an AI inbox on port 82, slots and a relay through the bridge) is replaced (design-notes §199).

### R27.1 What changes
- **The tank serves the page** (`GET /ai`, `web/ai.html`, gzipped like the others). The ☰ menu of the drive page, Settings and `/logo` gains **AI**.
- **The page talks to two places:**
  - **the tank** - its own `/ws` (hello `"client": "ai-page"`): STOP, the buttons' one-line programs with `logo_run` (so the page is the program's owner, and STOP, the lease, 7045 and the errors are Logo's own, R26), telemetry for the status strip. **Everything that moves or stops the tank stays on this path.**
  - **the AI engine** - one WebSocket the engine serves on the laptop (`ws://<laptop>:8770/feed`, AI engine LLD §22): the camera with its boxes and depth, the sentences, Why?, the things list, teach a word; [Z2b-2] the map, the home, memory, achievements, health, the timeline. Nothing on it can drive the tank.
- **The bridge tells the page where the engine is:**
  - the engine's hello gains `"page": {"port": 8770, "proto": 1}`; the bridge takes the engine's address from its `/ws` socket (`getpeername`) - no IP is ever typed;
  - to each `ai-page` client, on its hello and whenever it changes: `{"t":"ai_at","url":"ws://192.168.1.23:8770/feed","proto":1}`; `{"t":"ai_at","url":null}` when the skill server closes;
  - the bridge never connects to the engine's port itself.
- **Learning [Z2b-1]:** the engine sends `{"t":"skill_learning","on":true|false}` on its `/ws` around a teach. `SkillHub::learning()` becomes `Caps::ai_learning`: the checker gives **7056** for any AI word while it is on (Tank Logo LLD §24.4); a `skill_start` that races it is answered `skill_failed reason:"learning"` → 7056. The server's close clears it.
- **The ☰ menu's AI item always opens `/ai`** (design-notes §200); the older Settings AI address (`ai_url`, `app_set`, R13.1) is removed (owner, 2026-11-04).
- **`logo` clients get `ai_at` too** (Plan C1, Tank Logo LLD §30: the `/logo` camera's AI layer); the game events stay `ai-page` only.
- **`ai_at` is sent on a change of `SkillHub::pageUrl()`, checked once per link loop**, so every way the server's socket ends (a close, a ghost, the 3 s silent rule) gives `url:null`.
- **Nothing else on the tank changes:** no new port, no stream viewer taken (the camera comes from the engine), the `/ws` and lwIP budgets as today (the page is one `/ws` client of four).

### R27.2 Messages (`/ws`)
| Direction | Message | Meaning |
|---|---|---|
| engine → bridge | `hello` … `"page":{"port":8770,"proto":1}` | the engine serves the AI feed there |
| page → bridge | `{"t":"hello","client":"ai-page"}` | an `/ai` page |
| bridge → page | `{"t":"ai_at","url":"ws://…:8770/feed"\|null,"proto":1}` | where the AI feed is (null: no AI helper) |
| engine → bridge | `{"t":"skill_learning","on":true}` | around a teach |
| page → bridge | `logo_run`, `stop`, … | as `/logo` and the drive page |

### R27.3 Classes
```mermaid
classDiagram
  class SkillHub {
    +onHello(fd, client, things, page) Decision
    +pageUrl() str?
    +learning() bool
    +onLearning(fd, on)
    -m_server_ip
    -m_page_port, m_page_proto
    -m_learning
  }
  class AiPages {
    <<core, pure>>
    +onHello(fd, client)
    +onClose(fd)
    +announce(url, proto) Out[] : ai_at to each page
  }
  class Checker { +Caps.ai_learning -> 7056 }
  class WebRoutes { +GET /ai }
  AiPages ..> SkillHub : url on change
  Checker ..> SkillHub : learning
```
- **`SkillHub`** keeps the engine's address and page port from its hello (a port outside 1024-65535 or a missing `page` → no URL, the page shows "AI helper without a page"); `learning` is set only by the server's fd and cleared on its close.
- **`AiPages`** (pure, host-tested): which `/ws` clients are `/ai` pages, and the `ai_at` text for them, sent on hello and on each change of the URL. It lives in `link_task` with the other `/ws` handling.

### R27.4 The page (`web/ai.html`)
- **Look (design-notes §204, replaces the mock-up below):** the Stitch laptop screen `docs/design/stitch/21-ai-desktop-v1.png` - camera card left, thinking and play right; on a phone the same in one column, thinking first. Only real readouts.
- **Two looks (design-notes §206):** every colour, font, radius and effect is a CSS variable on `:root`; `[data-theme="play"]` gives the Stitch "Sunny Play" values, the default set the Phosphor Cockpit. A few lines in `<head>` set `data-theme` before drawing (`localStorage` `cq_theme`, else Sunny for `(pointer: coarse)` and the cockpit otherwise); the header palette button before STOP flips and remembers it. STOP stays solid red in both. Checked by `web/test/theme_check.js`.
- **Look and frame:** the mock-up `docs/design/ai-page-mockup.dc.html` (Phosphor Cockpit tokens, corner-bracket cards, the drive page's STOP top right on every tab, six status chips, a segmented tab bar). Icons from `web/icons.json` (R25).
- **Modules, plain JS in one file** (as `logo.html`):
```mermaid
classDiagram
  class Tank {
    +connect() : /ws, hello ai-page, pings
    +stop()
    +send(msg) bool
    +on(t, fn) : telemetry, ai_at, logo results
  }
  class Feed {
    +open(url) : the engine's /feed, retry every 2 s
    +on(t, fn) : status, why, things, rep, frames
    +send(msg) : teach, ...
    -proto check : "please update" on a mismatch
  }
  class Run {
    +run(line) : logo_run on Tank
    +onResult(fn) : done / error words, I ran
  }
  class Camera {
    +views : objects, layer
    +layer(name) : depth, later more
    -state
  }
  class Play {
    +face(mood)
    +find(thing, area) / wander(s) / explore()
    +teach(word, names)
    +say(text) : speechSynthesis
    +why()
    +picture() : save the frame on the phone
  }
  class Header { +stop() +chips(telemetry, status) +tabs() }
  Play --> Run
  Play --> Camera
  Play --> Feed : why, things, teach
  Camera --> Feed : frames
  Camera ..> Tank : fallback stream
  Header --> Tank : stop, telemetry
  Header --> Feed : status
  Run --> Tank
  Tank ..> Feed : ai_at gives the url
```
- **`Camera` - one feed, two views [Z2b-1]:** each frame from the engine carries the camera picture, its boxes and its depth together (AI engine LLD §22.2). The page decodes the picture once (`createImageBitmap`) and draws it twice: **view 1** the picture with the boxes and names; **view 2** the same picture under a layer from a picker - **depth** (60 % over the picture) in Z2b-1, more layers later. The two views always show the same moment. The frames are data, not a cross-origin image, so a picture can be saved.
- **The camera's states:**
```mermaid
stateDiagram-v2
  [*] --> NoAI
  NoAI --> Engine : ai_at url, feed open
  Engine --> NoAI : feed closed / ai_at null
  NoAI --> TankStream : the tank's own :81 stream (view 1 only, no boxes)
  TankStream --> Engine : feed open
```
  - Without the AI helper the page still loads: STOP, the status strip from telemetry, the tank's own camera (if a viewer slot is free) and "AI helper not running - start `cq-drive serve`".
- **`Play` [Z2b-1]:** the face (mood from status), Find / Wander / Explore, the thing picker (the things list) and a typing box (known → runs; unknown → "I don't know what a … is" with **teach it** for an adult: word, everyday names, confirm; refused while a program runs on this page), what I'm thinking (`say`, spoken once per new sentence, a mute toggle), Why?, take a picture (saved on the phone only).
- **`Room`, `Inside` [Z2b-2]:** spec 8 §4.5, on the same feed.

### R27.5 Tests
- **Host (C++):**
  - `test_skill_hub`: the hello's `page` kept with the peer address; a bad or missing port → no URL; `skill_learning` only from the server, cleared on close; `skill_start` while learning answered `learning`;
  - `test_ai_pages`: `ai_at` on an `ai-page` hello and on each change, none to other clients, `null` on the server's close; the text exact;
  - `test_ws_codec`: `skill_learning`, the hello's `page` parse; bad fields refused.
- **On the stand (Plan Z2b-1):** the page from the tank on the owner's phone opens the engine's feed (macOS asks once to allow incoming connections); both views move together; STOP from the page while the feed runs (ack as today, ~20 ms); the laptop's WiFi off → the page keeps STOP and telemetry, the feed reconnects after.

## R28. Two looks on every page: Sunny Play and the cockpit (owner 2026-11-04; design-notes §206-§207 — built 2026-11-04, Plan Sunny)

### R28.1 What changes
- Every page (`/`, `/logo`, `/settings`, `/help`, `/ai`) shows either the Phosphor Cockpit (each page's own `:root`, unchanged) or **Sunny Play** (Stitch design system `assets/9779248838636593021`), chosen once per device.
- Shared, put in at build time: `web/theme.css` (only `:root[data-theme="play"] { … }`; the part before the first `/* pages: … */` line goes to every page, each `pages:` section only to the pages it names; a `</style` in it fails the build) and `web/theme.js` (`cqTheme`; it also sets the phone's browser-bar colour, `meta theme-color`, to the look's `--bg`). `scripts/pack_web.py` replaces `<!--CQ:THEME-->` in each page's `<head>` with `<style>theme.css</style><script>theme.js</script>`; a page without the marker fails the build.
- Canvas drawings read their colours from CSS variables through `cqTheme.colour(name)` and redraw on the `cqtheme` event.
- The switch: a palette button in the `/settings` and `/ai` headers, a LOOK item in the ☰ menu of the drive page and of `/logo` (as built: a header button wrapped `/logo`'s title on a phone); `/help` has none.

### R28.2 Classes

```mermaid
classDiagram
  class cqTheme {
    <<theme.js, window.cqTheme>>
    +KEY = "cq_theme"
    +pick(saved: string|null, coarse: bool) string
    +current() string
    +flip() string
    +colour(name: string) string
  }
  class PackWeb {
    <<scripts/pack_web.py>>
    +assemble_theme(project) str
    +with_theme(text, project, page) str
    +THEME_MARKER = "<!--CQ:THEME-->"
  }
  class Page {
    <<basic_drive / logo / settings / help / ai .html>>
    :root cockpit values
    <!--CQ:THEME--> in head
    draw() uses cqTheme.colour
    on cqtheme: redraw
  }
  class ThemeCss {
    <<theme.css>>
    :root[data-theme=play] Sunny values
  }
  PackWeb ..> ThemeCss : inlines
  PackWeb ..> cqTheme : inlines
  Page --> cqTheme : flip, colour
  ThemeCss ..> Page : overrides its variables
```

- `pick(saved, coarse)`: `saved` when it is `"play"` or `"cockpit"`, else `"play"` if `coarse` else `"cockpit"`.
- On load (in `<head>`, before the body is drawn): `data-theme` on `<html>` = `pick(localStorage cq_theme, matchMedia("(pointer: coarse)").matches)`; storage errors (private mode) count as nothing saved.
- `flip()`: sets the other look, saves it (errors ignored), dispatches `window` event `cqtheme`, returns the new look.
- `colour(name)`: `getComputedStyle(document.documentElement).getPropertyValue(name).trim()`.

### R28.3 Flip

```mermaid
sequenceDiagram
  actor Child
  participant Btn as palette button / LOOK item
  participant T as cqTheme
  participant H as <html data-theme>
  participant LS as localStorage
  participant C as page canvas code
  Child->>Btn: tap
  Btn->>T: flip()
  T->>H: data-theme = other look (CSS repaints)
  T->>LS: cq_theme = look
  T-->>C: event cqtheme
  C->>T: colour("--ui") ...
  C->>C: redraw
```

### R28.4 Rules
- No variable name means two things: `/ai`'s `--line` becomes `--tint` and its `--ui` (a font) `--font`; the drive page's `--edge` (the safe-area inset) `--inset`. Code text (`/logo` editor, `/help`) uses `--code-font`, fixed-width in both looks.
- Every colour in a page's CSS is a variable; every canvas colour comes from `colour()`. `theme.css` sets a Sunny value for each variable any page uses.
- STOP: solid red in both looks. Layout, words and behaviour: identical in both.

### R28.5 Tests
- `scripts/test_theme_pack.py` (unittest): the marker is replaced in every page; a missing marker fails the build naming the page; `</` in theme.js never closes its `<script>`.
- `web/test/theme.test.js` (node): `pick`.
- `web/test/look_check.js` (Playwright on `fake_tank.py`): each page in the cockpit has the same computed colours, shadows and fonts, element by element, as the commit before the change (5521b22, served by a second stand-in on :8766; a socket that never connects and clean storage, so live state cannot differ); each page in Sunny has the cream background and red STOP; the choice made on one page holds on the others; the canvases' colours change on a flip; no sideways scroll at 390 px.

## R29. One top bar on every page (owner 2026-11-04; design-notes §208 — built, R29.6)

### R29.1 What changes
- `<!--CQ:BAR-->` in each page (`/`, `/logo`, `/settings`, `/help`, `/ai`) is replaced at build time by `scripts/pack_web.py` with `<style>bar.css</style>` + `web/bar.html` (the three buttons and the menu) + `<script>bar.js</script>` (every `</` in the script written `<\/`). A page without the marker fails the build.
- The three buttons: `#lookBtn` (palette icon, "change the look"), `#menuBtn` (menu icon, "menu"), `#stop` (hand icon + STOP). The menu: `#cqMenu`, five links `a[data-page]` for `/`, `/logo`, `/ai`, `/settings`, `/help`, each an icon, a name and a short line; `#cqDim` behind it.
- Each page keeps its own STOP handler on `#stop` (Drive, `/logo`, `/ai` unchanged; new in `/settings`; `/help` through `cqBar.stopOnce()`).
- Removed: "< DRIVE" links, the drive page's `#menuSheet` and `menuBtn` chip, `/logo`'s `#mbtn` and `nav#menu`, the LOOK items, the `/ai` and `/settings` `#themeBtn` (now `#lookBtn`).

### R29.2 Classes

```mermaid
classDiagram
  class cqBar {
    <<bar.js, window.cqBar>>
    +PAGES : [path, name, line, icon] x5
    +here(path) string
    +open() void
    +close() void
    +isOpen() bool
    +stopOnce(url, done) void
  }
  class cqTheme {
    <<theme.js, R28>>
    +flip() string
  }
  class Page {
    <<each page>>
    <!--CQ:BAR--> in its top bar
    #stop click: its own stop()
    on "cqmenu": close its own sheets
  }
  class PackWeb {
    +with_bar(text, project, page) str
    +BAR_MARKER = "<!--CQ:BAR-->"
  }
  PackWeb ..> cqBar : inlines bar.html, bar.css, bar.js
  cqBar --> cqTheme : #lookBtn click
  Page --> cqBar : stopOnce (help only)
  cqBar ..> Page : event cqmenu (menu opened)
```

- `here(path)`: the menu entry for a path (`/` for the drive page); that entry gets `aria-current="page"`.
- `open()` shows `#cqMenu` and `#cqDim`, dispatches `window` event `cqmenu`; `close()` hides both; a tap on `#cqDim`, Esc, or `#menuBtn` again closes. STOP stays above the dim layer (z-index), as R13.1.
- `stopOnce(url, done)`: `new WebSocket(url)`, on open `hello` (client `"help"`), `stop`, `logo_stop`; `done(true)` on the first `ack`, `done(false)` on error or after 2 s; the socket is closed either way.

### R29.3 STOP from Help

```mermaid
sequenceDiagram
  actor Child
  participant H as /help #stop
  participant B as cqBar.stopOnce
  participant T as bridge /ws
  Child->>H: tap STOP
  H->>B: stopOnce(ws://host/ws)
  B->>T: open, hello, stop, logo_stop
  T-->>B: ack
  B->>B: close socket
  B-->>H: done(true) -> "Stopped"
  Note over B,T: no ack in 2 s or socket error: close, done(false) -> "Couldn't reach the tank - use another STOP"
```

### R29.4 Rules
- Same order (🎨, ☰, STOP), same height (44 px), top right, on every page and in both looks; STOP solid red.
- A page never adds its own menu, look switch or back link.
- The drive page's hide-STOP and latch rules (§201, R11) and `/logo`'s and `/ai`'s program stop are untouched.

### R29.5 Tests
- `scripts/test_bar_pack.py`: the marker becomes the style, markup and script on every page, once; a page without it fails naming the page; nothing in bar.js closes its `<script>`.
- `web/test/bar.test.js` (node): `here()` for each path and an unknown one; `stopOnce` with a fake socket - ack → true and closed; error → false; silence → false after 2 s (fake timer), closed.
- `web/test/bar_check.js` (Playwright on `fake_tank.py`): on each page at 390 px and 1440 px the three are in one row, in order, at the top right, the same height; the title on one line; the menu has the five entries in order with the current one marked; 🎨 flips and the choice holds on the next page; STOP sends `stop` on each page (Drive, `/logo`, `/ai` as before; Settings `stop` + `logo_stop`; Help through a socket it opens and then closes); no sideways scroll; `hide_stop_check`, `ai_check`, `browser_check`, `browser_check_wide`, `camera_centre_check`, `camera_tuning_check`, `look_check` (Sunny parts updated to `#lookBtn` and the shared menu) still pass.

### R29.6 As built (Plan Top Bar, 2026-11-04)
- `cqBar.here(path)` returns the menu entry `{path, name, line, icon}` or `null` (R29.2's "string" was shorthand).
- Colours: `bar.css` uses `--bar-ink`, `--bar-sub`, `--bar-bg`, `--bar-edge`, `--bar-sheet`, `--bar-dim`, `--bar-stop`, `--bar-stop-ink`, `--bar-stop-edge`, `--bar-stop-glow`, `--bar-r`, `--bar-font`, defaulting under `:where(:root)` to the shared R28 names (`--ui`, `--dim`, `--panel`, `--edge-c`, `--dim-layer`, `--danger`, `--stop-ink`, `--r`, `--mono`); `/ai` and Drive map them to their own names in their `:root`.
- Stacking: `#cqDim` (z 1000) and `#cqMenu` (z 1003) are moved to `<body>` as the bar's script runs (mid-parse, so later page elements follow them; the z-index decides); while the menu is open `<html>` has `cq-open` and the page's bar container (class `cqhost`: each page's header, Drive's `.rchips`) rises to z 1002, so STOP stays bright and live above the dim layer. The menu is a `div role="navigation"`.
- Esc: `bar.js` closes the menu and lets the key go on, so `/logo`'s Esc still stops (closing the menu too). `/logo`'s other keys (Ctrl+Enter, F10, Ctrl+S) do nothing while the menu is open (`sheetOpen()` counts it).
- Final review fixes: `stopOnce` reports success only on the ack of the stop itself (id 1; a `logo_stop` ack or a nack waits out the 2 s and reports failure); STOP closes the menu (its answer is never under the dim layer); `pageshow` closes it (iOS Back restores pages as left); opening the menu focuses its first entry and closing it from inside returns focus to ☰; the menu's height also uses `100dvh` (iOS browser bars); `/settings` defines its cockpit `--dim-layer`.
- Settings: STOP sends `stop` + `logo_stop` on its socket; with the socket down, `cqBar.stopOnce` and a toast. Help: "Stopping…" at once, then "Stopped" or "Couldn't reach the tank - use another STOP" in `#stopMsg`, a second row of the sticky header (seen wherever STOP is pressed); only the latest press's answer is shown.
- Drive below 1000 px: `.rchips` is a column (the three on top, [🔈][STICK] under them), `.dist` starts at 104 px.
- `pack_web.py`: the marker is required on every page; `/logo` budget 30 KB.

```mermaid
classDiagram
  class cqBar {
    <<bar.js>>
    +PAGES
    +here(path) entry or null
    +open() void
    +close() void
    +isOpen() bool
    +stopOnce(url, done, opts) void
  }
  class BarCss {
    <<bar.css>>
    :where(:root) --bar-* defaults
    .cq-open .cqhost z 1002
    #cqDim z 1000, #cqMenu z 1003
  }
  class PageRoot {
    <<a page's :root>>
    --bar-* mapped to its own names (/ai, Drive)
  }
  class PageHost {
    <<.cqhost: header or Drive .rchips>>
    holds #lookBtn #menuBtn #stop
  }
  BarCss --> PageRoot : reads --bar-*
  cqBar --> PageHost : html.cq-open raises it
```

## R30. One status strip on /ai, /logo and /settings (owner 2026-11-04; design-notes §209 — built, R30.5)

### R30.1 What changes
- `<!--CQ:STRIP-->` in `/ai`, `/logo` and `/settings` becomes `<style>strip.css</style>` + `web/strip.html` + `<script>strip.js</script>` (`pack_web.with_strip`, same rules as `with_bar`: `</` escaped, a page that uses `cqStrip` without the marker fails the build).
- Chips (ids): `#cBatt` (`.cell` + `#battFill`, `#battTxt`), `#cAi`, `#cFps` (hidden unless the page calls `cqStrip.showFps()`), `#cHdg`, `#cPos`, `#cSpd`, `#cWifi`, `#cUno`, in that order.
- Removed: `/logo`'s and `/settings`'s `#cBatt` / `#cWifi` / `#cUno` chips and their code; `/ai`'s chip markup and battery code; `ai.js`'s `battPct` / `battState` / `BattMean` and `logo.js`'s `wifiIcon` / `batteryIcon` / `BattMean` / `battWarn` move to `strip.js` with their tests.

### R30.2 Classes

```mermaid
classDiagram
  class cqStrip {
    <<strip.js, window.cqStrip>>
    +battState(v, flags) usb, pct, level
    +BattMean(n)
    +wifiText(mode, rssi) icon, text, warn
    +posText(x_m, y_m) string
    +tank(m) void
    +linkDown() void
    +aiHelper(on) void
    +pose(x_m, y_m) void
    +fps(n) void
    +showFps() void
  }
  class AiPage {
    <<ai.html>>
    tank socket -> cqStrip.tank(m)
    feed open/closed -> cqStrip.aiHelper(on)
    engine pose -> cqStrip.pose
    frames each s -> cqStrip.fps
  }
  class LogoPage {
    <<logo.html, settings.html>>
    tank socket -> cqStrip.tank(m)
    socket closed -> cqStrip.linkDown()
  }
  class PackWeb {
    +with_strip(text, project, page) str
    +STRIP_MARKER
  }
  PackWeb ..> cqStrip : inlines strip.html, strip.css, strip.js
  AiPage --> cqStrip
  LogoPage --> cqStrip
```

- `tank(m)`: `ts` → battery (`BattMean` of 10, `battState`), UNO from `flags` / `uno`; `tf` → HDG (`yaw`), SPEED (`max(|spd_cmd|)` %); `welcome` → UNO; `wifi_status` → WIFI; `ai_at` → AI HELPER (only when the page has not called `aiHelper()` itself: /ai owns that chip); `ev` `logo_pose` → POS (cm → m).
- `linkDown()`: WIFI "RECONNECTING" (warn), battery "NO TANK", UNO "--".
- Colours: the strip owns `--strip-*`: /ai's cockpit values as `:where(:root)` defaults in strip.css, /ai's Sunny values in theme.css's shared block, so it computes the same on every page.

### R30.3 Sequence (a message on /logo)

```mermaid
sequenceDiagram
  participant T as bridge /ws
  participant L as /logo onMessage
  participant S as cqStrip
  T->>L: {"t":"ts","batt_v":7.9,"flags":[]}
  L->>S: tank(m)
  S->>S: BattMean.push, battState -> 82 %, cell 17 px
  T->>L: {"t":"ev","kind":"logo_pose","x_cm":30,"y_cm":50}
  L->>S: tank(m)
  S->>S: POS 0.3,0.5
  Note over L,S: socket closed -> linkDown(): WIFI RECONNECTING, NO TANK
```

### R30.4 Tests
- `web/test/strip.test.js` (node): `battState` / `BattMean` (moved from `ai.test.js`), `wifiText` and the battery-icon rules (moved from `logo.test.js`), `posText`, `tank()` routing with a fake DOM-free sink.
- `scripts/test_strip_pack.py`: the marker becomes the strip once (built /ai); no id twice on the built /ai, /logo, /settings; a page using `cqStrip` without the marker fails; nothing in `strip.js` closes its `<script>`.
- `web/test/strip_check.js` (Playwright): on `/ai`, `/logo` and `/settings` at 390 and 1440 px (and 1024 / 1280 / 1600 for the place) the same chips in the same order and the same computed look (fps only on `/ai`); fake `ts`, `tf`, `wifi_status`, `ai_at`, `logo_pose` messages fill them; a dropped socket shows RECONNECTING. `browser_check_wide` (its battery / WiFi icon lines move to the strip's look), `ai_check`, `look_check`, `bar_check` still pass.

### R30.5 As built (Plan Strip, 2026-11-04)
- `view.ai` starts `null` ("AI HELPER --", no warn colour): the bridge sends `ai_at` only to `ai-page` clients (R27.1), so /logo and /settings show it unknown until the owner decides whether every page gets `ai_at`. `aiHelper()` (/ai's feed) owns the chip once called.
- `pose()` owns POS once called (/ai, the engine); a program's `logo_pose` then leaves it. `linkDown()` also clears HDG, SPEED, POS.
- Classes inside the strip are `sc`, `sdot`, `scell`; `.cqstrip` sets its own colour and font, so a page's `.dot` / `.cell` / inherited text never reach it.
- Place (owner): 900 px and wider - the strip on the first line between the title and the top bar (`flex: 1 1 0; min-width: 0`, wrapping inside its space; the page's `.cqbar` is `align-self: flex-start`, so the three stay at the top right); a phone - its own line under the title, from the left. Chips are `flex: none`; an unknown AI HELPER has a hollow dot.
- Settings' camera frame-rate control is `cFpsCap` (the strip's `cFps` had hidden it).

## R31. One link for every page, in model / view / controller (owner 2026-11-04; design-notes §210 — built, R31.7)

### R31.1 What changes
- **Packing first (R31.5):** after every part and the icons, `pack_web.py` removes whole-line `//` comments inside
  `<script>` and `/* ... */` comments inside `<style>`; `<pre>`, strings and trailing comments are left alone. A unittest
  runs `node --check` on every script of every packed page. `assemble_logo` escapes `</` like the other parts.
- New shared parts (inlined like R29 / R30): `web/tank_model.js` (**TankModel**, pure), `web/link.js` (**cqLink**).
  `web/strip.js` becomes the strip's **view** of a TankModel. `web/drive.js` (**DriveModel**, pure) for the drive page,
  inlined at `<!--CQ:DRIVE_JS-->` as logo.js is.
- `cqBar.onStop(fn)` wires the STOP button the same way everywhere: `pointerdown` (with `preventDefault`) and `click`
  with `detail === 0` (keyboard), one call per press.
- Every page's own connect / send / ping / reconnect code goes; each page calls `cqLink.open({...})` once.

### R31.2 Classes

```mermaid
classDiagram
  class TankModel {
    <<model, tank_model.js>>
    +state : link, you, owner, ownerClient, batt, ai, fps, hdg, pos, spd, wifi, uno
    +apply(msg) bool
    +linkUp() void
    +linkDown() void
    +aiHelper(on) void
    +pose(x_m, y_m) void
    +fps(n) void
    +on(fn) void
  }
  class DriveModel {
    <<model, drive.js>>
    +mightDrive(s) bool
    +releasesLatch(cmd) bool
  }
  class cqLink {
    <<controller, link.js>>
    +open(opts) Link
  }
  class Link {
    +send(msg) bool
    +isOpen() bool
    +stop(msgs, say) void
  }
  class cqBar {
    <<controller and view, bar.js>>
    +onStop(fn) void
    +stopOnce(url, done) void
  }
  class StripView {
    <<view, strip.js>>
    +bind(model) void
  }
  class Page {
    <<each page: its own model and views>>
  }
  cqLink --> Link : returns
  Link --> TankModel : apply(msg), linkUp, linkDown
  TankModel ..> StripView : on(change)
  Page --> cqLink : open({client, onMessage, onOpen, onClose, onHide})
  Page --> cqBar : onStop(page stop)
  Link ..> cqBar : stopOnce when the link is down
  Page --> DriveModel : the drive page only
```

- `cqLink.open(opts)`: `opts.client` (the hello name: `basic-drive`, `logo`, `ai-page`, `settings` - the bridge keys
  on `ai-page`, R27.1), `opts.model` (a TankModel, optional), `opts.onMessage(m)`, `opts.onOpen()`, `opts.onClose()`,
  `opts.onHide()` (called before the link closes when the page is hidden - the drive page's STOP, §201),
  `opts.retryMs` (first backoff: 1000 on the drive page, 500 elsewhere, as now), `opts.env` (WebSocket, timers, clock,
  document - for the node tests).
- Behaviour, the same on every page: no link while hidden (§77); hello on open; ping every 1 s; a link with nothing
  received for 4 s is closed and counted down (R11 review M8, now everywhere); reconnect doubling to 5 s; shown again:
  backoff reset and connect; `wifi_status` asked on open and every 10 s.
- `link.stop(msgs, say)`: when open, sends `msgs` (each page's own list, unchanged: Drive `stop`; /logo, /ai, /settings
  `stop` + `logo_stop`); when not, `cqBar.stopOnce(url, ...)` and `say(text)` with "Stopped" / "Couldn't reach the tank -
  use another STOP".
- `TankModel.apply(m)` is the strip's former `tank()` (R30.5 rules kept: `ai` null until known, `aiOwned`, `posOwned`,
  `linkDown` clears HDG / SPEED / POS) plus `welcome` (`you`) and `control_changed` (owner).
- `DriveModel.mightDrive(s)` is §201's rule (`driveTimer` running, a stick held, or the owner none / unknown / this page);
  `releasesLatch(cmd)` is R6's (`stop`, or `drive` 0 / 0).

### R31.3 Sequences

```mermaid
sequenceDiagram
  participant T as bridge /ws
  participant L as cqLink
  participant M as TankModel
  participant V as StripView
  participant P as page
  T->>L: {"t":"ts","batt_v":7.9}
  L->>M: apply(msg)
  M-->>V: changed
  L->>P: onMessage(msg)
  Note over L: nothing received for 4 s
  L->>L: close, back off
  L->>M: linkDown()
  M-->>V: changed (RECONNECTING)
  L->>P: onClose()
```

```mermaid
sequenceDiagram
  actor U as user
  participant B as cqBar.onStop
  participant P as page stop()
  participant L as Link
  participant T as bridge /ws
  U->>B: touch STOP (pointerdown)
  B->>P: fn()
  P->>L: stop([stop, logo_stop], say)
  alt link open
    L->>T: stop, logo_stop
  else link down
    L->>T: stopOnce: hello, stop, logo_stop (own socket)
    L-->>P: say("Stopped" / "Couldn't reach the tank - use another STOP")
  end
```

### R31.4 Rules
- No view sends to the tank; no model touches the DOM; a page keeps its own rules (Drive's §201 hide-STOP and R6 latch,
  /logo's run bar and Esc, /ai's feed) - only the plumbing moves.
- Budgets are not raised (R31.5 makes the room); a raise needs the owner's yes, recorded in the design notes.

### R31.5 Packing: comments out
- After `with_theme`, `with_bar`, `with_strip`, the new parts and the icons (they read `/* pages: */` and `/*CQ:ICONS*/`):
  in each `<script>...</script>` a line whose first non-blank characters are `//` is removed; in each
  `<style>...</style>` every `/* ... */` is removed. Nothing else changes.
- `test_pack_comments.py`: every packed page's scripts pass `node --check`; a `//` inside a string (`"ws://"`, `"// x"`)
  and a `<pre>` survive; each page gets smaller.

### R31.6 Tests
- Node: `tank_model.test.js` (moved from strip.test.js, plus welcome / owner), `link.test.js` (fake socket, timers and
  document: hello, ping, 4 s silence, backoff 500 -> 5 s, hidden = closed and `onHide` first, shown = reconnect,
  `wifi_status` every 10 s, `stop` open / down), `drive.test.js` (`mightDrive` for each owner case of
  `hide_stop_check`, `releasesLatch`).
- Playwright `link_check.js` on each socket page: a silent fake socket is closed and the page reconnects; STOP with the
  link down says "Couldn't reach the tank"; STOP acts on a `pointerdown` that never becomes a click. All existing checks
  still pass.
- Tank (owner, on the stand, tracks off the ground): STOP on each page; on Drive while driving the tracks on the stand.

### R31.7 As built (Plan Link, 2026-11-05)
- `Link` is `{ send, isOpen, busy, stop }`: `busy()` = bytes still queued on the socket (the drive page skips a drive
  command then, review I2). `opts.onConnecting()` is called on each attempt (the drive page shows "wait").
- `link.stop(msgs, say)`: sent on the link when it is up; through `cqBar.stopOnce` - "Stopping…", then "Stopped" or
  "Couldn't reach the tank - use another STOP" - when it is down **or quiet for more than 1.5 s** (a pong is due every
  second; a WiFi drop is only noticed after 4 s of silence, STOP does not wait for that). A WebSocket that throws on
  create leaves a working link that tries again.
- `cqBar.onStop` also closes the menu on the touch (a sliding tap never clicks).
- TankModel takes the owner from `welcome`, `control_changed` and each `ts` (`owner`, `owner_client`).
- The drive page: its WiFi chip comes from the link's `wifi_status` (the `/info` poll is gone) and goes "off" when the link
  is lost; it reconnects after a failed attempt (the old `goOffline` gave up until the page was hidden and shown);
  STOP works from the keyboard and, with the link down or quiet, through its own socket.
- Packing: `strip_comments` refuses what it cannot read safely - a string continued over lines in a script, a `/*`
  inside a CSS string - and the build fails naming it. The strip part carries the model before its view (tested).
- Sizes (gzipped): / 22 197 B, /logo 30 371, /ai 22 860, /settings 29 881, /help 13 930 - no budget raised (before the
  plan: 24 464 / 31 787 / 23 296 / 30 158 / 14 597).
- Final review (opus): no critical; 1 important (STOP into a quiet link) and 8 minor - all fixed, each with a test that
  failed first.


### R31.8 Fix: the drive page's WiFi chip before any link (owner 2026-11-05)
- The chip starts as off (red, `showWifi("off", "bad")`) until the link's first `wifi_status`; R31 had left it a green "-" (the old `/info` poll turned it red). `link_check.js` checks it (a tank out of reach from the first load); `look_check.js` matches the baseline again. `ai_check.js`'s stand-in answers `ping`.

- Flashed over WiFi to the tank (192.168.31.167) 2026-11-05 from 1de3db6; the tank serves the fix on `/`.

### R31.9 The strip's WiFi chip names the WiFi (owner 2026-11-05, design-notes §210)
- `TankModel` keeps `wifi.ssid`; `cqStripView.wifiText(mode, rssi, ssid)`: `home` → the signal bars and the network's name (≤ 10 letters, else 9 + "…"; none → HOUSE WIFI), `ap` / `ap_fallback` → the `radio-tower` icon and TANK HOTSPOT (`ap_fallback` in the warning colour), `connecting` → CONNECTING. The word HOME is gone from the strip (the AI's home spot, `--home`, is another thing). Tests: `strip.test.js`, `tank_model.test.js`, `strip_check.js`.
- Flashed over WiFi to the tank 2026-11-05 from 4088d7d.
- Owner's tank check 2026-11-05 (tank on the floor): STOP on every page, Drive stop / STOP-while-moving / held until the stick is released, WiFi off → OFF in ~4 s and STOP's "Couldn't reach" message, WiFi back by itself, the red chip before the link, the network name on the strip - all pass (design-notes §210).

### R31.10 Every button answers a press (owner 2026-11-15, design-notes §253)

**A - the press look, `cqTheme` (`theme.js` + `theme.css`, every page).** One `pointerdown` listener on the document
(capture, so a button's own handler that calls `preventDefault` - STOP's - cannot hide it) finds the pressed button
with `cqTheme.pressTarget(node)` (the nearest `button`, none when disabled) and gives it the class `cq-press` until
`pointerup` / `pointercancel`, at least `PRESS_MS` = 150 ms in all (`releaseDelay(downMs, nowMs)`); `theme.css`
draws it (scale .96, brightness 1.15). STOP alone has the classic sink instead (`bar.css` `.cqbar #stop.cq-press`:
down 2 px, an inner shadow for its glow, brightness .85 - owner "classic press, only for stop"). A keyboard press
(Enter / Space, a click with `detail` 0) gets 150 ms. CSS `:active` alone is not enough: a phone's browser often does not show it on touch.

**B - STOP's answer, `cqLink.stop(msgs, say)`.** The link keeps the game state from the bridge's `ev` `game` events
(`game`: "off" until one arrives). Link up and trusted: the stops go out (`press:true`) and one answer is pending -
the stop's id and whether the game was `held`. The bridge's `ack` of that id says `"Stopped"`, or `"Game released -
ready to play"` when it was held and a `game` "off" event came before the ack (the bridge ends Held in the stop's own
handler and acks after the body has stopped). No ack in `ACK_WAIT_MS` = 2000: the own-socket stop as when the link
is down. A newer press replaces a pending one. `say(text, ok)` is the page's own message place.

```mermaid
classDiagram
    class cqTheme {
        +PRESS_MS: 150
        +pressTarget(node) Element|null
        +releaseDelay(downMs, nowMs) number
        +pick(saved, coarse) string
        +flip() string
    }
    class cqLink {
        +open(opts) Link
    }
    class Link {
        -game: string
        -pending: id, held, say, released
        +stop(msgs, say)
        +send(msg) bool
    }
    cqLink --> Link
```

```mermaid
sequenceDiagram
    participant P as page (STOP)
    participant L as cqLink
    participant B as bridge
    P->>L: stop([stop id n, logo_stop], say)
    L->>B: stop id n press:true, logo_stop
    B-->>L: ev game state off (was held)
    B-->>L: ack id n
    L->>P: say("Game released - ready to play", true)
    Note over L,B: no ack in 2 s: stopOnce through its own socket, "Stopping…" then its answer
```

Tests (Node): `theme.test.js` - `pressTarget` finds the button from a child, none for a disabled button or no button;
`releaseDelay` keeps a quick tap 150 ms and lifts a long press at once;
`link.test.js` - link up: nothing said until the ack, then "Stopped"; held then game off then ack: "Game released -
ready to play"; held and no game off: "Stopped"; no ack in 2 s: the own socket and "Stopping…"; a nack is not the ack.

## R32. The ROOM tab on the `/ai` page (owner 2026-11-05; design-notes §211, AI engine LLD §23 — draft)

### R32.1 What changes
- The `/ai` page's tabs become **PLAY | ROOM**; the INSIDE tab and its "coming soon" go (§211). ROOM's placeholder becomes the tab.
- **Laptop (≥ 900 px wide):** the map card on the left, on the right the **layers**, **I remember** and one line of **room facts**. **Phone:** the map full width, the layer chips under it, then I remember and the facts. Stitch: `docs/design/stitch/22-ai-room-desktop-v1.jpg`, `23-ai-room-mobile-v1.jpg` - with §211's fixes (plain words, no compass, our strip and icons, "?" places only in the why layer, facts on one line).
- **The map** (one `<canvas>`): the cells (unknown not drawn, seen before faint, floor, low amber, high red), the names on their blocks, the play area (dashed circle), home (house icon at 0, 0 when the engine has a home), the trail (blue), the tank (an arrow at the `status` pose) with its camera view (a faint cone, heading + `pan`, ~82° wide, 1.5 m long), the remembered things (round pins with the thing's icon or its first letter), and in the why layer the route (purple dashed), places to check ("?") and the floor looked at (faint). A 1 m scale bar. Turned with up = +x; fitted to the map crop plus the trail and the tank, at least 2 × 2 m, refitted when they leave the view.
- **Layers** (a checkbox each, phone: chips): floor & obstacles, tank & camera view, home & play area - always on (shown locked); **things** on; **trail** on; **names** on; **why** off; **careful zones** and **earlier runs** greyed "later". The choice is remembered per browser (`cq_room_layers`, localStorage in try / catch, as `cq_ai_mute`).
- **I remember:** each thing - icon, the word (the Logo word, `ball` for any ball; FIND looks for the word and starts at the newest one, AI engine LLD §23.2), "where · when" (the engine's `where`, `ago_s` as "just now" / "2 min ago" / "today" / "earlier"), and a green **FIND**. Empty: "Nothing yet - things it sees are kept here."
- **FIND (from the list, or a tapped pin's small card):** the Play tab's own run path, unchanged - the one-line program `FIND "ball` (with the Play tab's AREA when on) checked by `/logo/check` and sent as `logo_run` to the tank. So STOP, the lease, 7045 and every refusal stay the tank's; a FIND while a program runs is refused with the Play tab's words. **A tap on a pin never drives by itself**: it opens the pin's card (word, where, when, FIND).
- **Naming:** a tap on a red or amber block opens a small card "What's this?" with a text box and NAME; a tap on a name opens "bed" with **GO THERE**, RENAME and TAKE OFF. **GO THERE** (§211) runs the one-line program `SETXY <right cm> <ahead cm>` (with the Play tab's AREA when on) through the tank exactly as FIND: `RoomWords.setxyLine(go, pose)` turns the name's `go` spot into SETXY's frame from the `status` pose now (h counter-clockwise from +x: ahead = dx·cos h + dy·sin h, right = dx·sin h − dy·cos h; centimetres, rounded; ±1000 cm, else greyed). Greyed with "I don't know a way there yet." when `go` is null, and with "Where am I? Start the AI helper." with no pose. The page checks the name as the engine does (letters, spaces, `-`, ≤ 24 bytes, not a person word - the teach check, `AiCore.teachCheck` rules) and sends `name` / `unname` on the feed; the engine's `rep` is shown in the card ("Named it bed." / its reason).
- **Room facts, one line:** "home room2 · play area 3 m · floor seen 4.2 m²" (no home: "no home"; no area: "anywhere").
- **No AI helper:** the map card says "Start the AI helper on the laptop to see the room." (the Play tab's words for the same case); the lists empty. **Feed lost:** the last map stays, greyed, with "Lost the AI helper - reconnecting…".
- The page sends `room on` when ROOM is shown and the feed is open (and again after a feed reconnect), `room off` when PLAY is shown or the page is hidden.

### R32.2 Classes
```mermaid
classDiagram
  class RoomModel {
    <<model, room.js, pure>>
    +state : cells, crop, trail, home, area, things, names, why, seenM2, pose, pan, layers, feed
    +applyMap(header, cells) void
    +applyRoom(msg) void
    +applyStatus(msg) void
    +feedDown() void
    +on(fn) void
  }
  class RoomView {
    <<view, room.js>>
    +fit(state, w, h) Transform
    +toRoom(t, px, py) xy
    +toScreen(t, x, y) xy
    +hit(state, t, px, py) Hit : pin | name | block | none
    +draw(ctx, state, t, colours) void
  }
  class Transform { +scale +ox +oy }
  class Hit { +kind +ref }
  class RoomWords {
    <<pure, room.js>>
    +ago(s) str
    +facts(state) str
    +nameCheck(name) str|null
    +setxyLine(go, pose) str|null
  }
  class AiCore { <<ai.js>> +splitFrame(buf) +findLine(word, areaOn, area) +teachCheck(word, names) }
  class AiPage {
    <<controller, ai.html>>
    -feed : WebSocket to the engine
    -tab : play | room
    +onFeedMessage(m)
    +onTap(px, py)
  }
  AiPage --> RoomModel : apply*
  RoomModel ..> RoomView : on(change) redraw
  AiPage --> RoomView : hit on tap
  AiPage --> AiCore : splitFrame, findLine
  AiPage --> RoomWords
```
- `web/room.js` (`window.cqRoom = {RoomModel, RoomView, RoomWords}`; `module.exports` for node, as `bar.js`), packed into `/ai` at a new **`<!--CQ:ROOM_JS-->`** marker beside `<!--CQ:AI_JS-->` (the packer fails the build if the marker is missing in `ai.html`).
- `RoomModel` holds the **raw** map cells (kinds 0-4, `Uint8Array` w × h) - the page decodes the PNG with `createImageBitmap` into an off-screen canvas and reads the red channel - so node tests feed it plain arrays.
- `RoomView.draw` takes its colours from the look's CSS variables (R28): `--room-floor`, `--room-before`, `--room-low`, `--room-high`, `--room-trail`, `--room-route`, `--room-area`, `--room-pin`, `--room-cone` (cockpit defaults on the page, Sunny in `theme.css`'s `/ai` block); it redraws on `cqtheme`.
- Map pixels: one cell drawn as a `scale` × `scale` rectangle from an `ImageData` the size of the crop, then `drawImage` scaled (pixelated off); at most once per map frame. Overlays are drawn every `status` (≤ 10 Hz) only while ROOM is shown.
- **Hit order on a tap:** a pin (within 22 px), a name label, a block cell (within 15 cm, the engine decides finally), none. On a phone a tap is a `click` (no drag in v1).

### R32.3 Sequence: open ROOM, FIND from a pin
```mermaid
sequenceDiagram
  participant U as Child / parent
  participant P as /ai page
  participant E as Engine feed :8770
  participant T as Tank (bridge)
  U->>P: tap ROOM
  P->>E: room on
  E-->>P: map frame, room
  P->>P: RoomModel.applyMap / applyRoom, RoomView.draw
  U->>P: tap the ball pin
  P-->>U: card: ball · near the bed · 2 min ago [FIND]
  U->>P: FIND
  P->>T: /logo/check FIND "ball
  P->>T: logo_run (as the Play tab)
  T-->>P: logo_status ... (the Play tab's run view)
  U->>P: tap PLAY
  P->>E: room off
```

### R32.4 Rules
- Nothing on the feed drives the tank; FIND is the Play tab's path; STOP unchanged (R29, R31).
- A person is never a pin (the engine never sends one; the page also drops `person` and the person words).
- The ROOM tab costs nothing while hidden: no drawing, `room off` sent.
- `/ai` budget: **24 KB → 30 KB** gzipped (now 22 860 B; the tab is estimated at 4-6 KB with its words and icons) - owner 2026-11-05: "Raise to 30 KB".

### R32.5 Tests
- **`room.test.js` (node):** `applyMap` keeps the crop and cells; `fit` - the crop and the tank inside the canvas with up = +x, right = −y, at least 2 m shown; `toRoom(toScreen(p)) = p`; `hit` order (pin before name before block, pin radius 22 px, nothing on unknown floor); `ago` words; `facts` (home / no home, area / anywhere, m² to one decimal); `setxyLine` (a spot 1 m ahead → `SETXY 0 100`; 1 m left of a tank facing +x → `SETXY -100 0`; facing 90° → turned; beyond 1000 cm or no pose → null); `nameCheck` (empty, 25 bytes, digits, a person word refused; "toy box" allowed); layers default and a stored choice; `feedDown` greys.
- **`test_ai_pack.py`:** `<!--CQ:ROOM_JS-->` replaced, `window.cqRoom =` once, no INSIDE tab, the budget.
- **`room_check.js` (Playwright on `fake_tank.py`, with a fake engine feed on :8770 sending a recorded map and room):** both sizes and both looks; the layout (laptop map left / panel right, phone stacked, no sideways scroll at 390 px); `room on` on the tab and `room off` back on PLAY; a pin tap opens its card, FIND sends `logo_run` with `FIND "ball` and nothing else; a block tap sends `name` with the right room point; GO THERE on a name sends `logo_run` with its `SETXY` line, greyed when `go` is null; a refused name shows the engine's reason; the AI helper off and the feed lost messages; the INSIDE tab gone. Older checks (`ai_check`, `look_check`, `bar_check`, `strip_check`, `link_check`) pass.

### R32.6 As built (Plan Z2b-2, 2026-11-05; tank checks pending)
- `web/room.js` (`RoomModel`, `RoomView`, `RoomWords`, `splitMap`; `window.cqRoom`), packed after ai.js at `<!--CQ:ROOM_JS-->`; `AiCore.isPerson` shared for names and pins. `/ai` 29 882 B of 30 KB gzipped.
- The view draws in CSS pixels on a canvas scaled for the screen; cells as runs of one kind per row (not ImageData) - to measure on the iPhone at the tank check.
- Checks: `room.test.js` (14), `test_ai_pack.py` (4), `room_check.js` (phone + laptop: layout, room on / off, the map drawn, pin → FIND, name → GO THERE from the newest pose, go null greyed, block → NAME with the room point, the engine's refusal, the look flip, feed lost / back, AI off, layers kept). `ai_check.js`'s stand-in now answers the link's ping (R31's quiet-link STOP made it open its own socket); `look_check.js` leaves `#tRoom` / `#tInside` out on both sides.
- Found on Plan Link (not this plan): the drive page's WiFi chip was green "-" before any link (was red) - fixed on plan-link (R31.8, owner) and merged in.

### R32.7 The tapped block lit, the naming hint (owner 2026-11-05, design-notes §211)
- `RoomModel.setPick(p)` (`state.pick` = a room point or null; `changed("pick")`). `RoomView.blockAt(s, x, y, reach)` →
  `{ cells: [index…], mid: [x, y] } | null` - the engine's `_block_at` on the page's cells (kind 3 low / 4 high): the
  blocked cell nearest (x, y) within `reach` (to its centre, + half a cell), flood by 8 neighbours, at most 4000 cells;
  `mid` = the mean of the cell centres, or the block's cell nearest that mean when it falls off the block (an L) - as
  `Places.name_at`. `hit(s, t, px, py)` for a block uses `reach = max(TAP_M, 16 px / scale)` and returns
  `ref = { x, y }` = **the found cell's centre** (within the engine's 15 cm, so a wider touch never makes a refusal).
- `draw` with `s.pick`: the block's cells filled in `col.pick` (`--room-pick`, both looks), a dot at `mid`.
- The controller: the "What's this?" card sets the pick to the tapped cell; a name's card sets it to the name's point;
  `cardClose` (CLOSE, a tap on nothing, a pin, NAME's ok) clears it. A hint line `#roomHint` under the map.

```mermaid
sequenceDiagram
  actor C as Child
  participant P as ROOM controller
  participant M as RoomModel
  participant V as RoomView
  participant E as Engine (feed)
  C->>P: tap near a red line
  P->>V: hit(state, t, px, py)
  V-->>P: block, ref = the nearest block cell's centre
  P->>M: setPick(ref)
  M-->>V: changed("pick") - draw: blockAt(ref) lit, dot at mid
  C->>P: NAME "door"
  P->>E: name {x, y} = ref
  E-->>P: rep ok
  P->>M: setPick(null) (card closed)
```
- Tests: `room.test.js` - `blockAt` (a joined L, 8 neighbours across a corner, the cap, nothing near → null, `mid` on the
  block), `hit` snaps to a cell centre and reaches 16 px on a small map, `setPick` notifies, `draw` uses `col.pick`;
  `room_check.js` - a tapped block's pixels change colour, CLOSE restores them, the name sent is the snapped cell.
- **As built (2026-11-05, 3eac554, flashed over WiFi):** as above. `/ai` 30 654 of 30 720 B gzipped - room made by
  moving the end-of-line comments in `room.js` / `ai.js` onto their own lines (the packer strips whole-line comments);
  66 B left, so the next `/ai` change needs room or a budget decision. `room_check` also found its stand-in tank never
  answered the link's ping since Plan Link was merged (the page closed the silent link, and a later `ai_at` was lost) -
  fixed as in `ai_check`. Checks: `room.test.js` (18), the 45 packer tests, `room_check`, `ai_check` - pass.

## R33. The MARKS layer on the `/ai` page (owner 2026-11-07; design-notes §221, AI engine LLD §26 — draft for review)
- VIEW B's LAYER chooser (today only DEPTH) gains **MARKS**: the camera picture with the engine's conclusion drawn over it - **low obstacles red, high orange, floor it judged free faint green**, "above" (passable under) and nothing not drawn. The class picture (`marks: [w, h]`, AI engine LLD §26.2) is coloured into an `ImageData` the size of the grid and scaled over the picture (nearest-neighbour, so the cells stay visible), ~70 % red / orange, ~25 % green.
- The head line reads "VIEW B // WHAT IT SEES" with MARKS, "VIEW B // DEPTH MAP" with DEPTH; NEAR = BRIGHT only with DEPTH; a legend chip with MARKS: "■ low ■ high ■ floor".
- **MARKS is the default** (it is what the tank acts on); the choice is remembered per browser (`cq_ai_layer`, localStorage in try / catch, as `cq_ai_mute`). No marks in a frame (an old engine, a skipped picture): the last ones stay up to 0.5 s, then none.
- `AiCore.splitFrame` returns `marks: {w, h, bytes} | null`; `AiCore.marksColours(bytes, w, h) -> Uint8ClampedArray` (pure, tested).
- **Page budget:** `/ai` was 30 654 of 30 720 B gzipped (66 B left); MARKS needs ~400-600 B. **Owner (2026-11-07): 32 KB**, as `/logo`.
- Tests: `ai.test.js` - `splitFrame` with and without marks; `marksColours` maps 0-4 to transparent / green / red / orange / transparent; the layer choice remembered; `ai_check.js` (browser) - MARKS draws over the picture.

### R33.1 As built (2026-11-07, branch `plan-z11-marks`)
- `ai.js`: `splitFrame` returns `marks` (null without `marks` in the header, a short class picture throws); `marksColours` uses fixed colours - low (235, 40, 40, 179), high (255, 150, 30, 179), floor (60, 200, 90, 64); `pickLayer(saved)` (MARKS unless `"depth"`) and `layerHead(layer)` are pure and tested.
- `ai.html`: the head span `v2Head` and a key span `v2Key` (NEAR = BRIGHT, or the ■ low / high / floor legend); the class picture is put on a small canvas and scaled up with smoothing off; marks older than 0.5 s are not drawn; changing the layer redraws the last picture.
- `/ai` is 31 341 B gzipped (budget 32 768 B).
- Tests: `ai.test.js` 16 pass (all page tests 136); `ai_check.js` (Playwright on `fake_tank.py`) shows red with MARKS, green with DEPTH, the bare picture once the marks are stale, `cq_ai_layer` saved - pass.
- **Final review fixes (Opus, 2026-11-07):** I1 - `splitFrame` returns the packed bytes (`marks: {w, h, z}`) and `unpackMarks(m)` opens them with `DecompressionStream("deflate")` (null when they do not open to w × h). M1 - the marks are kept together with their own picture, set when that picture is drawn. M3 - `drawsDepth(layer, sawMarks)`: MARKS shows the depth until the engine has sent any marks (an old engine). M4 - a class picture with a side ≤ 0 or more than 65 536 cells is dropped and the picture kept. `/ai` 31 627 B gzipped. `ai.test.js` 18 pass (page tests 138); `ai_check.js` also checks the old-engine case - pass.

## R34. Game mode: the people games' safety on the bridge (Spec 10 S1, S3, S8-S12; design-notes §223-§224 — approved 2026-11-09)

### R34.1 Why on the bridge
`FORWARD`, `BACK`, `GO`, turns and arcs are bridge primitives that never reach the engine; only the AI words do. So the
safety Spec 10 puts under every program (S8: every move in a game) has to live where every move passes: the bridge's
`MotionService`. The engine supplies what only it can - where the person is - as a stream, for the whole game, with or
without a lease. The Uno is not changed (no flash left); its envelope, stall, lift / tilt and obstacle brake are reused.

### R34.2 What changes
- **A game run.** The Logo checker marks a program as a **game** when a person word is an input of a game word anywhere
  in it (main part, `TO` bodies, `LAUNCH` parts - Tank Logo LLD §27.2). The flag is known **before** the run starts, so
  the first `FORWARD` is already inside game mode (Spec 10 S8 corrected: not "from the first person word").
- **`GameMode`** (new, `core/game_mode.*`): Off → Arming → Playing ⇄ Caught; any → Held → Off (state diagram R34.4).
  - **Arming:** the run is a game → send `ENVELOPE {speed_cap: kGameCapPct, accel_cap: 0, lock_brake: CHILD_PLAY}`
    and wait for its ack (≤ 500 ms, else the run ends 7060) before the program's first motion. Nothing moves before.
  - **`kGameCapPct`** is the track % that gives ~25 cm/s on the floor (owner: 25 cm/s) - **measured, not computed**:
    the cap is a PWM share and the speed is not linear in it (the dead band; ~18 cm/s is the slowest smooth speed,
    ~33.5 cm/s at 100 %, design-notes §69 / Plan L). A plan step measures it on the floor from the encoders
    (`counts_per_m` 7514) and stores it in NVS; until measured the game refuses to start (7060).
  - **`accel_cap` stays 0.** The Uno's ramp brakes at twice its acceleration limit (`RampLite`, "decel twice as
    fast"): an envelope accel cap of the "gentle 10 cm/s²" kind would make **every stop, STOP included, take over a
    second** near a baby and break the learned stops (R7 MOVE, R18 turns). The gentle start comes from the engine's
    own speed ramp (`Limits.dv_cms_per_s` 10) and the bridge primitives' existing profiles (Spec 10 S1 corrected).
  - **The envelope lives in the Uno's RAM** (`Envelope`, not saved): an Uno HELLO (a reboot) during a game re-sends it
    before any motion; `blocksCalibration` stays true for the whole game.
  - **Off:** the run ends or STOP → `ENVELOPE {100, 0, 0}`.
  - **A bridge reboot mid-game** (builder check 8): `GameMode` starts Off and the bridge clears the envelope
    (`ENVELOPE {100, 0, 0}`) as soon as the Uno link is up - no program runs after a reboot, so nothing is left
    capped or half-armed.
  - **A game run's time limit is 15 minutes** (builder check 4: the 5-minute `run_time_s` would end every game;
    the game's own length is the program's, ≤ 10 minutes in the settings) - still a hard limit, 7041's text with
    15.
- **The person stream (engine → bridge), for the whole game:** `{"t":"person","seen":bool,"d_cm":n,"bearing":deg,
  "coming":-1|0|1,"sure":0..1,"age_ms":n}` at ≥ 5 Hz (each used picture, at least every 200 ms) while the bridge says
  `{"t":"game","on":true}` to the engine (R34.3). `d_cm` is the pessimistic distance from the front edge (AI engine
  LLD §28.2: unsure = nearer).
- **The keep-out (S2, S4, S8) - one gate where every motor command leaves the bridge, `BodyLink::sendDrive`**
  (builder check 5: the phone's stick goes straight there through `DriveController`, primitives also send from
  `onTelemetry` - a gate in `MotionService::tick` alone would miss both); camera moves (`cam_set`) are gated too
  while Held. In a game every DRIVE passes it:
  - the latest person estimate older than **300 ms** (the deadman): output held at 0 until a fresh one;
  - older than **1 s**, or the engine closed / silent (R26's 3 s rule) → **Held** (S12);
  - `d_cm` ≤ 30 → **Caught**;
  - a forward motion (v > 0) with the person within ±60° of ahead: allowed only while `d_cm - stopping_cm(v) > 30`
    (`stopping_cm` from the learned coast, R7 / R18, plus 5 cm); otherwise the primitive **ends normally, "kept
    away"** (no error: the program goes on - a game without `BLOCKED?` must not end; builder check 3) - never towards;
  - turns on the spot: allowed while `d_cm` > 35 (the front corners sweep ~4 cm nearer while turning);
  - **the person not seen (owner, 2026-11-09: "hold, then look"):** once the person has been unseen for 1 s, no
    forward motion and no turns - except `FACE`'s slow look-round turn when the last estimate was beyond 50 cm; the
    camera may pan freely (a crawler can leave the camera's ~±41° view at 60-70 cm to the side);
  - **the bridge's own commands are capped at the game speed** (a game's `SPEED` and the primitives clamp to the
    measured cap %), so the Uno's `capLite` never cuts unseen, the learned stops (R7 / R18) stay valid and a
    RateLoop "saturated" end cannot be mistaken for caught - caught comes only from the Uno's stall event and R21
    (builder check 6);
  - **`BACK`, a backward `MOVE` / `ARC` in a game: asked of the map first (owner, 2026-11-09: "allow via the map").**
    Before the primitive starts, the bridge asks the engine `skill_ask {"q":"back_ok","cm":n,"arc":{…}}`; the engine
    answers from `TrustedFloor` (AI engine LLD §28.4) within 300 ms. **Yes** → the primitive runs (under the gate as
    every move); **no / no answer** → it ends normally without moving, "kept away" (no error, the game goes on; S7:
    never back into the unknown). `ESCAPE` backs as before.
- **Caught (S3, S9, S10):** `d_cm` ≤ 30, **or** the Uno's stall event, **or** pushing-but-not-moving (R21) → every
  primitive and any skill ends (`skill_end … "caught"`), the camera holds, **a beep** (`SOUND` to the Uno, the passive
  buzzer A0), `CAUGHT?` is true for the program, an event to the pages. Release: the person seen beyond **50 cm for
  2 s** (fixed) → Playing; the program's own pause follows (its `WAIT`). A word running when caught ends without an
  error; the program goes on.
- **Held (S12):** all motion refused from every source (the phone's stick included) until a person presses STOP; the
  run ends 7052; the pages show "THE AI HELPER STOPPED - the tank is holding still". STOP → Off.
- **The seeing-test lock (owner 2026-11-09: "keep it locked"):** the engine's hello carries `"people":true` only when
  its seeing test has passed (AI engine LLD §28.6). A game run with no engine, or `people` false → refused at start,
  **7061** "The game needs the seeing test first." - the same for `/ai`'s START and a program run from `/logo`.
- **`/ai`'s GAMES card** (inside PLAY, design-notes §224): START runs one line (`BABYGAME 70 100 5` with the settings'
  numbers) through the existing Logo run, as Find; the moments ready / playing / caught / holding / locked from the
  game events. **Budget: `/ai` 34 KB gzipped (owner, 2026-11-09)** - was 32 KB, 31 627 B used; the card ~1.5-2 KB.

### R34.3 Messages
| Direction | Message | Meaning |
|---|---|---|
| engine → bridge | hello gains `"people":true\|false` | the seeing test has passed (§28.6) |
| bridge → engine | `{"t":"game","on":true\|false}` | game mode on / off: start / stop the person stream |
| engine → bridge | `{"t":"person",…}` (R34.2) | ≥ 5 Hz while on |
| bridge → pages | `{"t":"ev","kind":"game","state":"arming\|playing\|caught\|held\|off","d_cm":n,"caught":n}` | the card's moments |
| bridge → engine | `skill_end` gains `"why":"caught"` | |
| bridge → engine | `skill_ask {"q":"back_ok","cm":n,"arc":{…}}` → `skill_answer {"value":true\|false}` | may this backward move run (trusted floor)? |

### R34.4 Game mode's states
```mermaid
stateDiagram-v2
    [*] --> Off
    Off --> Arming: a game run starts (engine people:true, cap measured)
    Off --> Off: refused 7061 / 7060
    Arming --> Playing: ENVELOPE acked
    Arming --> Off: no ack in 500 ms (7060)
    Playing --> Caught: d <= 30 cm / stall / pushing not moving
    Caught --> Playing: seen beyond 50 cm for 2 s
    Playing --> Held: no person estimate 1 s / engine gone
    Caught --> Held: no person estimate 1 s / engine gone
    Held --> Off: STOP (a person)
    Playing --> Off: the run ends / STOP
    Caught --> Off: the run ends / STOP
```

### R34.5 Classes
```mermaid
classDiagram
    class GameMode {
      +state() State
      +startRun(bool game, uint32 now) RunGate
      +onEnvelopeAck(uint32 now)
      +onPerson(PersonEst e, uint32 now)
      +onUnoEvent(EventKind k, uint32 now)
      +onEngineGone(uint32 now)
      +onStop()
      +onUnoHello()
      +gate(Motion m, uint32 now) GateResult
      +caught() bool
    }
    class PersonEst {
      +seen: bool
      +d_cm: int16
      +bearing_deg: int16
      +coming: int8
      +sure: uint8
      +at_ms: uint32
    }
    class KeepOut {
      +check(PersonEst e, Motion m, uint16 stop_cm, uint32 now) GateResult
    }
    class MotionService
    class SkillHub
    class LogoController
    class BodyLink
    GameMode --> KeepOut
    GameMode --> PersonEst : latest
    MotionService ..> GameMode : gate() every tick
    SkillHub ..> GameMode : person / people / engine gone
    LogoController ..> GameMode : startRun(game) / run end / CAUGHT?
    GameMode ..> BodyLink : ENVELOPE / SOUND / stop
```
`GameMode` and `KeepOut` are pure (no ports, no clock of their own): host-tested like `SkillPushWatch`.

### R34.6 Sequences
```mermaid
sequenceDiagram
    participant P as Logo program
    participant B as Bridge (GameMode, MotionService)
    participant E as Engine
    participant U as Uno
    P->>B: run BABYGAME (checker: game)
    B->>E: game on
    B->>U: ENVELOPE (cap %, accel 0, CHILD_PLAY)
    U-->>B: ack
    E-->>B: person d=85 coming
    P->>B: ESCAPE "baby 40
    B->>E: skill_start escape (lease)
    loop each tick
        E-->>B: skill_drive v<0 (back, trusted floor)
        E-->>B: person d=70..90
        B->>B: gate(): d > 30, backing allowed
        B->>U: DRIVE
    end
    E-->>B: skill_done
    Note over B,E: the engine dies
    B->>B: no person 1 s -> Held: all motion refused
    B->>U: STOP
    B-->>P: run ends 7052
    Note over B: holding until a person presses STOP
```

### R34.7 Owner decisions (2026-11-09)
1. **`/ai` budget 34 KB** (was 32 KB; flash 47 % used).
2. **`BACK` in a game: allowed via the map** - the engine's trusted-floor answer first; no → it ends without moving.
3. **The speed cap is measured** on the floor (track % for ~25 cm/s) as a plan step; the game refuses to start (7060)
   until it is.
4. **The gentle start is the engine's ramp**, not the Uno's envelope (its accel cap would slow every stop): a step to
   ~18 cm/s (the slowest smooth speed), then 10 cm/s² up to 25 cm/s. Spec 10 S1 corrected.
5. **The person not seen: hold, then look** (above).
- **Plan order (builder check 7):** Plan P0 merges first (`person_range`, `cq-person-test`, the pass file); the
  game's floor checks with a person need the seeing test to have passed (the owner's lock, §224).

### R34.8 Tests (host, C++)
`GameMode`: the state diagram's every edge; no motion before the envelope ack; an Uno HELLO re-sends the envelope;
stale 300 ms holds, 1 s holds for good; caught at 30 cm, by stall, by pushing-not-moving; release only after 50 cm for
2 s; Held refuses the stick too, STOP releases; 7061 without `people`. `KeepOut`: forward towards within ±60° cut by
the stopping distance, sideways / away allowed, turns from 35 cm.

### R34.9 As built (Plan G1, 2026-11-09, branch `plan-g1-game-mode`)
- **Classes:** `core::GameMode` / `core::KeepOut` (pure, `test_game_mode` 25), `app::GameController` (hooks only, the
  gate `gateClamp`, `test_game_controller` 22), `BodyLink::setDriveGate(fn, ctx)` - every DRIVE (the stick's and the
  motion service's) passes it, a refused one goes out as zeros, an allowed one clamped to the game's cap
  (`test_drive_gate` 7); the ENVELOPE as an acked op with a game sink that also says whether it was the game's
  (CHILD_PLAY) or the clearing one; `LinkEventKind::kBodyRestarted` (a HELLO while synced); the codec's `person`
  message and hello `people` (`ws_codec_person.cpp`); `jsonGame`, `jsonSkillAskBackOk`, `jsonGameEvent`,
  `LeaseEnd::kCaught`; `LogoController` hooks `game_start / game_ready / game_caught / game_end / game_backing /
  game_cap`, `endWith`, `onCaught`; `MotionController::keepAway` (the running primitive ends as done); `calib`
  `game_cap_pct` (button-confirmed, NVS `game_cap`, 0 = not measured); the router's game hooks (STOP, answers, person
  estimates at receipt). Tank Logo: `CAUGHT?` (level 2), the checker's `game` flag, 7060 / 7061 / 7063 (a game run's
  15 minutes).
- **Numbers as built:** caught ≤ 30 cm; released beyond 50 cm for 2 s; an estimate counts by its own time (`at_ms`) -
  older than 300 ms is not fresh, none fresh for 1 s → Held; arming waits 1.5 s for the ENVELOPE's ack (other acked
  requests may queue ahead); forward within ±60° only while `d - stop - 5 > 30` with `stop = roll + speed x (0.3 s +
  the estimate's age)`, speed = v % x 33.5 cm/s / 100; turns from 35 cm; unseen 1 s: no forward, no turn; a hold
  under a moving command longer than 300 ms ends the move "kept away" (the motion's own no-progress and slip watches
  never see a long hold) - a running skill word ends with it, normally (`LogoController::onKeptAway`: the lease's
  `skill_end` "ended", the word done, the program goes on; design-notes §240); back_ok asked for the program's BACK and the stick (not a skill's own drive), a yes for
  one backward move or 3 s.
- **Final review (Opus) - fixed:** a restarted Uno re-arms (C1); the arming ack tied to its own envelope (C2); the
  estimate's age (I1); a run cannot start while Held (I2: 7052); a stall in a game is caught, the program goes on
  (I3); long holds end the move (I4); in a game the obstacle brake / pushing-not-moving end a move normally, not
  caught (I5 ruling - only the Uno's stall is "grabbed", narrowing Spec 10 S10); estimates at receipt (I6); the
  game's cap on every DRIVE and a game's moves, a stopping distance from speed and age (I7). **Corrections to
  R34.2:** camera moves are **not** gated while Held (a pan / tilt servo cannot hurt anyone - review ruling); any
  STOP releases Held (also a page's automatic one; nothing moves after it unless a person starts it, and a new game
  needs the engine).
- **Owed to the stand / floor (Task 6):** the stand checks with `tools/smoke/fake_person.py`; `game_cap_pct` measured
  with `tools/smoke/game_cap.py`.

### R34.10 As built (Plan G3, 2026-11-10, branch `plan-g3-game-words`)
- `skill_start` for the game words: `{"skill":"face","thing":"baby"}`, `escape` with `"cm"`, `follow` with `"s"`
  (`gameArg`); a `SEE?` / `HOWFAR` of a person word in a game run carries `"game":true` (`LogoController::ask`).
- **The GAMES card on `/ai` PLAY** (design-notes §224): its moments from the bridge's `ev game` (state, caught count - per game, from 0 at each start, design-notes §270)
  and the engine's AI feed (`people`, the person's distance and coming / going): NO AI HELPER, LOCKED (no seeing
  pass), READY, PLAYING, CAUGHT!, HOLDING STILL (STOP to go on); START fetches lesson 6 and runs it through the page's
  one-line run path with the grown-ups' numbers (clamped: back off 40-150 cm, follow 10 cm beyond up to 300, 1-14
  minutes); the fixed limits shown, never settable. `/ai` 33 182 B of the 34 KB budget (`AI_BUDGET`, R34.7).
- **The source archive:** with Spec 10's three plans it no longer fit its partition (1 968 364 B > 1 966 016 B):
  `**/uv.lock` export-ignore (design-notes §231; owner agreed 2026-11-10) → 1 872 295 B.
- **Final review fixes (2026-11-10):** a catch during a game word now ends the word for the runner too
  (`LogoController::onCaught` → `RunController::onSkillEnd(kCaught)`; before, the program waited until 7063); an `/ai`
  page that says hello gets the game's current state at once (`GameHooks::on_page`, the card after a reload);
  `/logo#name` never throws on a broken escape and is cleared after use; START keeps the follow distance beyond the
  back-off one; lesson 6 waits 1 s after an ESCAPE; the skill-name tables are tied to `SkillKind` by `static_assert`;
  the engine refuses a game word outside the bridge's game mode (7052).
- **Tank check 2026-11-10, held released by a page's own STOP (design-notes §232) - fixed:** the drive page sends
  `{"t":"stop"}` by itself when a thumb leaves the stick (also on a mode switch and when hidden), and G1 let any STOP
  release Held, so a second push drove. Now a STOP **button** says `"press":true` (`cqLink.stop` for every page's
  STOP, the bar's `stopOnce`, the settings page's Stop, `logo.py`'s Ctrl-C); `GameMode::onStop(press)` releases Held
  only for a press (S12); every STOP still stops the motors at once, as before. Other STOPs still end Playing /
  Caught (the run ends with them).

### R34.11 The sonar with a hand allowance (design-notes §235, owner 2026-11-11)
- `core::withSonar(const PersonEst& e, uint16_t sonar_mm) -> PersonEst` (`keep_out.h`, pure): when `e.seen`,
  `|e.bearing_deg| <= KeepOut::kSonarConeDeg` (12) and the sonar has an echo (`sonar_mm < 65534`), `d_cm` becomes
  the nearer of the engine's `d_cm` (when it has one) and `sonar_mm / 10 - KeepOut::kReachCm` (20), never below 0;
  otherwise `e` unchanged. A stale sonar can only make the distance nearer than the camera's, never farther.
- `GameController::Hooks::sonar_mm` (the Uno's latest forward reading, `TankSnapshot::fast.dist_mm`);
  `GameController::onPerson` hands `withSonar(e, sonar)` to `GameMode::onPerson`, so caught (<= 30 cm), the keep-out,
  the release (>= 50 cm for 2 s) and the pages' distance all use the one number.

```mermaid
sequenceDiagram
  participant E as engine (person 10 Hz)
  participant G as GameController
  participant U as Uno telemetry (sonar)
  participant M as GameMode
  E->>G: person {seen, d_cm, bearing}
  G->>U: sonar_mm()
  G->>M: onPerson(withSonar(e, mm))
  M->>M: d <= 30 cm: caught
```
- Tests (`test_game_mode` / `test_keep_out`): ahead with sonar 450 mm and camera 60 cm → 25 cm (caught); bearing 30
  deg → the camera's; no echo / fault → the camera's; not seen → unchanged; camera nearer than sonar-20 → camera's;
  seen with no camera distance → the sonar's.

### R34.12 Times from a little later in the same loop (design-notes §243, 2026-11-12)
`GameMode` compares its times with one helper, `ago(now, then)`: `then` after `now` (an answer handled later in
the same loop with its own `millis()`) is 0 ms ago, never ~49 days. Used by `step` (arming window, held), `gate`
and `onPerson` (stale).

```mermaid
classDiagram
    class GameMode {
      +step(now_ms)
      +gate(m, stop_cm, now_ms) Gate
      +onPerson(e, now_ms)
      -ago(now_ms, then_ms)$ uint32_t
    }
```

Test (first): `test_an_ack_stamped_after_the_loops_now_does_not_hold` - armed, the ack at 1001, `step(1000)`:
playing, not held.

### R34.13 An echo far nearer than the camera is not the person (design-notes §246, owner 2026-11-13)

`withSonar` (R34.11) leaves the estimate unchanged when the echo is more than `KeepOut::kSonarAgreeCm` (50 cm) nearer
than the engine's distance: something stands between (a table leg), and the obstacle brake handles it. Within 50 cm
the sonar minus the hand allowance still wins. Test `test_an_echo_far_nearer_than_the_camera_is_not_the_person`.

### R34.14 A tight game: caught at 10, two levels while caught, a not-found release (Spec 10 revision 2026-11-13, design-notes §248)

**Numbers** (on the engine's pessimistic distance): `KeepOut::kCaughtCm` 30 → **10**, `kTurnCm` 35 → **15**,
`GameMode::kReleaseCm` 50 → **30**; new `GameMode::kSweepMs` **3000**, `kClearCm` **30** (the sonar ahead is clear:
no echo, or one at 30 cm or more; a sonar fault is not clear), `kBlindTurnCm` **30**.

**What catches:** a *seen* estimate at or inside 10 cm (the camera, or the sonar agreeing with it - `withSonar` needs
`seen`), or the Uno's touch event. An unseen estimate never catches (the engine no longer counts down, AI engine LLD
§28.19).

**The gate:** arming / held hold; no fresh estimate (300 ms) holds; **caught**: only a turn on the spot, the person
seen and beyond `kTurnCm`; **playing**: out of view beyond 1 s, a turn on the spot passes when last *seen* at
`kBlindTurnCm` or more and the sonar ahead is clear (FACE's look round), everything else as `KeepOut::check`.

**Release:** seen at `kReleaseCm` or beyond for 2 s (as before), **or not found**: out of view for `kSweepMs`, last
seen beyond `kCaughtCm`, the sonar ahead clear, and the catch not a touch. A touch during a catch marks it a touch.

```mermaid
classDiagram
  class GameMode {
    +kReleaseCm = 30
    +kSweepMs = 3000
    +kClearCm = 30
    +kBlindTurnCm = 30
    +onPerson(e, now)
    +onSonar(mm)
    +onCaughtEvent(now)
    +gate(move, stop_cm, now) Gate
    +step(now)
    -caughtGate(move) Gate
    -playGate(move, stop_cm, now) Gate
    -notFound(now) bool
    -aheadClear() bool
    -m_seen_cm : int16
    -m_touch : bool
    -m_sonar_mm : uint16
  }
  class KeepOut {
    +kCaughtCm = 10
    +kTurnCm = 15
    +check(e, move, stop_cm, unseen_ms) Gate
  }
  class GameController {
    +onPerson(e, now)
    +tick(now)
  }
  GameController --> GameMode : onSonar before onPerson / step
  GameMode --> KeepOut : playing moves
```

```mermaid
stateDiagram-v2
  Playing --> Caught: seen at or inside 10 cm, or a touch (beep)
  Caught --> Caught: turn on the spot only if seen, fresh, beyond 15 cm
  Caught --> Playing: seen at 30 cm or more for 2 s
  Caught --> Playing: not found 3 s, last seen beyond 10, sonar clear, not a touch
  Playing --> Held: no news 1 s
  Caught --> Held: no news 1 s
```

Tests (`test_game_mode`): a seen estimate at 10 catches, at 11 not, an unseen one at 5 never; caught turn allowed at
16 seen and fresh, held at 15, held unseen, forward / back held; not-found release after 3 s only with last seen 11+,
the sonar clear and no touch; a touch catch never releases unseen; no catch again after a not-found release while
unseen; playing blind turn allowed with last seen 30 and the sonar clear, held at 29 or with an echo at 29 cm.

### R34.15 A run away out of view (design-notes §254, owner 2026-11-20)

ESCAPE now turns its back and runs (AI engine LLD §28.24). Today, out of view beyond 1 s, `KeepOut::check` holds every
forward move - so the run would stop 1 s after the person left the picture. The owner: driving forward after such a
turn is not driving blind (the camera and the sonar look where it goes).

**The rule** (`GameMode::playGate`, playing only): out of view beyond `KeepOut::kUnseenMs` (1 s), a **forward** move
passes when the latest estimate says the person is **behind** - `|bearing|` at least `kBehindDeg` **90** - for at
most `kRunAwayMs` **3 s** counted from the first forward move this rule let through (`m_run_since`; the turn before
it does not count - pictures taken spinning are skipped, so the person is "out of view" from the spin's start). A new
sighting resets it. The bearing is the engine's, from the tank's pose now to the person's last spot (AI engine LLD
§28.24), so a turn is followed. After the 3 s, or the person placed in front: held, as today.

Unchanged: backing is never cut by the bearing (the engine decides; ESCAPE's back-off no longer asks `back_ok`, a
skill's backing never did); blind turns as R34.14 (last seen from 30 cm, nothing ahead); caught, the deadman (300 ms),
held (1 s no news), the obstacle stop, the cap; an out-of-view estimate never catches.

```mermaid
classDiagram
  class GameMode {
    +kBehindDeg = 90
    +kRunAwayMs = 3000
    -playGate(move, stop_cm, now) Gate
    -runAway(now) bool
    -m_run_since : uint32
  }
  class KeepOut {
    +kUnseenMs = 1000
    +check(e, move, stop_cm, unseen_ms) Gate
  }
  GameMode --> KeepOut : everything else
```

```mermaid
sequenceDiagram
  participant E as engine (ESCAPE run)
  participant G as GameMode
  E->>G: person seen=false, bearing 170 (behind), age fresh
  E->>G: skill_drive v 56 % forward
  G->>G: unseen 1.6 s > 1 s, |170| >= 90: first run move, m_run_since = now
  G-->>E: allow
  E->>G: skill_drive forward 3.1 s after m_run_since
  G-->>E: hold (zero), as today
```

Tests (`test_game_mode`): forward out of view 2 s with bearing 90 allowed, 89 held; 3.0 s after the first such move
allowed, 3.001 s held, however long the person was out of view before it; a sighting resets the 3 s; bearing -120
allowed; a turn or a back move unchanged; caught still holds forward behind.

**As built (Plan G4, 2026-11-20):** `GameMode::runAway(now)` sets `m_run_since` on the first forward move it lets
through; a sighting clears `m_running` (`noteSeen`), as does a new run (`startRun`). `playGate` is no longer `const`.
Native tests 1029 / 1029.

**Note (G4 final review I1, design-notes §269):** the 3 s counts forward moves once out of view beyond `kUnseenMs`;
in the first second out of view a forward move goes through `KeepOut::forward` (beyond ±60 deg: allowed) and is not
counted, so the run can drive up to ~4 s in all. The engine's own `RUN_MAX_S` 2.8 s ends it first.

### R34.16 Turns past an echo when the child is behind; the run rule for ESCAPE only (design-notes §255, owner 2026-11-20)

**Blind turn** (`GameMode::playGate`, out of view beyond 1 s, last seen from `kBlindTurnCm` 30): passes when the sonar
ahead is clear (as R34.14) **or the latest estimate places the person behind** (`|bearing|` ≥ `kBehindDeg` 90) - an
echo ahead is then a wall, not them.

**The run away (R34.15) is ESCAPE's only:** `GameMode::setEscaping(bool)` - `LogoController` sets it through the new
hook `game_escaping` when it starts a skill lease for `ESCAPE` and clears it in `endLease` (every way a lease ends).
`runAway` passes only while escaping. `startRun` and `toOff` clear it. A program's FORWARD / GO out of view keep the
1 s hold.

```mermaid
classDiagram
  class GameMode {
    +setEscaping(on)
    -m_escaping : bool
    -runAway(now) bool
    -behind() bool
  }
  class GameController {
    +escaping(on)
  }
  class LogoController {
    -startSkill(a, now)
    -endLease(tell, why, motion, now)
  }
  LogoController --> GameController : hook game_escaping(true / false)
  GameController --> GameMode : setEscaping
```

```mermaid
sequenceDiagram
  participant L as LogoController
  participant G as GameMode
  L->>G: game_escaping(true) (ESCAPE's lease starts)
  Note over G: out of view, behind: run 3 s, turns past an echo
  L->>G: game_escaping(false) (endLease, any reason)
  Note over G: FORWARD out of view: 1 s hold, as R34
```

Tests (`test_game_mode`): a blind turn with an echo at 29 cm passes with bearing 90, is held with 89; the run passes
only while escaping (a FORWARD out of view behind, not escaping: held); off and a new run clear escaping.
(`test_logo_controller`): ESCAPE's lease sets the hook, its end clears it; FACE never sets it.

### R34.17 The run's 3 s is forward time, summed (design-notes §258-§259, owner 2026-11-22)

Floor run 3: ESCAPE's second run try came after its first one's forward move, turns and a stop; R34.15 counted 3 s of
**clock** from that first move, so the second try had no time left. Now `runAway` adds up the time **actually driving
forward**: each allowed forward `skill_drive` adds the time since the previous allowed forward one when that was at
most `kRunGapMs` **300 ms** (= `motion::kRateDeadmanMs`; was 250 - G4 final review I1: messages 251-300 ms apart drove but counted nothing) ago (the engine sends ~every 100 ms); a longer gap (the tank turned or stood) adds
nothing. Forward passes while the sum is within `kRunAwayMs` 3 s. A sighting (`noteSeen`), a new run and off clear it
as before. Each stretch's first message adds nothing, so with the engine's 3 tries the forward time is at most ~3.3 s
(3 s + one ~100 ms message per stretch) - the same blind driving as one 3 s run, now split.

```mermaid
classDiagram
  class GameMode {
    +kRunAwayMs = 3000
    +kRunGapMs = kRateDeadmanMs (300)
    -m_run_used_ms : uint32
    -m_run_last : uint32
    -m_running : bool
    -runAway(now_ms) bool
  }
```

```mermaid
stateDiagram-v2
  [*] --> idle
  idle --> running: forward out of view, escaping, behind (used = 0)
  running --> running: forward again within 300 ms (used += gap) / after a longer gap (used += 0)
  running --> held: used > 3 s (KeepOut decides: the 1 s hold)
  running --> idle: a sighting, a new run, off
```

Tests (`test_game_mode`): `test_a_run_counts_forward_time_only` (1 s forward, a 1 s turn, then forward passes for ~2 s
more); `test_a_run_lasts_3_s_from_its_first_forward_move` keeps pinning a continuous run.

### R34.18 The stopping distance at the game's top speed (design-notes §263, owner 2026-11-22)

The game cap rises to 30 cm/s (Spec 10 S1, `game_cap_pct` re-measured). `GameController::stopCm(v)` took the speed as
linear in % of the 33.5 cm/s top (`kTopCmsX10`); the tank is not linear - 45 % does ~25 cm/s (design-notes §233),
read as 15 - so the keep-out allowed ~3 cm too little room. Now **every forward move in a game counts at the game's
top speed, `kGameTopCmsX10` 300**: `stopCm = roll + 30 cm/s x (kReactionMs + the estimate's age)`. Pessimistic and one
rule; slow moves stop ~3 cm earlier than they need to. `kTopCmsX10` goes (no other user). `tools/smoke/game_cap.py`:
`TARGET_CMS` 30, `STEPS` 50-80 %, and it prints the roll after the stop at the chosen step (the floor check compares it
with the learned `roll_cm`).

```mermaid
classDiagram
  class GameController {
    +kReactionMs = 300
    +kGameTopCmsX10 = 300
    -stopCm(v) uint16
  }
  GameController --> GameMode : gate(m, stopCm(v), now)
```

Test: `test_stop_cm_counts_the_game_top_speed` (a 45 % move: 30 cm/s x 300 ms = 9 cm + roll, not 4.5).

**Owner (2026-11-29, design-notes §269 b):** `stopCm` counts the roll at the game's top speed, `kGameRollCm` 12 (the
floor's roll from ~29 cm/s, §265), or the learned roll when larger, for any moving command: fresh 12 + 30 x 0.3 =
21 cm. Tests: `test_stop_cm_counts_the_roll_at_game_speed`; the two stopping tests and
`test_forward_close_ahead_ends_kept_away` moved to the new numbers.

### R34.19 A lone close sighting does not block a blind turn (design-notes §273, owner 2026-12-05)

**The message:** `person` gains an optional `"pics"` (0..255, whole): how many pictures had the person in the last
1 s up to this sighting (AI engine LLD §28.29). `PersonEst::pics` defaults to `kConfirmPics` (2): no key, confirmed -
the old rule.

**The rule:** `kConfirmPics` = 2 in `keep_out.h`. `GameMode::sighting` keeps `m_seen_pics` beside `m_seen_cm`;
`blindTurnOk()` = (`m_seen_cm >= kBlindTurnCm` **or** `m_seen_pics < kConfirmPics`) and (the sonar ahead clear or the
person placed behind). Unchanged: catching at `kCaughtCm` on any sighting, the keep-out, held, the caught release
(`m_seen_cm`), the 1 s out of view before a blind turn.

```mermaid
classDiagram
  class PersonEst {
    +seen bool
    +d_cm int16
    +bearing_deg int16
    +coming int8
    +sure uint8
    +pics uint8 = kConfirmPics
    +at_ms uint32
  }
  class GameMode {
    -m_seen_cm int16
    -m_seen_pics uint8
    -sighting(d_cm, pics)
    -blindTurnOk() bool
  }
  GameMode ..> PersonEst : last sighting's d_cm and pics
```

**Tests:** a lone 15 cm sighting lets a blind turn pass (sonar clear); a 2-picture one holds; a message without
`pics` holds (confirmed); the codec reads `pics` and refuses out-of-range values.

### R34.20 Game mode fails closed (2026-12-25, review F2; Tank Logo LLD §27.10)
- `GameController::Hooks::drive_gated` (wired to `BodyLink::hasDriveGate` in `link_task.cpp` and `host_bridge.cpp`):
  a game run with no drive gate is refused **7060** before game mode leaves Off - the keep-out and the cap live in
  the gate. `BodyLink`'s null gate still allows a DRIVE (non-game runs, tests).
- `LogoController` refuses a game program with **7060** when any game hook is unset (`gameWired()`); before, a null
  `game_start` started the game program as a non-game.

## R35. The engine words on the wire (Spec 11 Part 2; design-notes §274, §275; Tank Logo LLD §29, AI engine LLD §29 — approved 2026-12-07)

The words, their kinds and their ends are listed once, in Tank Logo LLD §29.2-§29.3. This section is the wire and
the bridge's part: it passes run-frame spots through, reads list answers, keeps a deadline per question, and keeps
the R26 lease's rules.

### R35.1 What changes
- Three new bridge → engine messages: `skill_run` (a run starts), `skill_look` (`LOOKFOR`), `skill_area` (`AREA`).
- `skill_ask` gains new questions with an argument; `skill_answer.value` may be a list.
- `skill_start` gains new skills; places are **run-frame spots** `[x, y]` in cm, passed through (no `relative()`);
  `area` leaves `skill_start` (the engine keeps it from `skill_area`).
- `skill_done` may carry `ended` (a new move's end) and `value` (`LOOKSTILL` / `CHECK`).
- **`SkillHub` keeps a deadline per question:** `ask(id, q, …)` stores `q`'s deadline (`kAskMs` 300 for `see?` /
  `howfar` / `back_ok`, `kMapAskMs` 1000 for the rest); `answerFor` and `tick` use it instead of the fixed 300 ms.
  A map question's timeout ends the program 7052 (Tank Logo LLD §29.3); `see?` / `howfar` keep FALSE / -1.
- **Unchanged:** the lease (R26.1: one server, its `id`, `skill_drive` every 300 ms, ends on STOP / page / owner /
  deadman / server gone), `cam_set` only from the lease holder (so `LOOKSTILL` and `CHECK` take a lease - they move
  the camera), the sonar's stop of a skill's drive (`skillPrimitiveEnded` → `kBlocked`; the runner decides what it
  means, Tank Logo LLD §29.3), game mode (R34), the Uno. All of it runs on the link task, as today.

### R35.2 Messages (additions to R26.2)
| Direction | Message | Meaning |
|---|---|---|
| bridge → engine | `{"t":"skill_run","run":n}` | at every run's start while a server is connected; the engine's next pose is the run's origin. `n` counts runs (wraps at 65535) |
| bridge → engine | `{"t":"skill_look","run":n,"thing":"ball"}` | `LOOKFOR`; `"thing":""` clears it |
| bridge → engine | `{"t":"skill_area","run":n,"r_m":2}` | `AREA`; centred on the engine's pose then; `0` clears it |
| bridge → engine | `{"t":"skill_ask","id":i,"run":n,"q":q,…}` | `q`: `pos`, `where` / `remember` / `maybes` / `glimpses` (`"thing"`), `inarea?` / `free?` / `ruleout` / `missed` (`"at":[x,y]`), `unseen`, `edges`, `wanderspot`; `see?` / `howfar` / `back_ok` as today (no `run`) |
| engine → bridge | `{"t":"skill_answer","id":i,"value":v}` | `v`: true / false / a whole number / a list (R35.3); `ruleout` / `missed` answer `true` |
| bridge → engine | `{"t":"skill_start","id":i,"skill":s,…}` | `goto` (`"to":[x,y]` or `"place":"door"`), `goto_near` (`to`, `"cm"`), `goto_for` (`to`, `"s"`), `approach` (`"thing"`, `"cm"`), `spin` (`"deg"`), `lookstill` (`"pan"`, `"ms"`), `check` (`"thing"`, `"at"`); a move also `"look_for":"ball"`; the new skills and `setxy` (`"to":[x,y]`) carry `"run":n` |
| engine → bridge | `{"t":"skill_done","id":i,"ended":e,"value":b}` | `ended`: one of Tank Logo LLD §29.3's end words (new moves only; an unknown word → `nack BAD_FIELD`); `value` for `lookstill` / `check` |
| engine → bridge | `{"t":"skill_failed","id":i,"reason":r,…}` | new `r`: `no_frame` (→ 7052), `no_place` (→ 7068); the rest as R26.2 (`stale` → 7064, as built) |

- **Sizes:** the binding limit is **inbound** - a frame from the engine must be under 200 B (`LinkCommand.text[200]`;
  a longer one is copied as len 0 and answered `nack INVALID_COMMAND`, `http_server.cpp` `copyText`). The engine
  trims its list answers to ≤ 190 B (AI engine LLD §29.4). Outbound frames go through `kWsJsonMax` 384 (a `check`
  start with two 24-byte things is ~192 B; fine).

### R35.3 Reading a list answer
- **`WireList`** (`core/wire_list.h`, pure): `Tok {kind: open|num|close; int32 n}` × **64**, `n` used, depth ≤ 3.
  The largest answers: 8 spots = 34 tokens, 6 glimpses = 50.
- `ws_codec_keys` reads `value` on the link task: a bool, a whole number (as today), or `[` … `]` into a `WireList`
  passed beside the `WsCommand` (not inside it). Over 64 tokens, deeper than 3, a non-whole number or a string →
  `nack BAD_FIELD`; the question then times out (7052) - a bad answer is never half-read.
- `SkillHub::onAnswer` checks the id and gives `LogoController::onSkillAnswer` the value or the `WireList`, which hands
  it to `RunController::answerList` (Tank Logo LLD §29.4) on the same task.

```mermaid
classDiagram
  class WireList { <<core, pure>> +Tok toks[64] +uint8 n +push(kind, n) bool +depthOk() bool }
  class SkillHub {
    +runStart(run) Json
    +look(run, thing) Json
    +area(run, r_m) Json
    +ask(id, q, arg, run) Json
    +start(SkillCall, id, run, now) Json
    +onAnswer(fd, id, value | WireList) Answer?
    +onEnd(fd, id, SkillEnd, MoveEnd) ...
    +tick(now) SkillEnd?
    -m_ask: id, q, deadline_ms
  }
  class MoveEnd { +ended: EndWord +value: bool? }
  SkillHub ..> WireList
  SkillHub ..> MoveEnd
```

### R35.4 Tests (host, C++)
- `WireList`: `[[120,40],[-30,200]]` → 10 tokens; `[]` → 2; 8 spots → 34 and 6 glimpses → 50 accepted;
  65 tokens, depth 4, `1.5`, `"a"` → refused.
- The codec: `skill_answer` with a list value; `skill_done` with `ended:"seen"` and with `value:true`; an unknown
  `ended` word → `BAD_FIELD`; a 199-byte answer is read, a 200-byte one is refused (`INVALID_COMMAND`).
- `ws_json_skill`: `skill_start goto` with `to`, `run` and `look_for`; `skill_run`, `skill_look` (and the empty
  thing), `skill_area` (and 0); a `check` start at the largest values fits `kWsJsonMax`.
- `SkillHub`: a `maybes` answer after 600 ms is taken, after 1000 ms dropped (timeout); a `see?` answer after 400 ms is
  dropped (300 ms, unchanged); an answer to the wrong id is dropped; `lookstill` takes and gives back the lease like
  `find`; STOP during `goto` ends the lease with `skill_end stop`.

### R35.5 As built (Plan N11, 2026-12-07; tank checks done 2026-12-13, design-notes §276.5 and §283)
- `SkillHub` keeps the state only (`ask(q, thing, now)` picks the wait from `q`: 300 ms for `see?` / `howfar` /
  `back_ok`, `kMapAskMs` 1000 ms for the rest); the JSON stays in `ws_json_skill`. The per-skill AREA anchor is gone
  (the engine keeps the area). STOP during a move ends its lease with `skill_end stop`.
- The source archive fits again (~3 KB left at the time; **stale** - 49 KB over by 2026-12-08, fixed by leaving the tests out: design-notes §279) by leaving generated files out (`export-ignore`: the protocol
  reference, its Python and C++ outputs, `web/generated/words.json`, `logo/generated/words.h`; owner's §272.5 rule).
- Known before this plan: `scripts/test_ai_pack.py` still asserts 30 KB for `/ai` (the owner set 34 KB, R34.7).
- Final review fixes: a `skill_failed` whose id is the question out (`SkillHub::answerFor`) ends the run at once
  with that reason's code (`RunController::onAskFailed`, 7052 for a reason with none); a bad list answer gets
  `nack BAD_FIELD`; list numbers are clamped to ±1 000 000 cm like number answers; a spot's ±1000 cm range is
  checked on the rounded cm.

## R36. Review fixes in the bridge (2026-12-14, design-notes §288-§289)

- **Memory:** the event log, replies, SkillHub and the command router live in PSRAM (`net/psram.h inPsram<T>()`, internal
  RAM if PSRAM is missing); static internal RAM 122 236 → 78 620 B. A `mem:` status line every 10 s (internal free,
  largest block, min-ever, PSRAM free, task stack high-water) and `"mem"` in `/info`.
- **Outgoing messages:** one 24 KB NOSPLIT byte ring in PSRAM, items `[fd][text]`; the link task writes, httpd sends up
  to 16 items / 8 KB per pass straight from the ring and re-queues itself. One order for all messages; per client as
  before. The fast STOP path is not in the ring; `wsMaybeStop` reads only the top-level `"t"` (unreadable = maybe).
- **ETag:** `pack_web.py` gives each asset an ETag (16 hex of its sha1); `serveAsset` answers 304 on `If-None-Match`,
  keeping `Cache-Control: no-cache`.
- **Controllers:** `GameController` owns the in-game blocked → done rewrite, stall → caught, caught and ask-back;
  `ClientLifecycle` the close fan-out (engine, logo, drive, pages); `SkillServerController` hello / things / answers /
  learning / person / the page announce; SkillHub = `ThingsStore` + `DriveLease` + `AskSlot`; `MotionController` owns
  its calibration (`setCpm`, `resetCpm`, `resetRoll`, `setGyroScale`, each saving itself). `logo/wire_types.h` (AskQ,
  SkillKind, SkillEnd, MoveEnd) breaks the core ↔ logo include loop.
- **Then done (2026-12-15):** one generated descriptor per engine word (S-B4) - R36.1.

```mermaid
classDiagram
  class GameController { +onStall(now) bool; +filterEnd(PrimitiveEnd); +sendState(fd) }
  class ClientLifecycle { +onClose(fn); +closed(fd, now) }
  class SkillServerController { +onHello; +onPageHello; +onThings; +onAnswer; +onLearning; +onPerson; +tick() }
  class SkillHub
  class ThingsStore
  class DriveLease
  class AskSlot
  class CommandRouter
  CommandRouter *-- SkillServerController
  SkillServerController --> SkillHub
  SkillHub *-- ThingsStore
  SkillHub *-- DriveLease
  SkillHub *-- AskSlot
```

```mermaid
sequenceDiagram
  participant L as link task
  participant R as ring 24 KB PSRAM
  participant H as httpd task
  L->>R: acquire / copy fd + text / complete
  L->>H: queue sendWork if none pending
  loop up to 16 items or 8 KB
    H->>R: receive item
    H->>H: httpd_ws_send_frame_async(fd, text)
    H->>R: return item
  end
  H->>H: re-queue if items remain
```

### R36.1 The engine words from one generated table (review S-B4, 2026-12-15; Tank Logo LLD §29.10)
- `logogen` emits, from the `wire:` blocks in `words.yaml`, `gen::SkillKind`, `gen::AskQ`, `gen::WireKey` /
  `kWireKeys[]` and one `gen::EngineWord` per skill (`kSkills[]`) and per question (`kAsks[]`): its `kWords` index,
  wire name, `run`, `look_for`, `game`, `person` (a game word), `value` (gives a value) and up to two keys.
- `logo/wire_types.h` names the generated enums (`using SkillKind = gen::SkillKind`) and reads the rows:
  `engineWord(k)`, `isMapAsk` (= `run`), `isGameWord` (= `person`), `carriesLookFor`, `givesValue`, `isNewMove`
  (`look_for` and no value). The enum order is the old one (the game words last), so no stored value changes.
- **Readers, each one loop over the row's keys instead of a switch per word:** `Compiler::role` (skill or question by
  the word's index); `effectWord` (the Logo name); `Mapper::engineInputs` (inputs → `Action`: thing / person, spot,
  GOTO's place, SETXY's two numbers, a number into its slot, LOOKSTILL's seconds as ms); `actionText`
  (`engineText`); `jsonSkillStart` / `jsonSkillAsk` (`wireArgs`: `"key":value`, GOTO by name `"place"`, then
  `"look_for"`; `"run"` when the row says so; `"game":true` only on a `game` row in a game run).
  `RunController::carryAi` uses `givesValue` / `carriesLookFor`; the simulator `givesValue` and `hasKey` (a `to` key: a spot to draw; `s` / `ms`: its time). Gone: `kSkillNames`, `kAskNames`, `kAskArgs`,
  `kSkillWords`, `kAskWords`, the compiler's 28 skill / question rows, `moveArg` / `gameArg` / `skillArg`,
  `gameSkill` / `moveSkill` / `inputs`, and the text switches.
- **Unchanged:** every byte on the wire and every Logo text (`test_engine_word_golden`, untouched, green); the web
  pages (`words.json` has no `wire`). Bridge flash 1 445 491 → 1 444 443 B; static RAM 78 620 B (same).

```mermaid
classDiagram
  class EngineWord {
    <<generated words.h>>
    +uint8 word
    +const char* wire
    +bool run
    +bool look_for
    +bool game
    +bool person
    +bool value
    +uint8 n_keys
    +WireKey keys[2]
  }
  class wire_types_h { <<logo>> +engineWord(SkillKind|AskQ) +isMapAsk() +isGameWord() +carriesLookFor() +givesValue() +isNewMove() }
  class Compiler { +role(word, arg) WordRole }
  class Mapper { +ask() +skill() -engineInputs(EngineWord) -setNumber(WireKey, milli) }
  class effects_text { <<logo>> -engineText(EngineWord, Action) -keyText(WireKey) }
  class ws_json_skill { <<core>> +jsonSkillStart() +jsonSkillAsk() -wireArgs() -wireKey() -runArg() }
  class RunController { +carryAi() }
  wire_types_h ..> EngineWord : kSkills / kAsks
  Compiler ..> EngineWord
  Mapper ..> wire_types_h
  effects_text ..> wire_types_h
  ws_json_skill ..> wire_types_h
  RunController ..> wire_types_h
```

```mermaid
sequenceDiagram
  participant V as Vm (EFFECT kSkill, sub = SkillKind)
  participant M as Mapper
  participant G as gen::kSkills[sub]
  participant R as RunController
  participant J as jsonSkillStart
  V->>M: Effect(kind, sub, args)
  M->>G: keys, game
  M->>M: one input per key into Action
  M-->>R: Action
  R->>G: carriesLookFor / givesValue / isNewMove
  R->>J: Action (+ LOOKFOR thing), run
  J->>G: wire name, run, keys, look_for
  J-->>R: {"t":"skill_start","id":7,"run":3,"skill":"goto_near","to":[x,y],"cm":45}
```

- **Size rules (review S-W1, design-notes §290.1):** `scripts/size_check.py` also covers `firmware/esp32/web/*.html|js|css`
  (not `generated/` or `test/`): 400 lines a file like C++, with per-file budgets from 2026-12-15's sizes for the four
  long pages (logo.html 780, ai.html 920, basic_drive.html 980, settings.html 1050). `pack_web.py` gives
  `/manifest.webmanifest` a 384 B gzip budget. No limit is raised without an owner decision.

## R37. The library's bridge side: the developer switch, the Logo runner on the laptop (Spec 11 Part 3; design-notes §277-§282; Tank Logo LLD §31, AI engine LLD §31 — approved 2026-12-08)

### R37.1 The developer switch (design-notes §277.3)
- One bridge NVS value, **`logo_lib`** (bool, default off), set through the existing **`calib`** message
  (`calib {"logo_lib": true|false}`), like `counts_per_m` / `gyro_scale` / `game_cap`: from the driver only, and
  **`BUSY` while a Logo program runs** (`LogoController::running()`, not only `motion_active()`).
- **No button confirm** (my call: a developer toggle that changes no safety setting; the owner may want the button).
- Refused with `kUnavailable` when the library image did not build at boot (logged).
- On `/settings` a new **Developer** group with one toggle, "FIND / WANDER / EXPLORE in Logo (testing)". `calib`'s
  reply and the `/logo` page's hello carry `logo_lib`, so `/logo` shows "Logo FIND" beside the program name while it
  is on.
- **The check reads it at compile time:** the Logo worker reads `logo_lib` as an atomic; a change empties the
  `CheckBox` (`CheckBox::clear()`, new, under its existing mutex, from the link task), so the next RUN checks again
  (Tank Logo LLD §31.3).
- Deleted at the replacement (Tank Logo LLD §31.10).

### R37.2 The Logo runner on the laptop
- **Why:** the sim comparison must run the tank's own reader, compiler and runner (one Logo, design-notes §271.6,
  §277.2), not a second one in Python.
- **`[env:host_runner]`** in `firmware/esp32/platformio.ini`: the `native` sources (`core/`, `app/`, `logo/`,
  `fakes/`) without `src/main.cpp`, plus `src/host/runner_main.cpp`; `pio run -e host_runner` builds PlatformIO's
  `program`, which `tools/sim/build_runner.sh` copies to `tools/sim/bin/cq-logo-run` (git-ignored).
- **What is real:** `LogoController`, `RunController`, the `Vm`s, `SkillHub`, `checkProgram` with the
  `LibraryImage` (and `Caps.things` from the engine's hello, as on the tank), the list pool, and the skill-message
  routes of `CommandRouter`. **What is faked:** the controllers the router and `LogoController` need besides
  (drive, motion, settings, tank app, telemetry publisher, replies, event log, body link) and `LogoController`'s
  hooks (claim, keep, take, start_motion, stop_tank, release, uno_request, start_skill, end_skill, game_*) -
  reusing the wiring `test_command_router` and `test_logo_controller` already have, moved to `src/host/` so tests and
  runner share it.
- **Its link: JSON lines on stdin / stdout**, one frame per line: `{"fd":N,"text":"<frame>"}` both ways. fd 1 = the
  engine; fd 2 = the runner's own "page" (it issues `logo_run` itself from `--program`, and reads `logo_line` /
  `logo_ended`). `tools/sim/host_link.py` (Python, asyncio) serves fd 1 as the bridge's WebSocket on `127.0.0.1` for
  the engine and keeps the run's record. The C++ stays free of a WebSocket library.
- **`HostBody`** (the Uno and the camera, faked from the sim's lines - AI engine LLD §31.4):
  - `sim_telem {yaw_cdeg, distance_mm, x_mm, y_mm}` → the `RunTelem` the runner reads (`HEADING`, the sonar, the
    `/logo` path); `TIMER` and the clock from the host's monotonic clock;
  - **the sonar's stop:** during a lease's drive, a `distance_mm` at or under the bridge's stop distance ends the
    drive primitive `kBlocked` (`skillPrimitiveEnded`), as the Uno's brake event does on the tank - so `ENDED
    "blocked` and today's 7024 happen in the sim;
  - `LOOK` / `LOOK AHEAD` from the program → `sim_cam {pan, tilt}` to the engine (sim only); `cam_set` from the
    engine is accepted (as the bridge does) and does nothing else;
  - `skill_drive` frames are taken by the real `SkillHub` (the lease's 300 ms deadman stays on - it is what the
    engine's frames keep alive);
  - a child's motion word (`FORWARD`, `RIGHT` ...) ends the run "not in the sim" (the comparison runs only the AI
    words).
- **Arguments:** `cq-logo-run --program FILE.logo --library on|off`; its last stdout line is the run's end (code,
    seconds, end line).

```mermaid
classDiagram
  class RunnerMain {
    +main(argc, argv) int
    -loop()
  }
  class StdioLink {
    +readLine() optional~Frame~
    +write(fd, text)
  }
  class HostBody {
    +onSimTelem(line)
    +telemetry() RunTelem
    +brakeDuringLease() bool
    +cam(pan, tilt)
  }
  class HostWiring {
    +fakes for drive, motion, settings, tank app, publisher, replies, log, body link
    +hooks for LogoController
  }
  class LogoController
  class RunController
  class SkillHub
  class LibraryImage
  RunnerMain *-- StdioLink
  RunnerMain *-- HostBody
  RunnerMain *-- HostWiring
  HostWiring *-- LogoController
  LogoController *-- RunController
  LogoController --> SkillHub
  RunnerMain ..> LibraryImage : built at start
```

- `RunnerMain::loop` ticks every 2 ms, as the link task.

#### R37.2.1 As built (Plan S1, 2026-12-18)
- **Real, not faked:** `src/host/host_bridge.cpp` builds the link task's own controllers - `BodyLink`, `UnoChannel`,
  `MotionController`, `DriveController`, `SettingsController`, `TankAppController`, `UnoEventRouter`,
  `TelemetryPublisher`, `GameController`, `ClientLifecycle`, `SkillHub`, `LogoController`, `CommandRouter` - wired
  with the same hooks as `net/link_task.cpp` (one `Parts` object per bridge; a test makes a fresh one). Only the
  ports are the host's: the recording `fakes/` for the sockets and the flash, a `CheckBox` checked in place for the
  Logo worker (the engine's things in `Caps`, as on the tank). The test wiring stayed where it was (no shared
  `HostWiring`): two wirings to keep in step with `link_task.cpp`, the tank's and the laptop's. Checklist: every
  `g_x.set…` / `g_x->set…` call in `link_task.cpp` has its `P->x.set…` in `host_bridge.cpp` (the final review found
  `wireSettingsAndTank` missing - a page's `calib` crashed the runner; fixed, tested).
- **`HostBody`, the laptop Uno (as the Uno Lite):** answers `HELLO_REQ` with the Lite's caps (encoders, audio / LED -
  so the bridge does TURN / MOVE / skill drives itself, as on the tank) and ACKs every acked frame; sends
  `TELEM_FAST` every 20 ms from the newest `sim_telem`: the heading, `yaw_rate` from successive headings (0.1 °/s,
  + left), both tracks' counts (7.514 counts / mm, 95 mm half track: a turn moves them apart), the sonar
  (`distance_mm` 0 = no echo → 65535) and the **blocked flag while the newest DRIVE / DRIVE_RATE goes forward with
  the sonar at or under the stop distance** - the Uno's brake, so a lease's drive ends `kBlocked` (7024) through the
  bridge's own path. `CAM_SET` (servo 0.1°, 900 centre, right / up the smaller) goes back to degrees for `sim_cam`.
  A motion word (FORWARD / BACK / RIGHT / LEFT / ARC / PIVOT / HOME / GO) is refused at the host's `start_motion`
  hook and the run ends "not in the sim" (final review I3: the bridge would run it over DRIVE_RATE and the sim,
  which does not move the body for it, would read a stuck track, 7044).
- **`cq-logo-run`** (`src/host/runner_main.cpp`, `env:host_runner`; the `bridge` image excludes `src/host/` and
  is main's code - only the build stamp, time and git hash, differs): fd 1 = the engine, fd 2 = its own page
  (hello, `logo_run`, a ping each second). It checks and
  starts the program once the engine's hello and things are in (or `--wait-engine-s`, default 10) **and the laptop
  Uno is online** (a run before is refused BODY_OFFLINE); a refused `logo_run` ends it. Its last line:
  `{"fd":0,"end":{"code":N,"s":S,"line":L}}` (code 0 = finished). Loop: 2 ms, as the link task.
- **`tools/sim/host_link.py`**: starts the runner, serves `ws://127.0.0.1:PORT/ws` to one engine (`open` / `close`
  reach the runner as lines), keeps `run.jsonl` (every frame with its monotonic time), prints the end line (exit 0)
  or `runner_failed` (exit 3), and closes the engine's socket either way. `tools/sim/build_runner.sh` builds the
  runner into `tools/sim/bin/` (git-ignored); `tools/sim/README.md` says how to run it.
- **Real time:** the runner's lease deadman is the tank's 300 ms. A laptop that starves the engine ends a word 7052,
  as on the tank (design-notes §302); the comparison marks such a run `stalled`.

```mermaid
classDiagram
  class RunnerMain {
    +main(argc, argv) int
    -start(src, now) uint32
    -flush(s)
  }
  class StdioLink {
    +parse(line)$ Frame
    +format(fd, text)$ string
  }
  class HostBridge {
    +bridgeBegin(stop_mm, now)
    +bridgeText(fd, text, now)
    +bridgeStep(now)
    +bridgeCheck(src, why) uint32
    +bridgeBodyReady() bool
  }
  class Parts {
    +link: BodyLink
    +motion: MotionController
    +skills: SkillHub
    +logo: LogoController
    +router: CommandRouter
    +body: HostBody
  }
  class HostBody {
    +onSimTelem(json, now_ms)
    +tick(now_ms)
    +camChanged(pan, tilt) bool
    +motionWord() bool
  }
  class HostLinkPy {
    <<tools/sim/host_link.py>>
    +serve_engine(ws)
    +from_runner()
  }
  RunnerMain --> StdioLink
  RunnerMain --> HostBridge
  HostBridge *-- Parts
  Parts *-- HostBody
  HostBody --> BodyLink : frames as the Uno
  HostLinkPy --> RunnerMain : stdin / stdout lines
```

### R37.3 Safety
- On the tank nothing changes in the brake, the deadman, link loss, STOP, the play area or game mode. With the switch
  on, a sonar stop still ends a FIND 7024 (owner §279.3); the stop itself is the Uno's, as today.
- The laptop runner never talks to a tank; the engine's `--sim` refuses a non-loopback host (AI engine LLD §31.4).
  The sim keeps the lease deadman on: it is never "fixed" by turning it off.

### R37.4 Tests
- Native: `calib logo_lib` from a non-driver → refused; while a program runs → `BUSY`; with no library image →
  `kUnavailable`; a change empties the `CheckBox`.
- `cq-logo-run` runs `SAY 1` and a `FIND` against a scripted engine on stdin (one host test); a `distance_mm` under
  the stop distance during a lease ends it `kBlocked`.
- The sim comparison itself is the AI engine's `tools/sim/compare.py` (AI engine LLD §31.6).

### R37.5 As built (Plan S2, 2026-12-22)
- **`calib {"logo_lib": bool}`** (`SettingsController::onLogoLib`): the driver only (`NOT_OWNER`), `BUSY` while
  `LogoController::running()`, `UNAVAILABLE` when the hook says no (no library image, NVS refused, or the check box
  busy for 50 ms); set at once, no button. The reply is `confirmed "logo_lib"` then the calib message, which now
  ends `,"logo_lib":true|false` (`MotionController::setLogoLibSource`).
- **NVS** `cq_motion/logo_lib` (`ports::loadLogoLib` / `saveLogoLib`, default off). At boot the Logo worker builds the
  `LibraryImage` once in PSRAM from `generated/library.h` (log `logo: library <steps> steps, <words> words`, or
  `logo: library 70xx line n - the tank's Logo FIND stays off`) and turns the switch on only when NVS says on and the
  image built.
- **Review Focus 3, both ways:** `logoLibrarySet` saves, sets the atomic and `CheckBox::clear()`s under the box mutex;
  `logoCheck` reads the switch before the check and puts the program in the box as not runnable when it changed
  meanwhile. A RUN of an older number gets "check again".
- **Every open page** gets the new calib after a switch change (design-notes §305); the page shows no "Done" for it.
- **`/settings`**: a **[ DEVELOPER ]** card with one button (`kLib`, ON / OFF) reading the calib reply. **`/logo`**:
  the read-only built-in `library` (the library's own text) listed under **[ THE TANK'S OWN ]**; like every built-in
  it saves only as a copy (SAVE AS). The "Logo FIND" label by the program name was left out: `/logo` had ~480 B of its
  35 KB budget left (35 359 B packed).
- **The laptop runner** (`host_bridge.cpp`) has the same hooks; `bridgeSetLibrary(bool)` builds the image at the first
  switch-on; `cq-logo-run --library on` turns it on before the page connects (a library that does not build ends
  `{"code":-1,"why":"library"}`).
- **Sizes** (the `bridge` build, main `555266a` → `77a45d3`): flash 1 448 163 → 1 461 195 B (+13 032 B: the library
  text, 7 732 B, and its reader / compiler / run code; 48.5 % of 3 014 656), RAM 78 620 → 78 804 B; the source
  archive (`pack_source.py`) 1 812 558 → 1 842 106 B of the 1 966 080 B partition. PSRAM: each `Program` grows by the image's room (944 steps, 128 constants, 32 list
  items, 864 text bytes, 59 procedures ≈ 9.9 KB), three of them (the check's, the box's, the running one) plus the
  `LibraryImage` ≈ 40 KB.
- **GCC 15** (Ubuntu 26.04, where the sim ran) refused three spots clang lets pass with `-Werror`
  (`CamSettings` raw copy, a client name, two range texts); fixed in `8bec91d`, same behaviour.

```mermaid
classDiagram
  class SettingsController {
    +onCalib(fd, id, cmd, now)
    -onLogoLib(fd, id, on)
  }
  class Hooks {
    +set_logo_lib(bool) bool
    +logo_running() bool
  }
  class LogoWorker {
    +logoLibraryOn() bool
    +logoLibrarySet(bool) bool
    -LibraryImage* g_lib
    -atomic~bool~ g_lib_on
  }
  class CheckBox {
    +put(program, name) uint32
    +take(prog, out, name) Take
    +clear()
  }
  class LibraryImage {
    +build(src, len, CheckSpace&) bool
    +procOf(word) int8
    +ok
  }
  class MotionController {
    +sendCalib(fd)
    +setLogoLibSource(fn)
  }
  SettingsController --> Hooks
  Hooks ..> LogoWorker : link task
  LogoWorker --> LibraryImage : built once at boot
  LogoWorker --> CheckBox : clear on a switch change
  MotionController ..> LogoWorker : calib's logo_lib
```

```mermaid
sequenceDiagram
  participant P as /settings (driver)
  participant S as SettingsController
  participant W as Logo worker
  participant B as CheckBox
  P->>S: calib {"logo_lib":true}
  S->>S: driver? running? (NOT_OWNER / BUSY)
  S->>W: set_logo_lib(true)
  W->>W: image ok? NVS saved?
  W->>B: clear() (under the box mutex)
  W-->>S: true
  S-->>P: confirmed "logo_lib", calib {..., "logo_lib":true}
```

### R37.6 The laptop runner's step mode (Plan K6, AI engine LLD §42; design-notes §325 — approved 2026-12-27)
- `cq-logo-run --step`: the clock is the engine's. At start the runner prints `{"fd":0,"step":1}`. It reads stdin
  blocking (no `usleep`); a line `{"fd":0,"to_ms":T}` runs its loop in 2 ms steps (`bridgeStep(now)`, `flush`)
  from its time to T, stopping at the first step that wrote a frame for the engine (fd 1), and answers
  `{"fd":0,"at_ms":now}`. Engine frames that arrive between steps are taken at the runner's time. `nowMs()` and
  the router's `nowUs()` read the step clock. Only `src/host/` changes: `core/`, `app/` and `logo/` (the 300 ms
  lease deadman, the brake, the keep-out) are the tank's own code, untouched; nothing is flashed.
- Without `--step` the runner is today's, on `steady_clock` (the real-time path, `host_link.py`).
- **As built (2026-12-27):** the greeting is `{"fd":0,"step":1,"at_ms":1000}` (the step clock starts at 1000 ms,
  as the real one); the end line carries `"at_ms"` in step mode only; `host_bridge.cpp`'s microsecond clock (pong
  times) reads the step clock under `bridgeStepClock(true)`; `--step` takes no value (`parseArgs` drops it before
  reading the pairs). One 2 ms loop (`loopOnce`) serves both modes; only `src/host/` changed - nothing is flashed.
  Measured through `RunnerPipe`: a FIND whose engine stops sending ends 7052 at 302 virtual ms (the first 2 ms step
  past 300), and the engine hears `skill_end` `deadman` before the run's end line.

## R38. Review fixes (2026-12-25, design-notes §316)

- **A STOP before its socket's open is answered:** the help page's own socket sends hello + stop at once and the STOP
  jumps the queue ahead of the open. `DriveController::onStop` registers the waiter before the client check and
  `UnoChannel::waitStop` takes any fd; `Replies` sends only to a client, so the answer goes out once the open is
  handled (the STOP itself was always applied).
- **Motion a body could run itself is never forwarded:** every caller refuses `Route::kForward`; a test pins it. The
  game keep-out sits on DRIVE frames only, so forwarding TURN / MOVE / DRIVE_RATE must first pass the game gate.
- The game flag, the fail-closed game hooks and the link timing: Tank Logo LLD §27.10, R34.20, protocol-generator
  LLD (generated by the generators, 2026-12-25).

## R39. Flash saves, one wiring, STOP never behind a send (2026-12-25, design-notes §317)

From the 2026-12-25 review (P2.4, P3 "the wiring exists twice", P2.7) and the §316 minors. Branch `dev-bridge`.

### R39.1 The learned coast and roll-on: saved later, while idle

- The learned value changes in RAM at once, as before (the next turn or move uses it).
- The flash write no longer happens after the turn or move, while the next primitive runs.
- `MotionController::tick` writes it, only when all of these hold:
  - the tank is idle: no primitive, no program (`logo_fd() < 0`), no roll-on watch, both PWMs 0;
  - the value differs from what the flash holds;
  - `kLearnedSaveGapMs` (30 s) has passed since the last try.
- The limit is per value: coast and roll-on are two NVS keys, at most one write each per 30 s.
- A failed write waits a whole gap too (no NVS retry every 2 ms).
- The first write waits 30 s after power-on. A power-off loses what was learned since the last write (a long
  program writes only after it ends).
- The calibration reset still writes at once (the owner pressed it) and marks the flash value.
- `core::DeferredSave` holds the rule (the stored value and the last try); not moved to another task, because a flash
  write stalls both cores.

### R39.2 One wiring for the tank and the laptop

- `app/bridge_wiring.{h,cpp}`: `wireAll(BridgeParts, PlatformHooks)` wires every hook; `stepAll(now)` is the
  controllers' part of one link loop, in the tank's order.
- `net/link_task.cpp` keeps the RTOS loop, the UART, the queue and the status. `host/host_bridge.cpp` keeps the fakes
  and the HostBody.
- The platform points (`PlatformHooks`): take a checked program, start a Logo motion (the sim refuses body words;
  nullptr = `MotionController::startLogo`), the clock, the library switch on / set, the things lock.
- The lambdas reach the parts through one static copy of `BridgeParts` (pointers; the platform owns the objects).
- Pin test (`test_host_runner`): every slot of the game, Logo, router-game, motion, settings and event hooks is set,
  and the drive gate is in place. Dropping one hook line fails it.

```mermaid
classDiagram
  class BridgeParts {
    BodyLink* link
    LinkOwner* owner
    DriveController* drive
    MotionController* motion
    GameController* game
    LogoController* logo
    CommandRouter* router
    UnoChannel* uno
    ...
  }
  class PlatformHooks {
    take()
    start_motion()
    now_ms()
    library_on()
    library_set()
    things_lock()
  }
  class bridge_wiring {
    +wireAll(BridgeParts, PlatformHooks)
    +stepAll(now)
  }
  bridge_wiring --> BridgeParts
  bridge_wiring --> PlatformHooks
  link_task ..> bridge_wiring : the tank
  host_bridge ..> bridge_wiring : the laptop (sim)
```

### R39.3 A STOP is never read behind a WebSocket send

- The httpd task receives every STOP and also sends every WS message. A blocking send to a stuck phone held it up
  to 1 s.
- Now the send pass (`core::WsSender`, ports in `http_server.cpp`) never writes to a full socket:
  - a zero-wait `select()` asks whether the socket can take a frame;
  - lwIP calls a socket writable only with at least `TCP_SNDLOWAT` (2873 B of 5744) free, so a message up to that
    size never waits;
  - a full socket: the message is held for that client only (its own order kept; up to `kWsHeldPerClient` 16, one
    more closes it) and the other clients go on (deep review 2026-12-25: a pass-wide hold made every client wait);
  - the next pass tries it again: on the next message, or on the link task's 100 ms kick (`wsKick`);
  - no progress for 1 s (today's limit): the client is closed with its held messages.
- A WS socket's send timeout is 100 ms (`kWsSendTimeoutMs`, was 1 s). It bounds only a frame bigger than the free
  space at "writable" (the big replies, up to 3.6 KB).
- A WS session's send override (`sendWhole`) turns a short write (the timeout ran out part-way) into a failure, so a
  cut frame always closes the client (it reconnects) instead of running into the next frame.
- While one client's messages are held, only that client waits; the STOP's ack and the engine's messages to the
  others go on (deep review 2026-12-25).
- The STOP's own path is unchanged (front of the link queue, the StopBarrier).
- Superseded by R40 (page bodies now go to page workers). Was: page bodies (30-38 KB gzipped, first loads and after
  an OTA) are still sent on the httpd task. Each
  partial send gets a fresh 1 s timeout, so a slowly draining phone loading a page can hold a STOP for several
  seconds. A 304 (the usual reload) has no body. Next step if needed: serve page
  bodies from their own worker with async requests, as `/logo/*` and the stream do.

```mermaid
sequenceDiagram
  participant L as link task
  participant H as httpd task
  participant P as stuck phone
  participant A as laptop
  L->>H: ws message for P (ring + work)
  H->>H: select(P) = full: hold it, end the pass
  A->>H: {"t":"stop"}
  H->>L: STOP to the queue front (read at once)
  L->>L: STOP to the Uno (urgent slot)
  L->>H: wsKick (100 ms)
  H->>H: select(P) still full ... after 1 s: close P, send the rest
```

- Only compile-checked on the ESP32 (select, the send timeout, the override): needs a tank check - one phone asleep
  mid-run, STOP on the laptop.

### R39.4 STOP answers: a late open, a closed socket

- A STOP that comes before its socket's open (R38) is answered even when the Uno's ack beats the open:
  `UnoChannel` keeps the answer (held) and sends it from `onClientOpen`.
- A held answer lasts the STOP's resend window, `kStopResendMs × kStopMaxSends` (500 ms) from the STOP; then it is
  dropped.
- A socket's close drops its STOP waiters (`UnoChannel::onClientClose`, called first in
  `DriveController::onClientClose`, also for a socket that never became a client). A new socket on the same fd never
  gets an old id's answer.
- Left: if a new socket on a reused fd sends a STOP that jumps ahead of the old socket's queued close, that close
  drops the new waiter (the STOP is still applied; only its answer is lost).

## R40. Page bodies off the httpd task (2026-12-25, design-notes §318)

Follows R39.3's open point. Branch `dev-pages`.

### R40.1 The problem

- The httpd task (port 80) receives every STOP over the WebSocket and also sent every page body (`/`, `/settings`,
  `/logo`, `/ai`, `/help`: 14-38 KB gzipped).
- `httpd_resp_send` loops over partial sends, and each partial send gets a fresh 1 s send timeout. A phone that
  drains slowly could hold the task, and so every STOP read, for several seconds.

### R40.2 The rule

- The httpd task decides; it never sends a body that could wait (`core::routePage`):
  - If-None-Match names the asset's tag: **304**, no body, sent in place (unchanged from E-B3);
  - a body ≤ `kPageInlineMax` (2048 B, e.g. the manifest) on a socket that a zero-wait `select()` calls writable:
    sent in place. lwIP calls a socket writable only with at least `TCP_SNDLOWAT` (2873 B) free, so the header block
    plus body never waits;
  - anything else goes to a **page worker**.
- The handover (`handOver` in `net/web_routes.cpp`):
  1. take a slot (`core::PageSlots`, `kPageJobsMax` = 2, waiting + being sent). None free: **503** at once (`Retry-After: 1`, `no-store`),
     with a tiny page that loads itself again after 1 s (browsers do not retry a 503 on their own). Only the five
     HTML pages reach a worker (the icon is 1.3 KB, the manifest 263 B), so this needs a third page load at the
     same time;
  2. `httpd_req_async_handler_begin`: the request copy. The server leaves the socket out of its `select()` until
     the copy is completed;
  3. the copy into a FreeRTOS queue as long as the slots, so a post with a slot never fails (handled anyway: the
     copy is completed and the original answered 503).
- Two page workers (one per slot, so one slow phone never holds another's page): created once at start-up, core 0,
  priority 4. That is below the httpd task's 5, so the httpd task always runs first. Stack 6 KB, as the stream
  workers (not measured: the tank check reads the high-water mark).
- The worker's send (`core::PageSender`):
  - writes the 200 header block itself, byte for byte as `httpd_resp_send` did (status, Content-Type,
    Content-Length, Cache-Control `no-cache`, ETag, Content-Encoding `gzip` when zipped);
  - then the body, with `httpd_send`, which returns partial counts. Each call waits at most the socket's 1 s send
    timeout;
  - gives up after `kPageStallMs` (3 s) with no byte taken (a phone that stopped reading), or after `kPageTotalMs`
    (15 s) in all (a dribbling phone). Socket error: at once.
  - Same content and caching: the same bytes, tag and headers. A 304 still has no body.
- After the send: `httpd_req_async_handler_complete`. It also wakes the server's `select()` (IDF 5.5 sends a ctrl
  message), so the socket's next keep-alive request is read at once.
  - Given up (deep review 2026-12-26 I1, `core::finishPage`): `shutdown(fd, SHUT_RDWR)` while the worker still owns
    the session, then the slot back, then `complete`. httpd's next `select()` sees the dead socket and deletes the
    session itself. No close is queued by fd number: after `complete` the httpd task (priority 5, same core) can run
    before the worker, delete a reset session and accept a new client on the same number - a queued close then hit
    that client (it could be a WebSocket carrying STOP; IDF 5.5.5's `lru_counter` guard no longer protects new
    sessions), and with the ctrl queue full (`httpd_queue_work` does not wait) the close was lost. A body cut short
    never stays on a keep-alive socket.
  - The slot is given back on every path, before `complete` (a request httpd reads at once is not refused 503).
  - The stream (port 81) still uses complete + trigger_close (tank-proven there, no STOP on port 81); moving it to
    the same order is a later change with its own tank check.
- If the workers cannot be started, bodies are sent in place as before R40 (logged).
- Unchanged on the httpd task: `/info` (≤ 2 KB JSON, dynamic, under the send buffer), the redirects, the Logo
  handlers (already async), the WebSocket.

### R40.3 ESP-IDF limits (IDF 5.5.5, the Arduino 3.3 libs)

- **No fixed cap on async requests.** Each copy is heap: `httpd_req_t` + aux + the scratch header buffer + the
  response-header array (about 1-2 KB). It holds its socket out of the server's `select()` (`for_async_req`).
- **LRU purge skips async sessions** (`httpd_sess.c`, `HTTPD_TASK_FIND_LOWEST_LRU`: "only close sockets that are not
  in use"). A page being sent is not *picked* for the purge. Not strictly never: a purge close already queued for an
  idle keep-alive session before its `GET` went async still runs (the close does not check `for_async_req`). Rare,
  needs a full socket table; the Logo jobs share it. Left as is (deep review M1).
- **503 churn** (deep review M2): with 4 WebSocket clients and both page slots busy, each 1 s refresh of the busy
  page is a new connection, which purges the least recently active WebSocket; it reconnects. This can repeat while a
  stalled job holds its slot (up to ~16 s). Accepted: it needs two stalled page loads and 4 clients at once.
- **The cost of that:** when all 6 sockets are async, a purge finds nothing to close. The listen socket stays
  readable, and the httpd task loops on it until a job ends. So the async jobs on port 80 stay below
  `max_open_sockets`: at most 2 pages + 1 Logo job = 3 of 6, and a purge always finds a socket.
- This is the same rule as the IDF `async_requests` example: `max_open_sockets` > async requests, so a 503 can
  still be answered.
- **`max_open_sockets` stays 6** (4 WebSocket clients + 2 page loads). Each server also holds 3 sockets of its
  own (`listen_fd`, `ctrl_fd`, `msg_fd`): port 80 6 + 3, port 81 2 + 3 = 14 of lwIP's 16. The engine's links are
  port-80 WebSocket clients, not extra sockets. That is why 6 cannot grow.
- **A change from before R40:** an in-flight page is now exempt from the purge. So with 4 WebSocket clients and
  2 page jobs, a 7th connection evicts a **WebSocket client**. The purge happens at accept, before any 503.
  - The victim is the least recently active session, so a phone that is driving is the least likely one. It
    reconnects.
  - Before R40, the page socket itself could be the one purged.
- Port 81 (the stream, 2 viewers, no purge) is untouched. `/source.tar.gz` (1 MB) stays on port 81's httpd task,
  which carries no STOP (R3.11).

```mermaid
sequenceDiagram
  participant P as slow phone
  participant H as httpd task
  participant W as page worker
  participant A as laptop (WS)
  participant L as link task
  P->>H: GET /logo (no matching tag)
  H->>H: slot taken, async copy, queue
  H-->>W: request copy
  Note over H: returns at once
  W->>P: header + body, partial sends (≤ 1 s each)
  A->>H: {"t":"stop"}
  H->>L: STOP to the queue front (read at once)
  W->>P: ... no byte for 3 s (or 15 s in all)
  W->>H: cut short: shutdown(fd); slot back; complete(copy)
  W->>W: slot given back
```

```mermaid
classDiagram
  class PageSlots {
    +take() bool
    +give()
    +used() uint8
  }
  class PageSender {
    +send(PageTxPort, PageBody) Result
    -sendAll(port, buf, len) Result
  }
  class PageTxPort {
    send(ctx, buf, len) int
    now(ctx) uint32
  }
  class web_routes {
    serveAsset(req)
    handOver(req)
    servePage(copy)
    pageWorker()
  }
  web_routes --> PageSlots
  web_routes --> PageSender
  PageSender --> PageTxPort
  web_routes ..> routePage
```

### R40.4 Tests and the tank check

- Host (`test_page_send`, 14 cases): the route, the slots' cap and give-back, the header block, partial sends (every
  byte in order), timeouts with progress between, a stalled phone, a dribbling phone, a broken socket, a `millis()`
  wrap.
- `httpd_send` from a worker: IDF's task check (`httpd_validate_req_ptr`) is compiled only with
  `CONFIG_HTTPD_VALIDATE_REQ`, which the Arduino libs leave off. The `/logo` and stream workers already send from
  their own tasks.
- Only compile-checked on the ESP32 (the async copy, `httpd_send`, the workers): needs a tank check.
  - A plain `curl --limit-rate` proves little, because the laptop's receive buffer swallows a 38 KB page.
  - Use a "stalled reader": a Python socket with `SO_RCVBUF` 1024 set **before** `connect`. It sends
    `GET /logo HTTP/1.1` with no `If-None-Match` and never reads.
- Tank check (tank on a stand; the stream open on one viewer throughout):
  1. **STOP:** a stalled reader running. Drive from the laptop's WS client and send STOP. The ack comes as fast as
     with no reader (≤ ~100 ms). The stalled socket is closed about 3-4 s after it stopped taking bytes; the log
     shows `http: /logo to fd N stalled - closed`.
  2. **Dribbling reader:** reads 100 B/s. It is closed at about 15-16 s (`too slow`).
  3. **Busy:** two stalled readers and ≤ 3 WS clients, then a page on a phone. It answers 503 at once and loads by
     itself once a reader is closed. With 3 WS clients the page is the 6th socket, so nothing is purged.
  4. **Purge:** the same with 4 WS clients. One WS client (the least recently active) drops and reconnects; STOP
     still works from the others.
  5. **Keep-alive:** no WS client open; two page requests on one connection (`curl -s -o /dev/null -o /dev/null
     http://tank/ http://tank/logo -w '%{time_total}\n'`). The second is not delayed (the wake after `complete()`).
  6. **Same bytes:** each page's body hash and headers equal the old build's (`curl -sD- --compressed`); a request
     with the page's `If-None-Match` gets a 304 with no body. The manifest and icon still load (in place).
  7. **Stack:** the `cq-page` workers' high-water mark (`uxTaskGetStackHighWaterMark`) after steps 1-6, if a debug
     build can print it.

## R41. The bridge's controllers: one lease session, one motion-trait table, Logo and Game through two small ports, settings in three (Spec 14 item 7; design-notes §326 — approved 2026-12-27; Plan K7)

### R41.1 Why (review bridge-core F5-F8, F11-F13)
- **The lease (F6):** one skill lease lives in five places - `SkillHub`'s `DriveLease`, `MotionService` (kSkill + id),
  `LogoController::m_skill_id`, `LinkOwner::m_lease_holder` and the runner. They agree only because
  `LogoController::endLease` calls the others in one order (id cleared first - the skill's own end calls back in -
  then ESCAPE off, the hub, `skill_end`, the motion and the holder through the `end_skill` hook). Starting a lease is
  spread over `startSkill` and two hooks. The next lease feature has to repeat that order by hand.
- **Motion word traits (F7):** which Logo actions move the body is written in six places that differ on purpose:
  `waitsForMotion` (effects.h: MOVE / TURN / ARC / PIVOT / HOME), `isMotion` (logo_actions.cpp: those + GO / HOLD,
  the motion layer carries them), `counted` (motion_controller.cpp: MOVE / ARC / PIVOT / GO need the encoders),
  `mainOnly`'s list (run_parts.cpp: + SPEED / LOOK / LOOKHOME / SKILL / AREA / LOOKFOR, and ASK RULEOUT / MISSED),
  the sim's body words (host_bridge.cpp: the waiting ones + GO, **not** HOLD - a skill sends a HOLD first), and
  `waits` (run_controller.cpp: WAIT / TONE / TICK, a timer, not motion). A new motion word missed in `counted` is a
  move without encoders that is not refused; missed in `mainOnly`, a LAUNCH part could drive.
- **Logo and Game (F5):** Logo calls seven `game_*` hooks; Game calls back `skill_caught`, `skill_kept_away` and
  `end_run`. The cycle is real and the calls are synchronous on purpose (caught, kept away and held end the move in
  the same loop pass); it is just invisible - 10 loose hooks, and `gameWired()` must list all seven by hand.
- **Settings (F13):** one controller and one 13-hook struct for WiFi (scan, save, mode, AP password, the double
  press), calibration (counts per metre, roll, gyro scale, the game cap), the Uno settings and trims, the developer
  switch and restart.
- **Small ones:** the runner keeps its own 300 ms / 1 s question limits beside `AskSlot`'s (F8 - one changed alone
  gives up while the hub still accepts the answer, or the other way); the camera's `900 - deg×10` is in
  `ws_codec.cpp` and `logo_actions.cpp` (F11); the code's DRIVE and STOP bypass `UnoChannel`, unlike R15.4's
  drawing (F12).

### R41.2 What changes (behaviour stays; every call keeps its order and its loop pass)
- **`logo::ActTraits` (effects.h):** one `constexpr` row per `ActKind` - `body` (the motion layer carries it and the
  program waits for its end: today's `waitsForMotion`), `carried` (the motion layer carries it: + GO / HOLD),
  `counted` (needs the encoders), `main_only` (only the main program), `sim_body` (the sim refuses it: `body` + GO),
  `timed` (a timer the runner waits on). `static_assert` that the table has a row for every kind. The six places
  read it; `mainOnly` keeps the ASK RULEOUT / MISSED case in code (a table keyed by kind cannot hold it).
  `drive_controller.cpp`'s `isMotion` is over `WsCmdKind`, another enum, and stays.
- **`app::LeaseSession`** (`app/lease_session.{h,cpp}`): the only code that starts or ends a lease. It holds the live
  id and a `LeasePort` (captureless hooks: `start_drive`, `end_drive`, `escaping`) and the hub. `start(fd, id, a,
  now, why)` and `end(tell, why, motion, now)` do today's steps in today's order; `id()`, `live()`. The pure core
  classes keep their own state (`DriveLease`, `MotionService`, `LinkOwner`); only the session writes to them for a
  lease. `LogoController` keeps the run and asks the session.
- **`GamePort` and `RunPort`** (app/game_ports.h): Logo's game hooks become one `GamePort` (start, ready,
  caught, end, backing, cap; ESCAPE's `escaping` mark is the lease's, on `LeasePort`); Game's three calls into Logo
  become one `RunPort` (caught, kept_away, end_run). Still captureless functions, still synchronous. `gameWired()` and the R39.2 wiring pin tests check
  every pointer of both structs, so a missing one still refuses a game program (7060).
- **Settings in three, one confirm desk:**
  - `ConfirmDesk` (app/confirm_desk.{h,cpp}): the one `ConfirmGate` and `ButtonRouter`, `ask(change, now)` (today's
    `askConfirm`), `take`, the tank's clock. **One** desk: one button press confirms exactly what it confirms today.
  - `WifiController`: scan, status, save / forget / mode, AP password, WiFi results, the double press's switch.
  - `CalibrationController`: calib read / set / reset, the gyro scale, the game cap (the MotionController hooks).
  - `SettingsController`: the Uno settings and trims, try, the developer switch, restart, the button (it routes a
    confirmed change by kind to the controller that applies it - today's `applyChange` switch), `tick`.
- **F8:** `logo::RunController` takes its limits from one header both sides read (`logo/ask_limits.h`: `kAskMs`
  300, `kMapAskMs` 1000); `core::AskSlot` uses the same constants.
- **F11:** `core::camServoDd(int32_t tenths)` (900 − tenths, the Uno's 0..1800); the page path still refuses an
  out-of-range angle, Logo still clamps - only the conversion is shared.
- **F12:** a note in R15.12 - DRIVE (BodyLink's gate) and STOP (from four places) leave without `UnoChannel` on
  purpose: DRIVE is streamed, not acked, and a STOP must never wait behind a queue.
- **Out:** F10 (MotionService's RateDrive / GoDrive split) and F5's `UnoActionCarrier` - not in Spec 14 item 7's
  change; F9 is done (R39 deferred saves).

### R41.3 Classes

```mermaid
classDiagram
    class LogoController {
      +onRun() onStop() tick()
      +onSkillEnd() onClientClose()
      +onCaught() onKeptAway() endWith()
      -LeaseSession m_lease
      -GamePort m_game
    }
    class LeaseSession {
      +start(fd, id, a, now, why) bool
      +end(tell, why, motion, now)
      +id() int32
      +live() bool
      -int32 m_id
      -LeasePort m_port
      -SkillHub* m_hub
    }
    class LeasePort {
      <<hooks>>
      start_drive(fd, id, now, why) bool
      end_drive(why, now)
      escaping(on)
    }
    class GamePort {
      <<hooks>>
      start ready caught end backing cap
    }
    class RunPort {
      <<hooks>>
      caught kept_away end_run
    }
    class GameController
    class SkillHub
    class ActTraits {
      <<constexpr table>>
      body carried counted main_only sim_body timed
    }
    class ConfirmDesk {
      +ask(change, now)
      +take(change) bool
      +press(now) ButtonAction
      -ConfirmGate m_gate
      -ButtonRouter m_button
    }
    class SettingsController
    class WifiController
    class CalibrationController
    LogoController *-- LeaseSession
    LeaseSession --> LeasePort
    LeaseSession --> SkillHub
    LogoController --> GamePort
    GamePort ..> GameController : wired to
    GameController --> RunPort
    RunPort ..> LogoController : wired to
    LogoController ..> ActTraits
    SettingsController --> ConfirmDesk
    WifiController --> ConfirmDesk
    CalibrationController --> ConfirmDesk
    SettingsController --> WifiController : confirmed change
    SettingsController --> CalibrationController : confirmed change
```

### R41.4 A lease ends (the order the pins hold)

```mermaid
sequenceDiagram
    participant W as why (deadman / done / close / caught / STOP...)
    participant L as LogoController
    participant S as LeaseSession
    participant G as LeasePort.escaping
    participant H as SkillHub
    participant P as LeasePort.end_drive
    W->>L: the event
    L->>S: end(tell, why, motion, now)
    S->>S: id = -1 (first: the drive's own end calls back in)
    S->>G: escaping(false)
    S->>H: endLease() if it holds this id; skill_end to the server if tell
    S->>P: end_drive(motion, now) - MotionService, LinkOwner holder
    L->>L: the runner hears the end (same loop pass)
```

### R41.5 Tests that guard it
- **Pins first, on today's code:** every way a lease ends (done, failed, deadman, server close, STOP / owner, stall /
  brake, caught, kept away, held, the program's end) gives the same hooks called in the same order and the same
  frames; every `ActKind` against each of today's six predicates; a settings change confirmed by one press, the
  double press, and a press with nothing waiting.
- **The sim, before and after:** `today.yaml --library both -j 4` in virtual time (Plan K6) at the base and after
  the trait table, the lease session and the game ports: the same row for every case (`wall_s`, `slow` aside) and
  the same decisions. The runner is rebuilt before every round. It covers the library's words and the lease, not the
  body's motion words, the games or the settings - the native pins carry those.
- **The wiring:** the R39.2 pin tests cover every pointer in `LeasePort`, `GamePort` and `RunPort`; a game program
  with one game pointer missing still ends 7060.
- **The firmware:** `pio test -e native` and `pio run -e esp32s3` (flash and RAM recorded) after every task.

### R41.6 Stand checks (each split is its own commit, flashable alone)
- **Traits:** a Logo square, `FORWARD` with the encoders unplugged refused, a LAUNCH part that tries to drive refused.
- **Lease:** a WANDER from `/logo` with the engine; STOP mid-word (7040); kill the engine mid-word (7052 within ~1 s);
  a word that ends done.
- **Game ports:** a FACE / ESCAPE game program armed and refused without the engine (7061); caught from a held track.
- **Settings:** a camera trim confirmed by one press, a WiFi double press, a calibration change, restart.

### R41.7 As built (2026-12-27, branch `plan-k7-bridge-controllers`)
The code is authoritative where it differs from R41.1-R41.6:
- **Commits:** pins (`fae7de6`), traits + one set of question limits + one camera conversion (`be00ba9`), the lease
  session (`28c34b4`), the game ports (`a7b053c`), settings in three (`5be2706`), these docs.
- **Pins (on today's code first):** `test_k7_lease_end_pins` (13 ways a lease ends: the hooks' order, the frames to
  the server, how the program ends), `test_act_traits` (every `ActKind` against today's six predicates), the settings
  button pins in `test_settings_controller`. They stayed the same through every commit; a reorder of
  `LeaseSession::end` makes the lease pins fail, and so does dropping one pointer from `GamePort::wired` for the game
  test (both checked by mutation, then put back).
- **The lease:** `LeaseSession::start(LeaseStart{fd, action, run}, now, why)` and `end(LeaseEndCall{tell, why,
  motion}, now)` (structs: the four-parameter rule), `reset()` when a run starts. `LogoController::setLeasePort`
  wires it; the R39.2 wiring pin covers `LeasePort`, `GamePort`, `RunPort`, `WifiController::Hooks` and
  `CalibrationController::Hooks` through the host runner's `WiringView` (one pin for the wiring both sides share).
- **Escaping on the lease:** `LeasePort.escaping` (not `GamePort`): it is a lease's start and end;
  `gameWired() = m_game.wired() && lease escaping set`, so a missing one still refuses a game program (7060).
- **Settings:** `SettingsController` owns the one `ConfirmDesk`, the `WifiController` and the `CalibrationController`
  (`wifi()`, `calibration()`), so `link_task.cpp`, the host runner and `DriveController` build it as before. The
  command router sends wifi_* / ap_password to `wifi()`, calib to `calibration()`; the developer switch rides on a
  calib message, so the router sends a calib with `logo_lib` (and no reset, today's order) to
  `SettingsController::onLogoLib`.
- **The sim rounds** (`today.yaml --library both -j 4`, virtual time, the runner rebuilt each time): at the base and
  after tasks 2, 3, 4 and 5, every case's row (`wall_s`, `slow` aside) and all 1 522 message and decision files the
  same as the base.
- **Size:** `pio run -e bridge` (the plan's `esp32s3` is the env `bridge`): flash 1 470 551 B → 1 471 623 B
  (+1 072, 0.04 %), RAM 80 124 B → 80 172 B (+48). Native tests 1 302 → 1 322. No size-allow entry added or gone
  stale.
- **Final review (fresh reviewer):** ready to merge, no critical or important findings; every lease step, trait row
  and settings path checked against the base code. One gap re-graded and fixed: the router's new routing of settings
  messages had no test of its own (the settings tests copy its rule) - `test_settings_messages_reach_their_controllers`
  in `test_command_router`, shown to fail when the reset check is dropped or `wifi_status` goes to the wrong
  controller. Left for later: the Focus 4 pin has no double press across the split (`ButtonRouter` is unchanged and
  its own test covers the toggle); `LeaseSession::start` unwired refuses as body offline (always wired; the base code
  would have crashed); a possibly unused include in `lease_session.h`.
