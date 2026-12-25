#include <avr/pgmspace.h>

#include "drivers/board_config.h"
#include "domain/util/scheduler.h"
#include "lite/lite_app.h"
#include "lite/lite_tasks.h"
#include "ports/battery_adc.h"
#include "ports/button.h"
#include "ports/clock.h"
#include "ports/encoders.h"
#include "ports/imu.h"
#include "ports/ir.h"
#include "ports/led.h"
#include "ports/link.h"
#include "ports/motor.h"
#include "ports/servos.h"
#include "ports/tone.h"
#include "ports/ultrasonic.h"
#include "ports/watchdog.h"

namespace cq {
namespace lite {

namespace {
void linkWatchTask() {
  switch (g_lite_set.link.poll(port::clock::nowMs())) {
    case LinkChange::kLost: g_lite.events.push(proto::EventKind::kLinkLost); break;
    case LinkChange::kRestored: g_lite.events.push(proto::EventKind::kLinkRestored); break;
    case LinkChange::kNone: break;
  }
}

// LITE-TASKS-BEGIN
const TaskSpec g_tasks[] PROGMEM = {
    {imuTask, 2, 0},
    {irTask, 2, 0},
    {linkWatchTask, 4, 1},
    {controlTask, 4, 1},
    {encodersTask, 4, 2},
    {settingsTask, 8, 3},
    {ultrasonicTask, 20, 1},
    {telemetryFastDue, 8, 0},  // 50 Hz for the bridge motion service (spec 02 §E4)
    {buttonTask, 8, 7},
    {batteryTask, 40, 3},
    {selfTestRecoverTask, 40, 3},
    {selfTestTask, 40, 3},
    {cameraTask, 8, 3},
    {uiTask, 8, 7},
    {telemetrySlowDue, 400, 3},
};
// LITE-TASKS-END
constexpr uint8_t kTaskCount = static_cast<uint8_t>(sizeof g_tasks / sizeof g_tasks[0]);
uint32_t g_due[kTaskCount];  // the only RAM per task (review 2026-12-25 uno A5)
Scheduler g_scheduler(g_tasks, g_due, kTaskCount);
}  // namespace

void setup() {
  paintStack();
  g_lite.reset_reason = port::watchdog::resetReason();
  port::link::begin(board::kBaud);
  port::motor::begin();
  port::encoders::begin();
  port::ultrasonic::begin();
  port::ir::begin();
  port::battery_adc::begin();
  port::button::begin();
  port::led::begin();
  port::tone::begin();
  port::servos::begin();
  settingsLoad();  // first: the saved camera centre is in the very first pulse (no jump at power-on)
  cameraTask();    // writes that pulse; Servo keeps it until attach
  port::servos::attach(Axis::kPan);
  port::servos::attach(Axis::kTilt);
  g_lite.imu_ok = port::imu::begin();
  port::ultrasonic::trigger();
  port::battery_adc::start();
  port::watchdog::enable();
  g_scheduler.start(port::clock::nowUs());
}

void loop() {
  const uint32_t t0 = port::clock::nowUs();
  commsPoll();
  g_scheduler.runDue(t0);
  txPump();
  port::watchdog::kick();
}

}  // namespace lite
}  // namespace cq
