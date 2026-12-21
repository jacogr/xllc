; Copyright (c) 2026 xllc contributors
; SPDX-License-Identifier: MIT OR Apache-2.0

; Allocate size_t bytes on either supported 64-bit host.
declare ptr @malloc(i64)

; Release storage obtained from the same C allocator.
declare void @free(ptr)

; Terminate normally with the supplied C int status.
declare void @exit(i32)
