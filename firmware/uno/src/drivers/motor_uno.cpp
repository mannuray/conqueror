#include <Arduino.h>

#include "drivers/board_config.h"
#include "ports/motor.h"

namespace cq {
namespace port {
namespace motor {
namespace {

void side(uint8_t pwm_pin, uint8_t dir_pin, bool fwd_high, int16_t value) {
  const bool forward = value >= 0;
  digitalWrite(dir_pin, forward == fwd_high ? HIGH : LOW);
  const uint8_t duty = static_cast<uint8_t>(forward ? value : -value);
#if defined(BOARD_UNO)
  // Uno: D6 = OC0A, D5 = OC0B on Timer0 (fast PWM, set up by the core for millis). Written directly: analogWrite
  // costs 182 B of flash (review 2026-12-14 U5). Duty 0 disconnects the pin and drives it low, as analogWrite(0)
  // does (no one-cycle spike); 255 in fast PWM is a steady high.
  const uint8_t com = pwm_pin == 6 ? _BV(COM0A1) : _BV(COM0B1);
  volatile uint8_t& ocr = pwm_pin == 6 ? OCR0A : OCR0B;
  if (duty == 0) {
    TCCR0A &= static_cast<uint8_t>(~com);
    PORTD &= static_cast<uint8_t>(~_BV(pwm_pin));
  } else {
    ocr = duty;
    TCCR0A |= com;
  }
#else
  analogWrite(pwm_pin, duty);  // the Mega's D5 / D6 are on Timers 3 / 4
#endif
}

}  // namespace

void begin() {
  pinMode(board::kPinPwmLeft, OUTPUT);
  pinMode(board::kPinPwmRight, OUTPUT);
  pinMode(board::kPinDirLeft, OUTPUT);
  pinMode(board::kPinDirRight, OUTPUT);
  side(board::kPinPwmLeft, board::kPinDirLeft, board::kDirLeftForwardHigh, 0);  // both off
  side(board::kPinPwmRight, board::kPinDirRight, board::kDirRightForwardHigh, 0);
  if (board::kHasStandby) {
    pinMode(board::kPinStandby, OUTPUT);
    digitalWrite(board::kPinStandby, LOW);
  }
}

void apply(const PwmOutput& out) {
  if (board::kHasStandby) digitalWrite(board::kPinStandby, out.enabled() ? HIGH : LOW);
  const int16_t l = out.enabled() ? out.left() : 0;
  const int16_t r = out.enabled() ? out.right() : 0;
  side(board::kPinPwmLeft, board::kPinDirLeft, board::kDirLeftForwardHigh, l);
  side(board::kPinPwmRight, board::kPinDirRight, board::kDirRightForwardHigh, r);
}

}  // namespace motor
}  // namespace port
}  // namespace cq
