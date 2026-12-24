// Copyright (c) 2026 xllc contributors
// SPDX-License-Identifier: MIT OR Apache-2.0

struct Packet {
	signed char delta;
	void *address;
	unsigned short value;
};

extern unsigned short probe(unsigned short, signed char);

// Check padding and field offsets using the host C compiler's layout.
int check_layout(const struct Packet *p, unsigned long long bytes, unsigned long long alignment) {
	return sizeof *p == bytes && _Alignof(struct Packet) == alignment &&
	       p->address == p && probe(p->value, p->delta) == 65528 ? 42 : 1;
}
