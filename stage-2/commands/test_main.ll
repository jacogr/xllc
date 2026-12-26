; Copyright (c) 2026 xllc contributors
; SPDX-License-Identifier: MIT OR Apache-2.0

; The generated entry block supplies the selected function table, count,
; record stride in bytes and native write and errno addresses.
  %record = alloca i8, i64 %stride, align 8
  %state = getelementptr i64, ptr %record, i64 1
  br label %start
start:
  %index = phi i64 [ 0, %entry ], [ %id, %advance ]
  %id = add i64 %index, 1
  store i64 %id, ptr %record
  br label %clear
clear:
  ; Even a narrow failure after a wide mismatch must start with clean slots.
  %at = phi i64 [ 8, %start ], [ %next, %clear ]
  %slot = getelementptr i8, ptr %record, i64 %at
  store i64 0, ptr %slot
  %next = add i64 %at, 8
  %ready = icmp eq i64 %next, %stride
  br i1 %ready, label %send, label %clear
send:
  %completed = phi i1 [ false, %clear ], [ true, %invoke ]
  br label %write
write:
  ; A short write advances the offset. EINTR retries the remaining bytes.
  %offset = phi i64 [ 0, %send ], [ %sent, %progress ], [ %offset, %error ]
  %data = getelementptr i8, ptr %record, i64 %offset
  %remaining = sub i64 %stride, %offset
  %n = call i64 %writer(i32 3, ptr %data, i64 %remaining)
  %failed = icmp slt i64 %n, 0
  br i1 %failed, label %error, label %check
error:
  %address = call ptr %errno()
  %code = load i32, ptr %address
  %retry = icmp eq i32 %code, 4
  br i1 %retry, label %write, label %broken
check:
  %empty = icmp eq i64 %n, 0
  br i1 %empty, label %broken, label %progress
progress:
  %sent = add i64 %offset, %n
  %full = icmp eq i64 %sent, %stride
  br i1 %full, label %written, label %write
written:
  br i1 %completed, label %advance, label %invoke
invoke:
  ; A normal failed expectation still completes this case and runs the next.
  %cell = getelementptr ptr, ptr %tests, i64 %index
  %body = load ptr, ptr %cell
  %ok = call i1 %body(ptr %record)
  %status = select i1 %ok, i64 1, i64 2
  store i64 %status, ptr %state
  br label %send
advance:
  %done = icmp eq i64 %id, %count
  br i1 %done, label %exit, label %start
broken:
  ret i32 1
exit:
  ; The parent determines expectation success from the complete record stream.
  ret i32 0
}
