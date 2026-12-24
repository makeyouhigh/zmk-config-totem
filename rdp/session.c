// SPDX-License-Identifier: MIT
#include <errno.h>
#include <zephyr/kernel.h>
#include <zephyr/bluetooth/conn.h>
#include <zephyr/bluetooth/gatt.h>
#include <zmk/ble.h>
#include <zmk/endpoints.h>
#include <zmk/events/endpoint_changed.h>
#include <zmk/hid.h>
#include <zmk/keymap.h>
#include <zmk/events/layer_state_changed.h>
#include <zephyr/devicetree.h>
#include <zephyr/sys/atomic.h>
#include <zmk/hog.h>
#include "report.h"

BUILD_ASSERT(IS_ENABLED(CONFIG_ZMK_HID_REPORT_TYPE_HKRO),
             "The PLA session mapper requires the stock array HID report");

#define PLA_UUID(id) BT_UUID_DECLARE_128(BT_UUID_128_ENCODE(id, 0x6aa0, 0x4f05, 0xb8d2, 0x80ccf4ad1901))
#define PLA_SERVICE PLA_UUID(0x4f99c781)
#define PLA_FOCUS   PLA_UUID(0x4f99c782)

// Reuse the existing r4 RDP base. Its conditional layers, combos and
// KeyBeacon reporting stay owned by ZMK. Never clear the other active layers.
#define RDP_LAYER DT_NODE_CHILD_IDX(DT_PATH(keymap, rdp_layer))
BUILD_ASSERT(RDP_LAYER == 8, "Check the RDP overlay against this PLA keymap");

static bool session_layer;
static atomic_t auto_layer;

// Called only on the system work queue, never from a BLE receive callback.
static void apply_layer(bool active) {
    if (session_layer == active) {
        return;
    }
    session_layer = active;
    if (active) {
        if (!zmk_keymap_layer_active(RDP_LAYER)) {
            atomic_set(&auto_layer, 1);
            zmk_keymap_layer_activate(RDP_LAYER);
        }
    } else if (atomic_cas(&auto_layer, 1, 0)) {
        zmk_keymap_layer_deactivate(RDP_LAYER);
    }
}

// A manual layer change supersedes our ownership. A keepalive must never
// undo that choice or release a layer that the user selected manually.
static int layer_changed(const zmk_event_t *eh) {
    const struct zmk_layer_state_changed *event = as_zmk_layer_state_changed(eh);
    if (event && event->layer == RDP_LAYER && !event->state) {
        atomic_clear(&auto_layer);
    }
    return ZMK_EV_EVENT_BUBBLE;
}

ZMK_LISTENER(pla_manual, layer_changed);
ZMK_SUBSCRIPTION(pla_manual, zmk_layer_state_changed);

static struct pla_state state;
static int owner = -1;
static struct zmk_hid_keyboard_report_body last;
K_MUTEX_DEFINE(pla_lock);
static void expire(struct k_work *work);
K_WORK_DELAYABLE_DEFINE(pla_expiry, expire);

extern int __real_zmk_hog_send_keyboard_report(struct zmk_hid_keyboard_report_body *report);

static int active_profile(void) {
    struct zmk_endpoint_instance e = zmk_endpoints_selected();
    return e.transport == ZMK_TRANSPORT_BLE ? e.ble.profile_index : -1;
}

static int emit(struct zmk_hid_keyboard_report_body report, bool enabled) {
    pla_translate(&state, enabled, &report.modifiers, report.keys, sizeof(report.keys));
    return __real_zmk_hog_send_keyboard_report(&report);
}

