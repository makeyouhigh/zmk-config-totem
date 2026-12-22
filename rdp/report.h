// SPDX-License-Identifier: MIT
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#define PLA_SPECIAL (0x40 | 0x08 | 0x80) /* right Alt, left GUI, right GUI */
#define PLA_TIMEOUT_MS 2400

struct pla_state {
    int64_t deadline;
    int profile;
    uint8_t previous;
    uint8_t blocked;
    bool translated;
};

static inline bool pla_active(const struct pla_state *s, int64_t now, int profile) {
    return profile >= 0 && profile == s->profile && now < s->deadline;
}

// Operate on a copy of the outgoing BLE report. USB and ZMK's held-key state
// remain unchanged. A modifier held across a focus boundary must be lifted first.
static inline void pla_translate(struct pla_state *s, bool enabled, uint8_t *modifiers,
                                 uint8_t *keys, size_t size) {
    const uint8_t special = *modifiers & PLA_SPECIAL;
    if (enabled != s->translated) {
        s->blocked |= s->previous;
    }
    s->blocked &= special;
    s->previous = special;
    s->translated = enabled;
    *modifiers &= ~s->blocked;
    if (!enabled) {
        return;
    }
    static const uint8_t masks[] = {0x40, 0x08, 0x80};
    const uint8_t active = *modifiers & PLA_SPECIAL;
    *modifiers &= ~PLA_SPECIAL;
    if (!active) {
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
        uint8_t usage = 0x68 + i; // USB keyboard F13, F14, F15
        if ((active & masks[i]) && !memchr(keys, usage, used)) {
            memmove(keys + 1, keys, used++);
            keys[0] = usage;
        }
    }
    memset(keys + used, 0, size - used);
}
