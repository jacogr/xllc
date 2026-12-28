// Copyright (c) 2026 xllc contributors
// SPDX-License-Identifier: MIT OR Apache-2.0

#include <stdint.h>

extern void probe(void);
extern unsigned char zeros[];
static int erased, concrete;

// The erased snapshot has independent storage and receives the physical layout.
void layout(void *copy, uint64_t size, uint64_t alignment) {
    erased = size == 64 && alignment == 64 && (uintptr_t)copy % 64 == 0 &&
             *(uint64_t *)copy == 42;
}

void observe(void *seed, void *rows, void *second, void *outer, void *member,
             uint64_t size, uint64_t natural) {
    concrete = (uintptr_t)seed % 64 == 0 && *(uint64_t *)seed == 40 &&
               (uintptr_t)zeros % 64 == 0 && zeros[64] == 0 &&
               (uintptr_t)rows % 64 == 0 && (uintptr_t)second - (uintptr_t)rows == 64 &&
               (uintptr_t)outer % 64 == 0 && (uintptr_t)member - (uintptr_t)outer == 64 &&
               *(uint64_t *)member == 42 && size == 128 && natural == 8;
}

int main(void) {
    probe();
    return erased && concrete ? 42 : 1;
}
