// Copyright (c) 2026 xllc contributors
// SPDX-License-Identifier: MIT OR Apache-2.0

#include <stdint.h>

extern void probe(void);
extern void elements(void);
static unsigned aligned;

// The separate translation unit cannot fold the test using LLVM alloca facts.
void observe(void *other, void *address, uint64_t alignment) {
    if (other != address && alignment == 16 && (uintptr_t)address % alignment == 0)
        ++aligned;
}

int main(void) {
    probe();
    elements();
    return aligned == 5 ? 42 : 1;
}
