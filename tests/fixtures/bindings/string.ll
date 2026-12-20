; Copyright (c) 2026 xllc contributors
; SPDX-License-Identifier: MIT OR Apache-2.0

; Copy a non-overlapping byte range and return the destination.
declare ptr @memcpy(ptr, ptr, i64)

; Count bytes preceding the first NUL, returning a 64-bit size_t.
declare i64 @strlen(ptr)

; Return zero when the two NUL-terminated strings are equal.
declare i32 @strcmp(ptr, ptr)
