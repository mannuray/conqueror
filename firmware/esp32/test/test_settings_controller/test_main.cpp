// SettingsController: WiFi / calibration / settings changes, the tank's button, restart (bridge LLD R9, R13, R15.4).
#include <string.h>
#include <unity.h>

#include <vector>

#include "app/settings_controller.h"
#include "ports/motion_store.h"
#include "core/motion_config.h"
#include "core/wifi_policy.h"
#include "core/ws_codec.h"
#include "fakes/fake_ports.h"

using namespace cq;

namespace {
core::WsClients ws;
app::Replies out(ws);
core::EventLog logbook;
core::FrameTx tx;
core::BodyLink link(tx);
app::SettingsController* sc = nullptr;

bool g_active = false, g_ota = false;
int g_driver = -1;
int g_calib_sent = 0;
std::vector<core::AckedOp> g_ops;
size_t g_free = 8;  // free request slots the fake queue reports
int g_refuse_at = -1;  // review 2: the queue refuses this push (0-based) although free_slots said room
uint16_t g_cpm = 7514, g_roll = 27, g_coast = 80, g_gyro = 0;
bool g_logo_running = false, g_have_image = true, g_logo_lib = false;  // Plan S2 (bridge LLD R37.1)

core::WsCommand P(const char* s) { return core::parseWsCommand(s, strlen(s)); }
bool has(int fd, const char* needle) { return fakes::countTo(fd, needle) > 0; }

// Plan K7 (R41): as the command router sends them - wifi_* / ap_password to WiFi, calib to calibration (the
// developer switch, riding on a calib message, to settings), setting / restart to settings.
void command(int fd, int32_t id, const core::WsCommand& c, uint32_t now) {
  switch (c.kind) {
    case core::WsCmdKind::kSetting: case core::WsCmdKind::kRestart: return sc->onCommand(fd, id, c, now);
    default: return sc->wifi().onCommand(fd, id, c, now);
  }
}
void calib(int fd, int32_t id, const core::WsCommand& c, uint32_t now) {
  if (c.calib_reset < 0 && c.has_logo_lib) return sc->onLogoLib(fd, id, c.logo_lib);
  sc->calibration().onCalib(fd, id, c, now);
}
}  // namespace

void setUp() {
  fakes::reset();
  ws = core::WsClients();
  ws.add(3, 0);
  ws.add(4, 0);
  logbook = core::EventLog();
  delete sc;
  sc = new app::SettingsController(out, logbook, link);  // host test: a fresh controller per test
  g_active = g_ota = false;
  g_driver = -1;
  g_calib_sent = 0;
  g_ops.clear();
  g_free = 8;
  g_refuse_at = -1;
  g_cpm = 7514;
  g_roll = 27;
  g_coast = 80;
  g_gyro = 0;
  app::SettingsController::Hooks h{};
  h.motion_active = [] { return g_active; };
  h.ota = [] { return g_ota; };
  h.driver_fd = [] { return g_driver; };
  h.send_calib = [](int) { ++g_calib_sent; };
  h.queue_op = [](const core::AckedOp& op) {
    if (g_free == 0) return false;
    if (g_refuse_at-- == 0) return false;
    --g_free;
    g_ops.push_back(op);
    return true;
  };
  h.free_slots = [] { return g_free; };
  app::WifiController::Hooks w;
  w.queue_op = h.queue_op;
  sc->wifi().setHooks(w);
  app::CalibrationController::Hooks c;
  c.motion_active = h.motion_active;
  c.driver_fd = h.driver_fd;
  c.send_calib = h.send_calib;
  // MotionController's own (review S-B3; its saving is tested in test_motion_controller): as it does, through the port.
  c.set_cpm = [](uint16_t v) {
    if (!ports::saveCpm(v)) return false;
    g_cpm = v;
    return true;
  };
  c.reset_cpm = [] { g_cpm = core::motion::kCpmDefault; };
  c.reset_roll = [] {
    g_roll = core::motion::kRollDefaultMm;
    g_coast = core::motion::kCoastDefaultMs;
    ports::saveCoast(g_coast);
  };
  c.set_gyro_scale = [](uint16_t v) {
    if (!ports::saveGyroScale(v)) return false;
    g_gyro = v;
    return true;
  };
  sc->calibration().setHooks(c);
  g_logo_running = false;
  g_have_image = true;
  g_logo_lib = false;
  h.logo_running = [] { return g_logo_running; };
  h.set_logo_lib = [](bool on) {
    if (on && !g_have_image) return false;
    g_logo_lib = on;
    return true;
  };
  sc->setHooks(h);
}
void tearDown() {}

