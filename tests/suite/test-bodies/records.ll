; Copyright (c) 2026 xllc contributors
; SPDX-License-Identifier: MIT OR Apache-2.0

; Poison all scalar slots. A status-only rejection must leave them untouched.
define private i1 @check(ptr %fn, i64 %site, i64 %actual, i64 %expected) {
	store [12 x i64] [i64 42, i64 0, i64 0, i64 0, i64 0, i64 0, i64 0, i64 0, i64 -1, i64 -1, i64 -1, i64 -1], ptr @observed
	%pass = call i1 %fn(ptr @observed)
	%id = load i64, ptr @observed
	%outcome = load i64, ptr getelementptr (i64, ptr @observed, i64 1)
	%got = load i64, ptr getelementptr (i64, ptr @observed, i64 2)
	%a = load i64, ptr getelementptr (i64, ptr @observed, i64 8)
	%b = load i64, ptr getelementptr (i64, ptr @observed, i64 9)
	%failed = xor i1 %pass, true
	%identity = icmp eq i64 %id, 42
	%untouched = icmp eq i64 %outcome, 0
	%where = icmp eq i64 %got, %site
	%left = icmp eq i64 %a, %actual
	%right = icmp eq i64 %b, %expected
	%header = and i1 %identity, %untouched
	%status = and i1 %failed, %where
	%values = and i1 %left, %right
	%ok = and i1 %header, %status
	%all = and i1 %ok, %values
	ret i1 %all
}

; Each direct invocation starts fresh after the deep forwarding chain.
define i32 @main() {
	%claims = call i1 @claims()
	%a = call i1 @check(ptr @.xllc.test.0, i64 1, i64 -1, i64 -1)
	%b = call i1 @check(ptr @.xllc.test.1, i64 3, i64 1, i64 -1)
	store i1 true, ptr @choose
	%c = call i1 @check(ptr @.xllc.test.0, i64 2, i64 -1, i64 -1)
	; The outer guard forwards the helper return without replacing it.
	%origin = call i1 @check(ptr @.xllc.test.1, i64 14, i64 -1, i64 -1)
	%forwarded = call i1 @path(<6 x i64> <i64 14, i64 1, i64 4, i64 0, i64 0, i64 0>)
	%d = and i1 %origin, %forwarded
	%e = call i1 @check(ptr @.xllc.test.2, i64 6, i64 0, i64 1)
	%f = call i1 @check(ptr @.xllc.test.3, i64 7, i64 -1, i64 -1)
	%g = call i1 @check(ptr @.xllc.test.4, i64 9, i64 -1, i64 -1)
	%h = call i1 @check(ptr @.xllc.test.5, i64 10, i64 -1, i64 -1)
	; The i128 actual occupies words 8 and 9, expected occupies 10 and 11.
	%i = call i1 @check(ptr @.xllc.test.6, i64 11, i64 0, i64 1)
	%wide = load i128, ptr getelementptr (i64, ptr @observed, i64 10), align 8
	%j = icmp eq i128 %wide, 1
	%address = ptrtoint ptr @trace to i64
	%k = call i1 @check(ptr @.xllc.test.7, i64 12, i64 %address, i64 0)
	%l = call i1 @check(ptr @.xllc.test.8, i64 13, i64 0, i64 -1)
	%count = load i32, ptr @trace
	%once = icmp eq i32 %count, 11
	%ab = and i1 %a, %b
	%cd = and i1 %c, %d
	%ef = and i1 %e, %f
	%gh = and i1 %g, %h
	%ij = and i1 %i, %j
	%kl = and i1 %k, %l
	%edges = and i1 %ab, %cd
	%errors = and i1 %ef, %gh
	%values = and i1 %ij, %kl
	%outcomes = and i1 %edges, %errors
	%complete = and i1 %outcomes, %values
	%direct = and i1 %complete, %once
	%ok = and i1 %direct, %claims
	%status = select i1 %ok, i32 0, i32 1
	ret i32 %status
}
