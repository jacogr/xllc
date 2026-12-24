; Copyright (c) 2026 xllc contributors
; SPDX-License-Identifier: MIT OR Apache-2.0

; The global takes the same function's address.
@slot = constant ptr @answer
define internal i32 @answer() {
  ret i32 21
}

; A same-file call counts, unlike this comment about @answer.
define i32 @local() {
  %value = call i32 @answer()
  ret i32 %value
}
