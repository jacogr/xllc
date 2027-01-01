<!--
Copyright (c) 2026, 2027 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Reproduce the M8 comparison

These are isolated inputs for the [pilot results](statement-macro-pilots.md).
Use the source tree at [97445773](https://github.com/jacogr/xllc/commit/97445773b7976e3e19021e86a28b831c8f0f1311)
with its pinned submodules. Run the Bash blocks in order from the repository root.
Use a fresh scratch directory. The web check uses Node's WebAssembly host API.

```bash
set -e
export LLVM_BIN=/opt/homebrew/opt/llvm@22/bin
export PATH="$LLVM_BIN:/opt/homebrew/opt/lld@22/bin:$PATH"
export SDKROOT="$(xcrun --show-sdk-path)"
make build verify FINAL_FLAGS=-O3
d=build/m8
mkdir -p "$d"/{reader,report,web}
```

## Reader

Both forms share the imports and the executable checks.

```bash
cat >"$d/reader/hand.xlls" <<'XLLS'
; Copyright (c) 2026, 2027 xllc contributors
; SPDX-License-Identifier: MIT OR Apache-2.0

&import <lib:reader> { %Reader, @reader.take }
&import <lib:endian> { @load.le16, @load.be16, @load.le32 }
XLLS
cp "$d/reader/hand.xlls" "$d/reader/macro.xlls"
cat >>"$d/reader/hand.xlls" <<'XLLS'

define ?i16 @read.le16(&ref %Reader ~r) {
	%part = &try @reader.take(~r, 2)
	&ret @load.le16(%part/data)
}

define ?i16 @read.be16(&ref %Reader ~r) {
	%part = &try @reader.take(~r, 2)
	&ret @load.be16(%part/data)
}

define ?i32 @read.le32(&ref %Reader ~r) {
	%part = &try @reader.take(~r, 4)
	&ret @load.le32(%part/data)
}
XLLS
cat >>"$d/reader/macro.xlls" <<'XLLS'

&macro &consume($reader, $width, $load) {
	%part = &try @reader.take($reader, $width)
	&ret $load(%part/data)
}

define ?i16 @read.le16(&ref %Reader ~r) {
	&consume(~r, 2, @load.le16)
}

define ?i16 @read.be16(&ref %Reader ~r) {
	&consume(~r, 2, @load.be16)
}

define ?i32 @read.le32(&ref %Reader ~r) {
	&consume(~r, 4, @load.le32)
}
XLLS
for v in hand macro; do
cat >>"$d/reader/$v.xlls" <<'XLLS'

&import <lib:reader> { @reader.from }

define i32 @main() {
	~r: %Reader = @reader.from(&"\01\02\03\04\05\06\07\08!")
	&if %a = @read.le16(~r) {
		&if icmp ne i16 %a, 513 { &ret 1 }
	} &else { &ret 2 }
	&if %b = @read.be16(~r) {
		&if icmp ne i16 %b, 772 { &ret 3 }
	} &else { &ret 4 }
	&if %c = @read.le32(~r) {
		&if icmp ne i32 %c, 134678021 { &ret 5 }
	} &else { &ret 6 }
	&if %short = @read.le16(~r) { &ret 7 }
	&if icmp ne i64 ~r/pos, 8 { &ret 8 }
	&ret 0
}
XLLS
done
```

## Report

Both forms share the imports and the executable checks.

```bash
cat >"$d/report/hand.xlls" <<'XLLS'
; Copyright (c) 2026, 2027 xllc contributors
; SPDX-License-Identifier: MIT OR Apache-2.0

&import <lib:encoding/json> {
	%Json, @json.object, @json.end_object, @json.field.array,
	@json.end_array, @json.string, @json.field.string
}
XLLS
cp "$d/report/hand.xlls" "$d/report/macro.xlls"
cat >>"$d/report/hand.xlls" <<'XLLS'

define i1 @emit(&ref(invalidate) %Json ~out, i1 %fail) {
	&try @json.object(~out)
	&try @json.field.array(~out, &"generics")
	&try @json.object(~out)
	&try @json.field.string(~out, &"name", &"T")
	&try @json.field.array(~out, &"constraints")
	&if %fail { &ret false }
	&try @json.string(~out, &"Drop")
	&try @json.end_array(~out)
	&try @json.end_object(~out)
	&try @json.end_array(~out)
	&try @json.field.array(~out, &"parameters")
	&try @json.string(~out, &"i32")
	&try @json.end_array(~out)
	&ret @json.end_object(~out)
}
XLLS
cat >>"$d/report/macro.xlls" <<'XLLS'

&macro &items($out, $key, $body) {
	&try @json.field.array($out, $key)
	$body
	&try @json.end_array($out)
}

define i1 @emit(&ref(invalidate) %Json ~out, i1 %fail) {
	&try @json.object(~out)
	&items(~out, &"generics") {
		&try @json.object(~out)
		&try @json.field.string(~out, &"name", &"T")
		&items(~out, &"constraints") {
			&if %fail { &ret false }
			&try @json.string(~out, &"Drop")
		}
		&try @json.end_object(~out)
	}
	&items(~out, &"parameters") {
		&try @json.string(~out, &"i32")
	}
	&ret @json.end_object(~out)
}
XLLS
for v in hand macro; do
cat >>"$d/report/$v.xlls" <<'XLLS'

&import <lib:encoding/json> { @json.finish, @json.destroy }
&import <lib:buffer> { @buffer.view }
&import <lib:str> { @str.equal }

define i32 @main() {
	~out: %Json = zeroinitializer
	&defer @json.destroy(~out)
	&if !@emit(~out, false) { &ret 1 }
	&if !@json.finish(~out) { &ret 2 }
	&if !@str.equal(@buffer.view(~out/buffer), &"{\22generics\22:[{\22name\22:\22T\22,\22constraints\22:[\22Drop\22]}],\22parameters\22:[\22i32\22]}\0A") { &ret 3 }
	@json.destroy(~out)
	&if @emit(~out, true) { &ret 4 }
	&if !@str.equal(@buffer.view(~out/buffer), &"{\22generics\22:[{\22name\22:\22T\22,\22constraints\22:[") { &ret 5 }
	&ret 0
}
XLLS
done
```

## Web consumer

Keep startup and the original imports. Replace only the tail beginning at the
comment before `@click`. The control is the complete pinned example.

```bash
cp vendor/xllc-bindings/examples/web/app.xlls "$d/web/hand.xlls"
sed '/^; Alternate the marker/,$d' "$d/web/hand.xlls" >"$d/web/macro.xlls"
cat >>"$d/web/macro.xlls" <<'XLLS'
&macro &paint($output, $canvas, $label, $x) {
	@web.set_text($output, $label)
	@web.fill_rect($canvas, $x, 8.0, 48.0, 48.0)
}

; Alternate the marker and its label on each button press.
define void @click(i32 %token) {
	&if icmp ne i32 %token, 1 { ret void }
	%canvas: %WebContext2D = load %WebContext2D, ptr @context
	%output: %WebElement = load %WebElement, ptr @label
	%left = @web.toggle_class(%output, &"left")

	@web.clear_rect(%canvas, 0.0, 0.0, 240.0, 64.0)
	&if icmp ne i32 %left, 0 {
		&paint(%output, %canvas, &"\E2\86\90 Left", 8.0)
	} &else {
		&paint(%output, %canvas, &"Right \E2\86\92", 184.0)
	}
	ret void
}
XLLS
```

## Inspect, expand and execute

Use the focused symbol to compare the call order and expansion parents. For
the other reader wrappers substitute `@read.be16` and `@read.le32`. Compare
the normalized IR separately from the native and Wasm binaries.

```bash
roots=(--no-config -I vendor/xllc-bindings/bindings/libc -I lib=vendor/xllc-lib/lib -I llvm=vendor/xllc-bindings/bindings/llvm)
for p in reader report web; do
  opts=("${roots[@]}")
  link=()
  case $p in
    reader) sym=@read.le16 ;;
    report) sym=@emit ;;
    web)
      sym=@click
      opts+=(-I vendor/xllc-bindings/bindings --target=wasm32-unknown-unknown)
      link=(--emit=wasm --link-arg=-Wl,--export=start --link-arg=-Wl,--export=click) ;;
  esac
  for v in hand macro; do
    b="$d/$p/$v"
    args=("$b.xlls" "${opts[@]}")
    build/xllc inspect "${args[@]}" --json >"$b.inspect"
    build/xllc inspect "${args[@]}" --symbol "$sym" --json >"$b.focus"
    build/xllc expand "${args[@]}" -o "$b.ll"
    sed -E 's/%__m1/%part/g; s/^[[:space:]]+//; s/[[:space:]]+$//; /^$/d' "$b.ll" >"$b.trim"
    for n in 0 3; do
      build/xllc build "${args[@]}" -O"$n" "${link[@]}" -o "$b$n"
      if [ "$p" != web ]; then "$b$n"; fi
    done
  done
  for suffix in .trim 0 3; do
    cmp "$d/$p/hand$suffix" "$d/$p/macro$suffix"
  done
done
```

The following host checks the emitted calls and decodes the labels from
linear memory. It does not simulate DOM rendering or browser handle lifetimes.

```bash
node --input-type=module - "$d"/web/{hand,macro}{0,3} <<'JS'
// Copyright (c) 2026, 2027 xllc contributors
// SPDX-License-Identifier: MIT OR Apache-2.0

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

for (const path of process.argv.slice(2)) {
  const events = [];
  let left = false;
  const text = (p, n) => new TextDecoder().decode(new Uint8Array(memory.buffer, p, n));
  const env = {
    query_selector: (p, n) => ({ output: 1, canvas: 2, "#controls": 3 })[text(p, n)],
    context_2d: id => id === 2 ? 4 : 0,
    create_element: () => 5,
    release() {}, append_child() {}, set_fill_style() {},
    on_click: (id, token) => (assert.deepEqual([id, token], [5, 1]), 6),
    set_attribute: (id, p, n, v, m) => events.push([id, text(p, n), text(v, m)]),
    set_text: (id, p, n) => events.push([id, text(p, n), n]),
    toggle_class(id, p, n) {
      assert.deepEqual([id, text(p, n)], [1, "left"]);
      return Number(left = !left);
    },
    clear_rect: (...args) => events.push(["clear", ...args]),
    fill_rect: (...args) => events.push(["fill", ...args])
  };
  const { instance } = await WebAssembly.instantiate(readFileSync(path), { env });
  const { memory, start, click } = instance.exports;
  start();
  click(0);
  assert.deepEqual(events, [[5, "Move", 4], [5, "aria-controls", "marker"], [1, "Ready", 5]]);
  for (const [label, size, x] of [["← Left", 8, 8], ["Right →", 9, 184], ["← Left", 8, 8]]) {
    events.length = 0;
    click(1);
    assert.deepEqual(events, [["clear", 4, 0, 0, 240, 64], [1, label, size], ["fill", 4, x, 8, 48, 48]]);
  }
  console.log("PASS", path);
}
JS
```

For the [negative checks](statement-macro-pilots.md#diagnostics), edit a
scratch copy of each form after the positive run. Run
`build/xllc check "$bad" "${opts[@]}" --json` with that pilot's options
from the loop. Expect exit 1. Read `diagnostics[0].location` and its optional
`expansions`. Leave the measured inputs unchanged.

## Measure

Build the ordinary comparison compiler from M7's parent with the same version
bytes. The compiler source being expanded and built is M7 in both runs.
The timing loop alternates the order, discards pair zero, and prints each
side's median milliseconds, median MiB and sixth and sixteenth ordered times.
Run without the suite or another benchmark running locally.

```bash
mkdir -p "$d/pre/build"
git archive 6e1e8ca6 stage-2 | tar xf - -C "$d/pre"
cp build/version.txt "$d/pre/build/"
build/xllc build "${roots[@]}" "$d/pre/stage-2/xllc.xlls" -o "$d/pre.bc"
clang -isysroot "$SDKROOT" -O3 "$d/pre.bc" -o "$d/before"
```

Run the following with Python 3 from the same directory.

```python
import os
import subprocess
import time
from pathlib import Path
from statistics import median

d = Path("build/m8")
roots = ["--no-config", "-I", "vendor/xllc-bindings/bindings/libc",
         "-I", "lib=vendor/xllc-lib/lib", "-I", "llvm=vendor/xllc-bindings/bindings/llvm"]
web = ["-I", "vendor/xllc-bindings/bindings", "--target=wasm32-unknown-unknown"]

def measure(cmd):
    start = time.perf_counter_ns()
    proc = subprocess.Popen(cmd)
    _, status, usage = os.wait4(proc.pid, 0)
    proc.returncode = os.waitstatus_to_exitcode(status)
    assert proc.returncode == 0, cmd
    return (time.perf_counter_ns() - start) / 1e6, usage.ru_maxrss / 1048576

for name in ["reader", "report", "web", "ordinary"]:
    pairs = [("build/xllc", d / name / (v + ".xlls")) for v in ["hand", "macro"]]
    if name == "ordinary":
        pairs = [(c, "stage-2/xllc.xlls") for c in [d / "before", "build/xllc"]]
    opts = roots + (web if name == "web" else [])
    for verb, target in [("expand", d / "out.ll"), ("build", d / "out.bc")]:
        samples = [[], []]
        for j in range(22):
            for i in [j % 2, 1 - j % 2]:
                compiler, source = pairs[i]
                sample = measure([compiler, verb, source, *opts, "-o", target])
                if j:
                    samples[i].append(sample)
                elif name == "ordinary":
                    if i == 0:
                        baseline = target.read_bytes()
                    else:
                        assert baseline == target.read_bytes()
        for side in samples:
            ms, rss = zip(*side)
            print(name, verb, median(ms), median(rss), sorted(ms)[5], sorted(ms)[15])
```
