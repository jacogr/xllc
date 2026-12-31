; Copyright (c) 2026 xllc contributors
; SPDX-License-Identifier: MIT OR Apache-2.0

; Compare the retained path and the original failure in one aligned read.
declare i1 @llvm.vector.reduce.and.v6i1(<6 x i1>)
define private i1 @path(<6 x i64> %want) {
	%got = load <6 x i64>, ptr getelementptr (i64, ptr @observed, i64 2), align 8
	%equal = icmp eq <6 x i64> %got, %want
	%ok = call i1 @llvm.vector.reduce.and.v6i1(<6 x i1> %equal)
	ret i1 %ok
}

; Each recursive caller forwards the same site, ignoring the result.
define private void @recurse(i64 %depth) {
	%base = icmp eq i64 %depth, 0
	br i1 %base, label %done, label %nested
nested:
	%next = sub i64 %depth, 1
	call void @recurse(i64 %next)
	call ptr @.xllc.test.claim(ptr @observed, i1 false, i64 6)
	br label %done
done:
	ret void
}

; Exercise null, success, first claim, depths zero through five and recursion.
define private i1 @claims() {
	store [12 x i64] zeroinitializer, ptr @observed
	%off = call ptr @.xllc.test.claim(ptr null, i1 false, i64 1)
	%pass = call ptr @.xllc.test.claim(ptr @observed, i1 true, i64 2)
	%a = icmp eq ptr %off, null
	%b = icmp eq ptr %pass, null
	%empty = call i1 @path(<6 x i64> zeroinitializer)
	%first = call ptr @.xllc.test.claim(ptr @observed, i1 false, i64 3)
	%c = icmp eq ptr %first, getelementptr (i64, ptr @observed, i64 8)
	; Seed all four words so a forwarded wide mismatch cannot write either operand.
	store i256 123, ptr getelementptr (i64, ptr @observed, i64 8), align 8
	%p0 = call i1 @path(<6 x i64> <i64 3, i64 0, i64 0, i64 0, i64 0, i64 0>)
	%later = call ptr @.xllc.test.claim(ptr @observed, i1 false, i64 4)
	%d = icmp eq ptr %later, null
	%p1 = call i1 @path(<6 x i64> <i64 3, i64 1, i64 4, i64 0, i64 0, i64 0>)
	call ptr @.xllc.test.claim(ptr @observed, i1 true, i64 1)
	call ptr @.xllc.test.claim(ptr @observed, i1 false, i64 5)
	%p2 = call i1 @path(<6 x i64> <i64 3, i64 2, i64 4, i64 5, i64 0, i64 0>)
	call ptr @.xllc.test.claim(ptr @observed, i1 false, i64 6)
	%p3 = call i1 @path(<6 x i64> <i64 3, i64 3, i64 4, i64 5, i64 6, i64 0>)
	call ptr @.xllc.test.claim(ptr @observed, i1 false, i64 7)
	%p4 = call i1 @path(<6 x i64> <i64 3, i64 4, i64 4, i64 5, i64 6, i64 7>)
	call ptr @.xllc.test.claim(ptr @observed, i1 false, i64 8)
	%p5 = call i1 @path(<6 x i64> <i64 3, i64 5, i64 4, i64 5, i64 6, i64 8>)
	call void @recurse(i64 1024)
	; The generated mismatch forwards last even when its boolean result is ignored.
	call i1 @.xllc.test.6(ptr @observed)
	call i1 @.xllc.test.6(ptr null)
	%deep = call i1 @path(<6 x i64> <i64 3, i64 1030, i64 4, i64 5, i64 6, i64 11>)
	%payload = load i256, ptr getelementptr (i64, ptr @observed, i64 8), align 8
	%preserved = icmp eq i256 %payload, 123
	%ab = and i1 %a, %b
	%cd = and i1 %c, %d
	%returns = and i1 %ab, %cd
	%initial = and i1 %returns, %empty
	%early = and i1 %p0, %p1
	%middle = and i1 %p2, %p3
	%late = and i1 %p4, %p5
	%short = and i1 %early, %middle
	%full = and i1 %late, %deep
	%paths = and i1 %short, %full
	%results = and i1 %initial, %paths
	%ok = and i1 %results, %preserved
	ret i1 %ok
}
