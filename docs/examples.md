<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Worked examples

Each pair is a complete XLLC module and a hand-written reference expansion. The LLVM blocks can be checked independently today. Names and formatting illustrate one deterministic choice. The comments in the source identify the module. Compare behaviour and generated operations before freezing exact expansion snapshots.

## 1. Scan a slice

The byte sequence is space, tab, `x`, zero. The first non-space is at offset **2**. The first call precedes its definition. This exercises the declaration pass, named aggregate literals, SSA pointer field selection, a mutable argument, a nested instruction, a negated call and a loop exit.

### XLLC

```llvm
; Copyright (c) 2026 xllc contributors
; SPDX-License-Identifier: MIT OR Apache-2.0
%Str = &struct {
	data: ptr(i8),
	len: i64
}

; Return the offset of the first non-space byte.
define i32 @main() {
	%n = @skip(&s" \09x", 0)
	&ret trunc i64 %n to i32
}

; Advance from the supplied position without relying on a trailing zero.
define i64 @skip(%Str %s, i64 ~pos) {
	; Check the limit before each byte read, including the first.
	&while icmp ult i64 ~pos, %s/len {
		; Leave the first token byte for the caller.
		&if !@space(%s/data[~pos]) {
			&break
		}
		~pos = add i64 ~pos, 1
	}
	&ret ~pos
}

; Only spaces and tabs count as horizontal whitespace here.
define i1 @space(i8 %ch) {
	%blank = icmp eq i8 %ch, ' '
	&ret or i1 %blank, &(icmp eq i8 %ch, '\09')
}
```

### Reference LLVM IR

```llvm
; Copyright (c) 2026 xllc contributors
; SPDX-License-Identifier: MIT OR Apache-2.0
%Str = type { ptr, i64 }

define i32 @main() {
	%n = call i64 @skip(%Str { ptr @.xllc.str.0, i64 3 }, i64 0)
	%result = trunc i64 %n to i32
	ret i32 %result
}

define i64 @skip(%Str %s, i64 %initial) {
	%pos = alloca i64
	store i64 %initial, ptr %pos
	br label %test
test:
	%i = load i64, ptr %pos
	%s.len = extractvalue %Str %s, 1
	%inside = icmp ult i64 %i, %s.len
	br i1 %inside, label %body, label %done
body:
	%s.data = extractvalue %Str %s, 0
	%index = load i64, ptr %pos
	%addr = getelementptr i8, ptr %s.data, i64 %index
	%ch = load i8, ptr %addr
	%ws = call i1 @space(i8 %ch)
	br i1 %ws, label %advance, label %stop
stop:
	br label %done
advance:
	%old = load i64, ptr %pos
	%next = add i64 %old, 1
	store i64 %next, ptr %pos
	br label %test
done:
	%end = load i64, ptr %pos
	ret i64 %end
}

define i1 @space(i8 %ch) {
	%blank = icmp eq i8 %ch, 32
	%tab = icmp eq i8 %ch, 9
	%ws = or i1 %blank, %tab
	ret i1 %ws
}

@.xllc.str.0 = private unnamed_addr constant [4 x i8] c" \09x\00"
```

The pointer is used only after the unsigned bound test. The loop reloads the position on the back edge. Changing the input to `&s""` should return zero without accessing any byte.

## 2. Write through a buffer reference

The caller uses `&sizeof([1 x i8])` to supply one byte of capacity. The managed header and first call use trailing commas. The first append succeeds, the second fails and the first byte remains **42**. Both arms of the final conditional return. No merge block is needed. The buffer must describe writable storage of at least `cap` bytes. This helper reports a full buffer explicitly.

### XLLC

