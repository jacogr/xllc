// Copyright (c) 2026 xllc contributors
// SPDX-License-Identifier: MIT OR Apache-2.0

// Require both operands to reach C with the declared signedness.
unsigned short probe(unsigned short value, signed char delta) {
	return value == 65535 && delta == -7 ? value + delta : 0;
}
