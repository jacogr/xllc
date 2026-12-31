; Copyright (c) 2026 xllc contributors
; SPDX-License-Identifier: MIT OR Apache-2.0

; The generated signature supplies record, success and the one-based site.
entry:
  %inactive = icmp eq ptr %record, null
  %skip = or i1 %inactive, %success
  br i1 %skip, label %done, label %check
check:
  ; Only the first rejection owns the payload.
  %failure = getelementptr i64, ptr %record, i64 2
  %original = load i64, ptr %failure
  %first = icmp eq i64 %original, 0
  br i1 %first, label %claim, label %forward
claim:
  store i64 %site, ptr %failure
  %payload = getelementptr i64, ptr %record, i64 8
  ret ptr %payload
forward:
  ; Retain the first three callers and replace only the latest thereafter.
  %count = getelementptr i64, ptr %record, i64 3
  %previous = load i64, ptr %count
  %early = icmp ult i64 %previous, 3
  %slot = select i1 %early, i64 %previous, i64 3
  %index = add i64 %slot, 4
  %caller = getelementptr i64, ptr %record, i64 %index
  store i64 %site, ptr %caller
  %next = add i64 %previous, 1
  store i64 %next, ptr %count
  br label %done
done:
  ret ptr null
}