```llvm
; Copyright (c) 2026 xllc contributors
; SPDX-License-Identifier: MIT OR Apache-2.0
%Buffer = &struct {
	data: ptr(i8),
	len: i64,
	cap: i64
}

; Append one byte and report whether it fit.
define i1 @push(
	&ref %Buffer ~out,
	i8 %ch,
) {
	; Preserve the buffer when there is no space left.
	&if icmp uge i64 ~out/len, ~out/cap {
		&ret false
	}
	~out/data[~out/len] = %ch
	~out/len = add i64 ~out/len, 1
	&ret true
}

; Verify that the second write leaves the first byte intact.
define i32 @main() {
entry:
	~bytes: [1 x i8]
	~buf: %Buffer = zeroinitializer
	~buf/data = &addr(~bytes[0])
	~buf/cap = &sizeof([1 x i8])
	~ok: i1 =
		@push(
			&addr(~buf),
			42,
		)
	; The empty buffer must accept the first byte.
	&if !~ok {
		&ret 1
	}
	; A successful second write would exceed capacity.
	&if @push(&addr(~buf), 99) {
		&ret 2
	} &else {
		; Return the original byte so the test can detect corruption.
		&ret zext i8 ~bytes[0] to i32
	}
}
```

### Reference LLVM IR

```llvm
; Copyright (c) 2026 xllc contributors
; SPDX-License-Identifier: MIT OR Apache-2.0
%Buffer = type { ptr, i64, i64 }

define i1 @push(ptr %out, i8 %ch) {
	%len.ptr = getelementptr %Buffer, ptr %out, i32 0, i32 1
	%len = load i64, ptr %len.ptr
	%cap.ptr = getelementptr %Buffer, ptr %out, i32 0, i32 2
	%cap = load i64, ptr %cap.ptr
	%full = icmp uge i64 %len, %cap
	br i1 %full, label %reject, label %write
reject:
	ret i1 false
write:
	%data.ptr = getelementptr %Buffer, ptr %out, i32 0, i32 0
	%data = load ptr, ptr %data.ptr
	%index.ptr = getelementptr %Buffer, ptr %out, i32 0, i32 1
	%index = load i64, ptr %index.ptr
	%dst = getelementptr i8, ptr %data, i64 %index
	store i8 %ch, ptr %dst
	%target = getelementptr %Buffer, ptr %out, i32 0, i32 1
	%old.ptr = getelementptr %Buffer, ptr %out, i32 0, i32 1
	%old = load i64, ptr %old.ptr
	%next = add i64 %old, 1
	store i64 %next, ptr %target
	ret i1 true
}

define i32 @main() {
entry:
	%bytes = alloca [1 x i8]
	%buf = alloca %Buffer
	%ok = alloca i1
	store %Buffer zeroinitializer, ptr %buf
	%data = getelementptr %Buffer, ptr %buf, i32 0, i32 0
	%start = getelementptr [1 x i8], ptr %bytes, i32 0, i64 0
	store ptr %start, ptr %data
	%cap = getelementptr %Buffer, ptr %buf, i32 0, i32 2
	store i64 ptrtoint (ptr getelementptr ([1 x i8], ptr null, i32 1) to i64), ptr %cap
	%first = call i1 @push(ptr %buf, i8 42)
	store i1 %first, ptr %ok
	%flag = load i1, ptr %ok
	br i1 %flag, label %again, label %failed
failed:
	ret i32 1
again:
	%second = call i1 @push(ptr %buf, i8 99)
	br i1 %second, label %unexpected, label %read
unexpected:
	ret i32 2
read:
	%p = getelementptr [1 x i8], ptr %bytes, i32 0, i64 0
	%byte = load i8, ptr %p
	%result = zext i8 %byte to i32
	ret i32 %result
}
```

## Reproduce the checks

Save either reference block as `build/example.ll` and use matching LLVM tools with opaque pointers. The examples deliberately return nonzero values from `main`. Run the final command in a shell without automatic exit on nonzero status.

```sh
clang -x ir - -O0 -c -emit-llvm -Xclang -disable-llvm-passes -o build/example.bc < build/example.ll
llvm-dis build/example.bc -o build/roundtrip.ll
opt -passes=verify build/roundtrip.ll -o build/roundtrip.bc
opt -passes=mem2reg -S build/roundtrip.bc -o build/promoted.ll
lli build/promoted.ll
echo "$?"
```

Expect 2 for the scanner and 42 for the buffer. Inspect the scanner's promoted loop for a phi in place of the position slot. Buffers whose addresses escape need not be promoted. To check the XLLC source blocks, save each in turn as `build/example.xlls` and run `build/xllc expand build/example.xlls -o build/example.ll` before the same LLVM checks.
