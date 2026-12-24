// SPDX-License-Identifier: MIT
// cc -std=c11 tests/pla_report.c -o pla-test && ./pla-test
#include <assert.h>
#include "../rdp/report.h"

int main(void) {
    for (unsigned mode = 0; mode < 3; ++mode) {
        for (unsigned m = 0; m < 256; ++m) {
            struct pla_state s = {.extended = mode == 2};
            uint8_t mods = m;
            uint8_t keys[6] = {0x29, 0x2b};
            pla_translate(&s, mode != 0, &mods, keys, sizeof(keys));
            unsigned mask = mode == 0 ? 0 : PLA_SPECIAL | (mode == 2 ? PLA_LALT : 0);
            assert(mods == (m & ~mask));
            assert(memchr(keys, mode == 2 ? 0x6c : 0x29, 6));
            assert(memchr(keys, mode == 2 ? 0x6d : 0x2b, 6));
            assert(!!memchr(keys, 0x6b, 6) == !!(m & mask & PLA_LALT));
            if (mode == 2 && (m & PLA_LALT)) {
                assert(keys[0] == 0x6b);
            }
        }
    }
    // Holding Alt across two Tab presses, then leaving the app mid-chord.
    struct pla_state s = {.extended = true};
    for (int step = 0; step < 6; ++step) {
        uint8_t mods = PLA_LALT;
        uint8_t keys[6] = {step % 2 ? 0x2b : 0};
        pla_translate(&s, step < 4, &mods, keys, sizeof(keys));
        assert(!mods);
        if (step < 4) {
            assert(keys[0] == 0x6b && keys[1] == (step % 2 ? 0x6d : 0));
        } else {
            assert(keys[0] == (step % 2 ? 0x2b : 0));
        }
    }
    // No Escape or Alt leaks to Android while losing focus.
    struct pla_state held = {.extended = true};
    for (int step = 0; step < 4; ++step) {
        uint8_t mods = step == 2 ? 0 : PLA_LALT;
        uint8_t keys[6] = {step == 2 ? 0 : 0x29};
        pla_translate(&held, step == 0, &mods, keys, sizeof(keys));
        if (step == 0) assert(!mods && keys[0] == 0x6b && keys[1] == 0x6c);
        if (step == 1 || step == 2) assert(!mods && !keys[0] && !keys[1]);
        if (step == 3) assert(mods == PLA_LALT && keys[0] == 0x29);
    }
    return 0;
}
