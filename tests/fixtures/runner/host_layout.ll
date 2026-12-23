; Copyright (c) 2026 xllc contributors
; SPDX-License-Identifier: MIT OR Apache-2.0

%Resource = type { i32, i64 }
@index = global i64 1
@buffer = global [32 x i8] zeroinitializer, align 8

; The fixed and dynamic accesses must agree even if only one is folded.
define i32 @main() {
  store i32 15, ptr getelementptr (i8, ptr @buffer, i64 16)
  %fixed = getelementptr %Resource, ptr @buffer, i64 1
  store volatile i32 42, ptr %fixed
  %i = load volatile i64, ptr @index
  %dynamic = getelementptr %Resource, ptr @buffer, i64 %i
  %result = load volatile i32, ptr %dynamic
  ret i32 %result
}