// Plan S2 (bridge LLD R37.1, R37.4): the developer switch - the driver only, not while a program runs, never without
// the library's image; no button confirm; the reply is the calib message.
void test_logo_lib_from_a_non_driver_is_not_owner() {
  g_driver = 4;
  calib(3, 2, P("{\"t\":\"calib\",\"logo_lib\":true,\"id\":2}"), 1000);
  TEST_ASSERT_TRUE(has(3, "NOT_OWNER"));
  TEST_ASSERT_FALSE(g_logo_lib);
}

void test_logo_lib_while_a_program_runs_is_busy() {
  g_driver = 3;
  g_logo_running = true;
  calib(3, 2, P("{\"t\":\"calib\",\"logo_lib\":true,\"id\":2}"), 1000);
  TEST_ASSERT_TRUE(has(3, "BUSY"));
  TEST_ASSERT_FALSE(g_logo_lib);
}

void test_logo_lib_without_the_image_is_unavailable() {
  g_driver = 3;
  g_have_image = false;
  calib(3, 2, P("{\"t\":\"calib\",\"logo_lib\":true,\"id\":2}"), 1000);
  TEST_ASSERT_TRUE(has(3, "UNAVAILABLE"));
  TEST_ASSERT_FALSE(g_logo_lib);
}

// Plan S2 follow-up (final review minor): every open page sees the switch change (its calib message), not only the
// page that made it.
std::vector<int> g_calib_fds;
void test_logo_lib_change_goes_to_every_page() {
  g_driver = 3;
  g_calib_fds.clear();
  app::SettingsController::Hooks h{};
  // the setUp hooks, with send_calib recording where it goes
  h.motion_active = [] { return false; };
  h.ota = [] { return false; };
  h.driver_fd = [] { return g_driver; };
  h.send_calib = [](int fd) { g_calib_fds.push_back(fd); };
  h.logo_running = [] { return false; };
  h.set_logo_lib = [](bool on) { return (g_logo_lib = on), true; };
  sc->setHooks(h);
  calib(3, 2, P("{\"t\":\"calib\",\"logo_lib\":true,\"id\":2}"), 1000);
  TEST_ASSERT_EQUAL(2, static_cast<int>(g_calib_fds.size()));
  TEST_ASSERT_EQUAL(3, g_calib_fds[0]);
  TEST_ASSERT_EQUAL(4, g_calib_fds[1]);
}

void test_logo_lib_is_set_at_once_and_confirmed() {
  g_driver = 3;
  calib(3, 2, P("{\"t\":\"calib\",\"logo_lib\":true,\"id\":2}"), 1000);
  TEST_ASSERT_TRUE(g_logo_lib);  // no button press
  TEST_ASSERT_FALSE(has(3, "\"t\":\"confirm\""));
  TEST_ASSERT_TRUE(has(3, "\"confirmed\""));
  TEST_ASSERT_EQUAL(2, g_calib_sent);  // both open pages (fd 3 and 4) get the new calib
  calib(3, 3, P("{\"t\":\"calib\",\"logo_lib\":false,\"id\":3}"), 1100);
  TEST_ASSERT_FALSE(g_logo_lib);
}

void test_change_waits_for_the_button_then_posts_wifi_with_feedback() {
  command(3, 1, P("{\"t\":\"wifi_mode\",\"mode\":\"ap\",\"id\":1}"), 1000);
  TEST_ASSERT_TRUE(has(3, "\"t\":\"confirm\""));
  TEST_ASSERT_EQUAL(0, fakes::world().wifi_posted.size());
  sc->onButtonPress(2000);
  TEST_ASSERT_EQUAL(1, fakes::world().wifi_posted.size());
  TEST_ASSERT_TRUE(fakes::world().wifi_posted[0].ap);
  TEST_ASSERT_EQUAL(2, g_ops.size());  // jingle + white blink
  TEST_ASSERT_EQUAL(core::AckedOp::Kind::kSound, g_ops[0].kind);
}

