; Copyright (c) 2026 xllc contributors
; SPDX-License-Identifier: MIT OR Apache-2.0

; The bottom return, 128 recursive callers and the test all forward. Only
; the first three and test remain, followed by the original i32 operands.
declare i1 @llvm.vector.reduce.and.v8i1(<8 x i1>)
define i32 @main() {
	%record = alloca [10 x i64], align 8
	store [10 x i64] zeroinitializer, ptr %record
	%pass = call i1 @.xllc.test.11(ptr %record)
	%failure = getelementptr i64, ptr %record, i64 2
	%got = load <8 x i64>, ptr %failure, align 8
	%equal = icmp eq <8 x i64> %got, <i64 14, i64 130, i64 11, i64 12, i64 12, i64 5, i64 3, i64 8>
	%match = call i1 @llvm.vector.reduce.and.v8i1(<8 x i1> %equal)
	%failed = xor i1 %pass, true
	%ok = and i1 %failed, %match
	%status = select i1 %ok, i32 0, i32 1
	ret i32 %status
}
