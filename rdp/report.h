// SPDX-License-Identifier: MIT
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#define PLA_SPECIAL (0x40 | 0x08 | 0x80) /* right Alt, left GUI, right GUI */
#define PLA_LALT 0x04
// Internal flags in the state only. Never apply these to HID modifier bits.
#define PLA_ESC 0x01
#define PLA_TAB 0x02
#define PLA_TIMEOUT_MS 2400

struct pla_state {
    int64_t deadline;
    int profile;
    uint8_t previous;
    uint8_t blocked;
    uint8_t translated;
    bool extended;
};

static inline bool pla_active(const struct pla_state *s, int64_t now, int profile) {
    return profile >= 0 && profile == s->profile && now < s->deadline;
}

static inline uint8_t pla_mask(bool extended) {
    return PLA_SPECIAL | (extended ? PLA_LALT | PLA_ESC | PLA_TAB : 0);
}

static inline uint8_t pla_held(uint8_t modifiers, const uint8_t *keys, size_t size) {
    return (modifiers & (PLA_SPECIAL | PLA_LALT)) |
           (memchr(keys, 0x29, size) ? PLA_ESC : 0) |
           (memchr(keys, 0x2b, size) ? PLA_TAB : 0);
}

// Operate on a copy of the outgoing BLE report. USB and ZMK's held-key state
// remain unchanged. Require a fresh press across a change of mapping.
static inline void pla_translate(struct pla_state *s, bool enabled, uint8_t *modifiers,
                                 uint8_t *keys, size_t size) {
    const uint8_t special = pla_held(*modifiers, keys, size);
    const uint8_t mapped = enabled ? pla_mask(s->extended) : 0;
    s->blocked |= s->previous & (mapped ^ s->translated);
    s->blocked &= special;
    s->previous = special;
    s->translated = mapped;
    // RK2 replaces Escape and Tab in-place, even in a full report. Preserve
    // Ctrl/Shift and the order in which the ordinary keys were pressed.
    const uint8_t active = special & mapped & ~s->blocked;
    if ((active | s->blocked) & (PLA_ESC | PLA_TAB)) {
        for (size_t i = 0; i < size; i++) {
            uint8_t flag = keys[i] == 0x29 ? PLA_ESC : keys[i] == 0x2b ? PLA_TAB : 0;
            if (flag & s->blocked) {
                keys[i] = 0;
            } else if (flag & active) {
                keys[i] = flag == PLA_ESC ? 0x6c : 0x6d; // F17, F18
            }
        }
    }
    static const uint8_t masks[] = {0x40, 0x08, 0x80, PLA_LALT};
    *modifiers &= ~((s->blocked | mapped) & (PLA_SPECIAL | PLA_LALT));
    if (!(active & (PLA_SPECIAL | PLA_LALT))) {
        return;
    }

    // Put carriers before a simultaneously pressed letter (Win+R, etc.).
    // Never lose an ordinary key or expose a real GUI key when all slots are full.
    size_t used = 0;
    for (size_t i = 0; i < size; ++i) {
        if (keys[i]) {
            keys[used++] = keys[i];
        }
    }
    for (size_t i = 0; i < sizeof(masks) && used < size; ++i) {
        uint8_t usage = 0x68 + i; // USB keyboard F13..F16
        if ((active & masks[i]) && !memchr(keys, usage, used)) {
            memmove(keys + 1, keys, used++);
            keys[0] = usage;
        }
    }
    memset(keys + used, 0, size - used);
}