int __wrap_zmk_hog_send_keyboard_report(struct zmk_hid_keyboard_report_body *report) {
    k_mutex_lock(&pla_lock, K_FOREVER);
    bool enabled = pla_active(&state, k_uptime_get(), active_profile());
    // Retain only the current rollover state needed to release a held carrier.
    if (enabled && (pla_held(report->modifiers, report->keys, sizeof(report->keys)) &
                    pla_mask(state.extended))) {
        last = *report;
    } else {
        memset(&last, 0, sizeof(last));
    }
    int err = emit(*report, enabled);
    k_mutex_unlock(&pla_lock);
    return err;
}

static void expire(struct k_work *work) {
    k_mutex_lock(&pla_lock, K_FOREVER);
    int64_t remaining = state.deadline - k_uptime_get();
    bool active = remaining > 0 && active_profile() == state.profile;
    if (active) {
        k_work_reschedule(&pla_expiry, K_MSEC(remaining));
    } else {
        state.deadline = 0;
        owner = -1;
        if ((state.translated & state.previous) && active_profile() == state.profile) {
            emit(last, false);
        }
        memset(&last, 0, sizeof(last));
    }
    k_mutex_unlock(&pla_lock);
    apply_layer(active);
}

// A bonded, encrypted, currently selected host can only renew or end the
// temporary mode. There are no key notifications, key reads or flash writes.
static ssize_t set_focus(struct bt_conn *conn, const struct bt_gatt_attr *attr, const void *buf,
                         uint16_t len, uint16_t offset, uint8_t flags) {
    const uint8_t *p = buf;
    if (offset || flags || len != 4 || memcmp(p, "RK", 2) ||
        (p[2] != '1' && p[2] != '2') || p[3] > 1) {
        return BT_GATT_ERR(BT_ATT_ERR_INVALID_ATTRIBUTE_LEN);
    }
    struct bt_conn *selected = zmk_ble_active_profile_conn();
    bool match = selected && selected == conn;
    if (selected) {
        bt_conn_unref(selected);
    }
    int profile = active_profile();
    if (!match || profile < 0 || profile != zmk_ble_active_profile_index()) {
        return BT_GATT_ERR(BT_ATT_ERR_AUTHORIZATION);
    }
    if (k_mutex_lock(&pla_lock, K_NO_WAIT)) {
        return BT_GATT_ERR(BT_ATT_ERR_UNLIKELY);
    }
    state.profile = profile;
    state.extended = p[2] == '2';
    owner = p[3] ? bt_conn_index(conn) : -1;
    state.deadline = p[3] ? k_uptime_get() + PLA_TIMEOUT_MS : 0;
    // The worker reconciles the current state, then arms the expiry timer.
    k_work_reschedule(&pla_expiry, K_NO_WAIT);
    k_mutex_unlock(&pla_lock);
    return len;
}

BT_GATT_SERVICE_DEFINE(pla_session,
    BT_GATT_PRIMARY_SERVICE(PLA_SERVICE),
    BT_GATT_CHARACTERISTIC(PLA_FOCUS, BT_GATT_CHRC_WRITE, BT_GATT_PERM_WRITE_ENCRYPT,
                           NULL, set_focus, NULL));

static void reset_session(void) {
    owner = -1;
    memset(&state, 0, sizeof(state));
    memset(&last, 0, sizeof(last));
    k_work_reschedule(&pla_expiry, K_NO_WAIT);
}

static void disconnected(struct bt_conn *conn, uint8_t reason) {
    k_mutex_lock(&pla_lock, K_FOREVER);
    if (owner == bt_conn_index(conn)) {
        reset_session();
    }
    k_mutex_unlock(&pla_lock);
}

BT_CONN_CB_DEFINE(pla_connections) = {.disconnected = disconnected};

static int endpoint_changed(const zmk_event_t *eh) {
    k_mutex_lock(&pla_lock, K_FOREVER);
    reset_session();
    k_mutex_unlock(&pla_lock);
    return ZMK_EV_EVENT_BUBBLE;
}

ZMK_LISTENER(pla_endpoint, endpoint_changed);
ZMK_SUBSCRIPTION(pla_endpoint, zmk_endpoint_changed);