void test_double_press_toggles_wifi_with_feedback() {
  strcpy(fakes::world().wifi.mode, "home");
  sc->onButtonPress(1000);
  TEST_ASSERT_EQUAL(0, fakes::world().wifi_posted.size());
  sc->onButtonPress(1500);
  TEST_ASSERT_EQUAL(1, fakes::world().wifi_posted.size());
  TEST_ASSERT_TRUE(fakes::world().wifi_posted[0].ap);
  TEST_ASSERT_EQUAL(2, g_ops.size());
}

// Deep review 2: a double press the WiFi queue refuses plays no "switched" jingle (nothing switched).
void test_double_press_refused_by_the_wifi_queue_gives_no_feedback() {
  strcpy(fakes::world().wifi.mode, "home");
  fakes::world().wifi_post_ok = false;
  sc->onButtonPress(1000);
  sc->onButtonPress(1500);
  TEST_ASSERT_EQUAL(0, fakes::world().wifi_posted.size());
  TEST_ASSERT_EQUAL(0, g_ops.size());
}

void test_another_devices_change_is_refused_busy() {
  command(3, 1, P("{\"t\":\"wifi_forget\",\"id\":1}"), 1000);
  command(4, 2, P("{\"t\":\"wifi_mode\",\"mode\":\"home\",\"id\":2}"), 1100);
  TEST_ASSERT_TRUE(has(4, "BUSY"));
}

void test_setting_change_waits_the_full_window() {  // the window starts when the change is asked
  command(3, 5, P("{\"t\":\"setting\",\"setting_id\":66,\"value\":19,\"id\":5}"), 100000);
  sc->tick(100000 + 29000);
  TEST_ASSERT_FALSE(has(3, "confirm_expired"));
  sc->tick(100000 + 30000);
  TEST_ASSERT_TRUE(has(3, "confirm_expired"));
}

void test_setting_write_only_track_balance_in_range() {
  command(3, 6, P("{\"t\":\"setting\",\"setting_id\":11,\"value\":5,\"id\":6}"), 1000);
  TEST_ASSERT_TRUE(has(3, "INVALID_COMMAND"));
  command(3, 7, P("{\"t\":\"setting\",\"setting_id\":66,\"value\":101,\"id\":7}"), 1000);
  TEST_ASSERT_EQUAL(2, fakes::countTo(3, "INVALID_COMMAND"));
}

void test_setting_confirmed_queues_set_save_get() {
  command(3, 8, P("{\"t\":\"setting\",\"setting_id\":66,\"value\":19,\"id\":8}"), 1000);
  sc->onButtonPress(2000);
  TEST_ASSERT_EQUAL(3, g_ops.size());
  TEST_ASSERT_EQUAL(core::AckedOp::Kind::kSettingGet, g_ops[2].kind);
  TEST_ASSERT_EQUAL(3, g_ops[2].fd);
}

void test_setting_not_applied_half_when_the_queue_is_nearly_full() {  // final review I1
  command(3, 11, P("{\"t\":\"setting\",\"setting_id\":66,\"value\":19,\"id\":11}"), 1000);
  g_free = 2;  // phones' sound / camera requests fill the shared queue
  sc->onButtonPress(2000);
  TEST_ASSERT_EQUAL(0, g_ops.size());  // nothing half done
  TEST_ASSERT_TRUE(has(3, "BUSY"));
  TEST_ASSERT_FALSE(has(3, "\"t\":\"confirmed\""));
}

// Review 2: a push the queue refuses after all (the phones' requests share it) is said, never "confirmed".
void test_setting_refused_by_the_queue_is_busy_not_confirmed() {
  command(3, 12, P("{\"t\":\"setting\",\"setting_id\":66,\"value\":19,\"id\":12}"), 1000);
  g_refuse_at = 1;  // the SAVE is refused
  sc->onButtonPress(2000);
  TEST_ASSERT_TRUE(has(3, "BUSY"));
  TEST_ASSERT_FALSE(has(3, "\"t\":\"confirmed\""));
}

void test_calib_set_only_for_the_driver_and_not_while_moving() {
  calib(3, 1, P("{\"t\":\"calib\",\"counts_per_m\":7300,\"id\":1}"), 1000);
  TEST_ASSERT_TRUE(has(3, "NOT_OWNER"));
  g_driver = 3;
  g_active = true;
  calib(3, 2, P("{\"t\":\"calib\",\"counts_per_m\":7300,\"id\":2}"), 1000);
  TEST_ASSERT_TRUE(has(3, "BUSY"));
  g_active = false;
  calib(3, 3, P("{\"t\":\"calib\",\"counts_per_m\":7300,\"id\":3}"), 1000);
  sc->onButtonPress(2000);
  TEST_ASSERT_EQUAL(7300, g_cpm);
  TEST_ASSERT_EQUAL(1, g_calib_sent);
}

