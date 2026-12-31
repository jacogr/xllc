; Copyright (c) 2026 xllc contributors
; SPDX-License-Identifier: MIT OR Apache-2.0

; Invoke the private definitions in the same LLVM module and check cleanup order.
define i32 @main() {
	%record = alloca [10 x i64], align 8
	store [10 x i64] zeroinitializer, ptr %record
	%a = call i1 @.xllc_.test.0(ptr %record)
	%b = call i1 @.xllc_.test.1(ptr %record)
	%c = call i1 @.xllc_.test.2(ptr %record)
	store [10 x i64] zeroinitializer, ptr %record
	%d = call i1 @.xllc_.test.3(ptr %record)
	store [10 x i64] zeroinitializer, ptr %record
	%e = call i1 @.xllc_.test.4(ptr %record)
	%succeeded = and i1 %a, %b
	%all = and i1 %succeeded, %e
	%unexpected = or i1 %c, %d
	%rejected = xor i1 %unexpected, true
	%statuses = and i1 %all, %rejected
	%order = load i32, ptr @trace
	%correct = icmp eq i32 %order, 123456
	%ok = and i1 %statuses, %correct
	%status = select i1 %ok, i32 0, i32 1
	ret i32 %status
}
