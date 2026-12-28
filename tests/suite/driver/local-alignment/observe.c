// Copyright (c) 2026 xllc contributors
// SPDX-License-Identifier: MIT OR Apache-2.0

#include <stdint.h>

extern void probe(void);
extern void owner(void);
static unsigned seen;

// Check escaping addresses in a separate translation unit.
void observe(void *address, uint64_t alignment, uint64_t value) {
    static const uint64_t expected[] = {42, 0, 7, 8, 8, 0};
    if (seen < 6 && (uintptr_t)address % alignment == 0 && value == expected[seen])
        ++seen;
}

int main(void) {
    probe();
    owner();
    return seen == 6 ? 42 : 1;
}