void test_calib_save_failure_is_busy() {
  g_driver = 3;
  fakes::world().save_ok = false;
  calib(3, 4, P("{\"t\":\"calib\",\"counts_per_m\":7300,\"id\":4}"), 1000);
  sc->onButtonPress(2000);
  TEST_ASSERT_EQUAL(7514, g_cpm);
  TEST_ASSERT_TRUE(has(3, "BUSY"));
}

// R18.2: resetting the roll-on (confirmed on the tank) also resets the learned turn coast.
void test_calib_reset_roll_also_resets_the_coast() {
  calib(3, 5, P("{\"t\":\"calib\",\"reset\":\"roll\",\"id\":5}"), 1000);
  TEST_ASSERT_TRUE(has(3, "\"t\":\"confirm\""));
  sc->onButtonPress(2000);
  TEST_ASSERT_EQUAL(core::motion::kRollDefaultMm, g_roll);
  TEST_ASSERT_EQUAL(core::motion::kCoastDefaultMs, g_coast);
  TEST_ASSERT_EQUAL(1, static_cast<int>(fakes::world().saved_coast.size()));
  TEST_ASSERT_EQUAL(core::motion::kCoastDefaultMs, fakes::world().saved_coast[0]);
}

// R19: the gyro scale is set like counts_per_m (driver only, not while moving, the tank's button) and saved;
// the reset goes back to no correction; both hand the value on to the heading correction.
void test_calib_gyro_scale_set_and_reset() {
  calib(3, 1, P("{\"t\":\"calib\",\"gyro_scale\":10230,\"id\":1}"), 1000);
  TEST_ASSERT_TRUE(has(3, "NOT_OWNER"));
  g_driver = 3;
  calib(3, 2, P("{\"t\":\"calib\",\"gyro_scale\":10230,\"id\":2}"), 1000);
  TEST_ASSERT_TRUE(has(3, "\"t\":\"confirm\""));
  TEST_ASSERT_EQUAL(0, g_gyro);  // nothing before the button
  sc->onButtonPress(2000);
  TEST_ASSERT_EQUAL(10230, g_gyro);
  TEST_ASSERT_EQUAL(1, static_cast<int>(fakes::world().saved_gyro.size()));
  TEST_ASSERT_EQUAL(10230, fakes::world().saved_gyro[0]);
  TEST_ASSERT_EQUAL(7514, g_cpm);  // counts_per_m untouched
  calib(3, 3, P("{\"t\":\"calib\",\"reset\":\"gyro_scale\",\"id\":3}"), 3000);
  sc->onButtonPress(4000);
  TEST_ASSERT_EQUAL(10000, g_gyro);
  TEST_ASSERT_EQUAL(10000, fakes::world().saved_gyro[1]);
  TEST_ASSERT_EQUAL(27, g_roll);  // the roll-on untouched
}

void test_calib_read_sends_calib() {
  calib(3, -1, P("{\"t\":\"calib\"}"), 1000);
  TEST_ASSERT_EQUAL(1, g_calib_sent);
}

void test_wifi_mode_result_is_logged() {
  core::WifiResult r;
  r.kind = core::WifiResult::Kind::kModeChanged;
  r.id = static_cast<int32_t>(core::WifiMode::kForcedAp);
  fakes::world().wifi_results.push_back(r);
  sc->tick(1000);
  TEST_ASSERT_EQUAL(1, logbook.last());
}

void test_restart_is_acked_logged_and_due_after_500_ms() {
  command(3, 9, P("{\"t\":\"restart\",\"id\":9}"), 1000);
  TEST_ASSERT_TRUE(has(3, "\"t\":\"ack\",\"id\":9"));
  sc->tick(1499);
  TEST_ASSERT_EQUAL(0, fakes::world().restarts);
  sc->tick(1500);
  TEST_ASSERT_EQUAL(1, fakes::world().restarts);
}

void test_restart_refused_while_moving() {
  g_active = true;
  command(3, 10, P("{\"t\":\"restart\",\"id\":10}"), 1000);
  TEST_ASSERT_TRUE(has(3, "BUSY"));
}

// R23: the camera centre. A try is SETTING_SET alone (no button), acked after the Uno's ACK; the camera rule.
void test_camera_trim_try_sets_without_the_button() {
  command(3, 20, P("{\"t\":\"setting\",\"setting_id\":27,\"value\":-50,\"try\":true,\"id\":20}"), 1000);
  TEST_ASSERT_EQUAL(1, g_ops.size());
  TEST_ASSERT_EQUAL(core::AckedOp::Kind::kSettingSet, g_ops[0].kind);
  TEST_ASSERT_EQUAL_UINT8(27, g_ops[0].a);
  TEST_ASSERT_EQUAL_INT32(-50, g_ops[0].value);
  TEST_ASSERT_EQUAL(3, g_ops[0].fd);
  TEST_ASSERT_EQUAL(20, g_ops[0].id);
  TEST_ASSERT_FALSE(has(3, "\"t\":\"confirm\""));
  command(3, 21, P("{\"t\":\"setting\",\"setting_id\":28,\"value\":300,\"try\":true,\"id\":21}"), 1000);
  TEST_ASSERT_EQUAL(2, g_ops.size());
}

void test_camera_trim_try_only_for_the_trims_in_range() {
  command(3, 22, P("{\"t\":\"setting\",\"setting_id\":66,\"value\":5,\"try\":true,\"id\":22}"), 1000);
  command(3, 23, P("{\"t\":\"setting\",\"setting_id\":27,\"value\":301,\"try\":true,\"id\":23}"), 1000);
  command(3, 24, P("{\"t\":\"setting\",\"setting_id\":28,\"value\":-301,\"try\":true,\"id\":24}"), 1000);
  TEST_ASSERT_EQUAL(3, fakes::countTo(3, "INVALID_COMMAND"));
  TEST_ASSERT_EQUAL(0, g_ops.size());
}

void test_camera_trim_try_follows_the_camera_rule() {
  g_driver = 4;  // another client drives: only the driver may move the camera
  command(3, 25, P("{\"t\":\"setting\",\"setting_id\":27,\"value\":-50,\"try\":true,\"id\":25}"), 1000);
  TEST_ASSERT_TRUE(has(3, "NOT_OWNER"));
  command(4, 26, P("{\"t\":\"setting\",\"setting_id\":27,\"value\":-50,\"try\":true,\"id\":26}"), 1000);
  TEST_ASSERT_EQUAL(1, g_ops.size());
  g_ota = true;
  command(4, 27, P("{\"t\":\"setting\",\"setting_id\":27,\"value\":-45,\"try\":true,\"id\":27}"), 1000);
  TEST_ASSERT_TRUE(has(4, "BUSY"));
  g_ota = false;
  g_free = 0;
  command(4, 28, P("{\"t\":\"setting\",\"setting_id\":27,\"value\":-45,\"try\":true,\"id\":28}"), 1000);
  TEST_ASSERT_EQUAL(2, fakes::countTo(4, "BUSY"));
}

void test_camera_trim_save_waits_for_the_button_and_reads() {
  command(3, 29, P("{\"t\":\"setting\",\"setting_id\":27,\"id\":29}"), 1000);
  TEST_ASSERT_EQUAL(1, g_ops.size());
  TEST_ASSERT_EQUAL(core::AckedOp::Kind::kSettingGet, g_ops[0].kind);
  command(3, 30, P("{\"t\":\"setting\",\"setting_id\":27,\"value\":-50,\"id\":30}"), 1000);
  TEST_ASSERT_TRUE(has(3, "\"t\":\"confirm\""));
  TEST_ASSERT_EQUAL(1, g_ops.size());
  sc->onButtonPress(2000);
  TEST_ASSERT_EQUAL(4, g_ops.size());
  TEST_ASSERT_EQUAL(core::AckedOp::Kind::kSettingSet, g_ops[1].kind);
  TEST_ASSERT_EQUAL(core::AckedOp::Kind::kSettingsSave, g_ops[2].kind);
  command(3, 31, P("{\"t\":\"setting\",\"setting_id\":28,\"value\":-301,\"id\":31}"), 1000);
  TEST_ASSERT_TRUE(has(3, "INVALID_COMMAND"));
}

// Plan G1 (bridge LLD R34): the game's speed cap, a track % measured on the floor - button-confirmed like the rest
// of calib, saved in NVS.
void test_calib_game_cap_after_the_button() {
  g_driver = 3;
  calib(3, 2, P("{\"t\":\"calib\",\"game_cap_pct\":70,\"id\":2}"), 1000);
  TEST_ASSERT_TRUE(has(3, "\"t\":\"confirm\""));
  TEST_ASSERT_EQUAL(0, static_cast<int>(fakes::world().saved_game_cap.size()));  // nothing before the button
  sc->onButtonPress(2000);
  TEST_ASSERT_EQUAL(1, static_cast<int>(fakes::world().saved_game_cap.size()));
  TEST_ASSERT_EQUAL(70, fakes::world().saved_game_cap[0]);
  TEST_ASSERT_EQUAL(7514, g_cpm);  // counts_per_m untouched
}

// Plan K7 pins (Review Focus 4): one press confirms what was waiting and nothing else - a WiFi change, then a
// calibration change; a press with nothing waiting does nothing. The three controllers after the split share one
// confirm desk, so these hold unchanged.
void test_one_press_confirms_what_it_did_before_the_split() {
  command(3, 1, P("{\"t\":\"wifi_mode\",\"mode\":\"ap\",\"id\":1}"), 1000);
  sc->onButtonPress(2000);
  TEST_ASSERT_EQUAL(1, fakes::world().wifi_posted.size());
  TEST_ASSERT_EQUAL(7514, g_cpm);
  TEST_ASSERT_EQUAL(0, g_calib_sent);
  g_driver = 3;
  calib(3, 2, P("{\"t\":\"calib\",\"counts_per_m\":7300,\"id\":2}"), 9000);
  sc->onButtonPress(10000);
  TEST_ASSERT_EQUAL(7300, g_cpm);
  TEST_ASSERT_EQUAL(1, g_calib_sent);
  TEST_ASSERT_EQUAL(1, fakes::world().wifi_posted.size());  // the WiFi change was not confirmed again
}

void test_a_press_with_nothing_waiting_does_nothing() {
  sc->onButtonPress(1000);
  sc->tick(5000);
  TEST_ASSERT_EQUAL(0, fakes::world().wifi_posted.size());
  TEST_ASSERT_EQUAL(0, g_ops.size());
  TEST_ASSERT_EQUAL(0, g_calib_sent);
}

int main() {
  UNITY_BEGIN();
  RUN_TEST(test_change_waits_for_the_button_then_posts_wifi_with_feedback);
  RUN_TEST(test_double_press_toggles_wifi_with_feedback);
  RUN_TEST(test_double_press_refused_by_the_wifi_queue_gives_no_feedback);
  RUN_TEST(test_another_devices_change_is_refused_busy);
  RUN_TEST(test_setting_change_waits_the_full_window);
  RUN_TEST(test_setting_write_only_track_balance_in_range);
  RUN_TEST(test_setting_confirmed_queues_set_save_get);
  RUN_TEST(test_setting_not_applied_half_when_the_queue_is_nearly_full);
  RUN_TEST(test_setting_refused_by_the_queue_is_busy_not_confirmed);
  RUN_TEST(test_calib_set_only_for_the_driver_and_not_while_moving);
  RUN_TEST(test_calib_save_failure_is_busy);
  RUN_TEST(test_calib_read_sends_calib);
  RUN_TEST(test_calib_gyro_scale_set_and_reset);
  RUN_TEST(test_calib_reset_roll_also_resets_the_coast);
  RUN_TEST(test_wifi_mode_result_is_logged);
  RUN_TEST(test_restart_is_acked_logged_and_due_after_500_ms);
  RUN_TEST(test_restart_refused_while_moving);
  RUN_TEST(test_camera_trim_try_sets_without_the_button);
  RUN_TEST(test_camera_trim_try_only_for_the_trims_in_range);
  RUN_TEST(test_camera_trim_try_follows_the_camera_rule);
  RUN_TEST(test_camera_trim_save_waits_for_the_button_and_reads);
  RUN_TEST(test_calib_game_cap_after_the_button);
  RUN_TEST(test_one_press_confirms_what_it_did_before_the_split);
  RUN_TEST(test_a_press_with_nothing_waiting_does_nothing);
  RUN_TEST(test_logo_lib_from_a_non_driver_is_not_owner);
  RUN_TEST(test_logo_lib_while_a_program_runs_is_busy);
  RUN_TEST(test_logo_lib_without_the_image_is_unavailable);
  RUN_TEST(test_logo_lib_is_set_at_once_and_confirmed);
  RUN_TEST(test_logo_lib_change_goes_to_every_page);
  return UNITY_END();
}
