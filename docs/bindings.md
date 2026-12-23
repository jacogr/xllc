<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# External declaration catalogues

The [C track](native-plan.md#external-bindings) lets a source file name external functions through a local namespace. Each declaration keeps the actual LLVM symbol. An import makes the interface available, a qualified use selects a declaration, and the final link supplies its implementation.

Native module commands [register application headers](#registering-application-headers) through active marked includes or explicit file and directory paths with `-I PATH` or `-IPATH`. A registered file replaces its declared header in full. The first angle import still validates `XLLC_BINDINGS_DIR`, even when a registration supplies that key.

See the [embedded bindings plan](bindings-plan.md) for the compiler adoption and remaining distribution steps.

## Installed libc bindings

The [maintained disk bindings](../bindings) cover the compiler's libc and POSIX dependencies plus the original disk functions. Each header has one self-contained source. The bootstrap and native compiler share these declarations through explicit brace imports. Building the compiler needs neither installed bindings nor system header parsing.

| Header | Functions exposed to callers |
|---|---|
| [arpa/inet.h](../bindings/arpa/inet.xlls) | inet_pton, inet_ntop and text buffer capacities |
| [sys/socket.h](../bindings/sys/socket.xlls) | Socket descriptors, addresses, options, transfers and shutdown |
| [netdb.h](../bindings/netdb.xlls) | getaddrinfo, freeaddrinfo, getnameinfo, gai_strerror, %Addrinfo and conversion flags and errors |
| [netinet/in.h](../bindings/netinet/in.xlls) | %SockaddrIn, %SockaddrIn6, IPPROTO_TCP and IPPROTO_UDP |
| [dlfcn.h](../bindings/dlfcn.xlls) | dlopen, dlsym, dlerror, dlclose, %DlHandle and loader flags |
| [sys/mman.h](../bindings/sys/mman.xlls) | Memory mapping, page protection, synchronization, locking and advice |
| [semaphore.h](../bindings/semaphore.xlls) | Named semaphore operations and glibc unnamed semaphores |
| [pthread.h](../bindings/pthread.xlls) | pthread_create, pthread_join, pthread_detach, pthread_equal, pthread_self and reader-writer locks |
| [locale.h](../bindings/locale.xlls) | setlocale, localeconv and the six C11 category constants |
| [ctype.h](../bindings/ctype.xlls) | C11 narrow character predicates and case conversions |
| [wchar.h](../bindings/wchar.xlls) | Wide strings, memory, numeric parsing and multibyte conversions |
| [wctype.h](../bindings/wctype.xlls) | C11 wide character predicates, case conversions, named classes and transformations, plus `&WEOF` |
| [stdlib.h](../bindings/stdlib.xlls) | malloc, calloc, realloc, aligned_alloc, free, exit, getenv, realpath, mkstemp, mkdtemp, atoi, atol, atoll, strtol, strtoll, strtoul, strtoull, atof, strtod, strtof |
| [math.h](../bindings/math.xlls) | Scalar trigonometry, hyperbolic functions, powers, logarithms, scaling, rounding, remainders, error and gamma functions, minimum and maximum, fused multiply-add, decomposition and NaN construction |
| [inttypes.h](../bindings/inttypes.xlls) | strtoimax, strtoumax |
| [string.h](../bindings/string.xlls) | C11 memory and string functions from §7.24, excluding optional Annex K |
| [strings.h](../bindings/strings.xlls) | ffs, strcasecmp, strncasecmp and the legacy bcmp, bcopy, bzero, index, rindex |
| [stdio.h](../bindings/stdio.xlls) | printf, fprintf, snprintf, puts, dprintf, fopen, fread, fwrite, fgets, fputs, fgetc, fputc, feof, clearerr, ferror, fclose, tmpfile, fileno, fseek, ftell, rewind, fflush, rename, scanf, fscanf, sscanf |
| [unistd.h](../bindings/unistd.xlls) | read, write, getpid, getppid, fork, dup, dup2, close, execvp, _exit, fsync, unlink, readlink, rmdir, link, lseek, access |
| [dirent.h](../bindings/dirent.xlls) | opendir, fdopendir, dirfd, readdir, rewinddir, telldir, seekdir, closedir |
| [fcntl.h](../bindings/fcntl.xlls) | open, fcntl, access modes and descriptor flags |
| [sys/stat.h](../bindings/sys/stat.xlls) | futimens, utimensat |
| [spawn.h](../bindings/spawn.xlls) | posix_spawn, posix_spawnp, %SpawnAttr and %SpawnFileActions initialization and destruction, addclose, adddup2 |
| [signal.h](../bindings/signal.xlls) | raise, kill, signal and selected signal numbers |
| [sys/wait.h](../bindings/sys/wait.xlls) | wait, waitpid, WNOHANG, WUNTRACED, WCONTINUED |
| [sys/time.h](../bindings/sys/time.xlls) | gettimeofday, getitimer, setitimer, utimes and interval timer identifiers |
| [time.h](../bindings/time.xlls) | clock, clock_gettime, clock_getres, timespec_get, clock identifiers, time, difftime, gmtime, localtime, gmtime_r, localtime_r, mktime, strftime |
| [float.h](../bindings/float.xlls) | float and double limits, precision and exponent ranges |
| [limits.h](../bindings/limits.xlls) | integer bounds, CHAR_BIT and MB_LEN_MAX |
| [errno.h](../bindings/errno.xlls) | errno_location and shared error codes |
| [mach-o/dyld.h](../bindings/mach-o/dyld.xlls) | _NSGetExecutablePath on Darwin |
| [mach/mach_time.h](../bindings/mach/mach_time.xlls) | mach_absolute_time on Darwin |

On Darwin, use `&import <mach/mach_time.h> { @mach_absolute_time }` to [sample uptime ticks](../tests/native/mach_time.xlls). Subtract two unsigned 64-bit samples to measure an interval excluding sleep. The units are hardware ticks. Converting to nanoseconds requires the timebase ratio, which this binding omits. Both glibc Linux targets retain the header key and reject the selective import. For a clock with seconds and nanoseconds, see `@clock_gettime` in `<time.h>`.

For `<math.h>`, use the unsuffixed names for `double` and the `f` suffix for `float`. A fixed `float` argument keeps its precision. The [shared consumer](../tests/native/c_bindings.xlls) explicitly narrows the result of `@hypot` with `fptrunc` before calling `@sinf`.

Use `i32` for the C `int` exponent in `ldexp` and `scalbn` and for the result of `ilogb`. The `scalbln` exponent is a signed C `long` (`i64`). Both the `long` and `long long` rounding families return `i64` on these targets, including their single-precision forms. For example, `@llroundf` takes `float` and returns `i64`.

Use a separate writable `i32` slot for the exponent from `@frexp` or `@frexpf` and for the quotient bits from `@remquo` or `@remquof`. Match the integral output of `@modf` to a `double` slot and `@modff` to a `float` slot. Pass the address with `&addr(~slot)`. Both `@nan` and `@nanf` accept a protected NUL-terminated tag. The host chooses how to interpret it.

On glibc Linux link with `xllc build main.xlls -o main -lm`. Put `-lm` after any other inputs that reference math functions. On Darwin use `xllc build main.xlls -o main`. Clang links libSystem by default. If Clang cannot find the SDK, set `export SDKROOT="$(xcrun --show-sdk-path)"`. Importing a header does not add libraries to the link command.

For `@aligned_alloc` in `<stdlib.h>`, pass the alignment first and the byte count second. Use an alignment supported by the host and a size that is an integral multiple of it. Both arguments are `size_t` (`i64`). Check for null before use and release the storage with `@free`. The [shared consumer](../tests/native/c_bindings.xlls) passes the result directly to `@free`.

For `<stdlib.h>`, pass a NUL-terminated string with a representable decimal prefix to `@atoi` (signed `i32`), `@atol` or `@atoll` (signed `i64` on these targets). These calls provide no end pointer or reliable error indication.

Use `@strtol` or `@strtoll` for a signed `i64` result with an optional end pointer. Pass a NUL-terminated string, a separate writable slot such as `&addr(~tail)` where `~tail: ptr(&const i8)`, and base zero or 2 through 36. Pass `null` to discard the end pointer. Keep the slot disjoint from the input to respect C `restrict`. The stored pointer borrows the original bytes, including when no digits were consumed and it points to the start. Read it only while the string is live. See the [shared consumer](../tests/native/c_bindings.xlls).

Use `@strtoul` or `@strtoull` for an unsigned result with the same input, end slot and base rules. LLVM represents the full unsigned range in `i64`. Use unsigned operations such as `icmp ult` for ordering, `udiv` for division and `urem` for the remainder.

For floating conversions, `@atof` returns `double` without an end pointer. Use `@strtod` for `double` or `@strtof` for `float` with an optional end slot and no base argument. The same protection and lifetime rules apply to the suffix. The [long double ABI](https://github.com/jacogr/xllc/issues/589) varies across targets, so the catalogue omits `strtold`.

For `<inttypes.h>`, use `@strtoimax` for signed `intmax_t` and `@strtoumax` for unsigned `uintmax_t`. Both use `i64` on the supported targets. The same end-slot and lifetime rules apply. A conversion can pass its protected suffix directly to the next conversion.

Use `@setlocale(&LC_ALL, &z"C")` to select the C locale for the process.
Pass null as the second argument to query a category. A null result indicates
failure. Copy the borrowed name before the next call to `@setlocale`.
`@localeconv()` lends a read-only opaque `%Lconv` pointer. A locale change
or another call to `@localeconv` may overwrite its data. Never modify or free
either result.

For `<ctype.h>`, pass EOF or an unsigned byte promoted to C `int`. Use `zext i8 %byte to i32` for a byte loaded from storage. Test classification results against zero because the implementation can return a mask. The [import example](../tests/native/c_bindings.xlls) uses the callable symbols even when the SDK also provides function-like macros.

For `<wctype.h>`, pass a valid wide character in the current locale or `&WEOF` as `i32`. Infer the result of `@wctype` or `@wctrans` and pass it to the corresponding `@iswctype` or `@towctrans` call. The [descriptor types vary by OS](libc-coverage.md#b3-wide-characters). Check that a requested name is supported before using its descriptor. Use the same locale for lookup and use.

Use `memmove` when the source and destination may overlap. The original `memcpy` signature is unchanged and requires non-overlapping ranges. Source qualifiers do not enforce C `restrict` or emit LLVM `noalias`. Both copy functions and `memset` return the writable destination. A non-null `memchr` result points into the input and retains read-only access, even when the caller supplied mutable storage. Lengths count bytes and include embedded zeros.

For the following C `restrict` contracts, keep the writable range separate from the source or delimiter set. XLLC checks pointer access. Callers must also provide enough storage and prevent overlap.

- `strcpy` and `strcat` copy the terminating NUL. For `strncat`, reserve room for the existing prefix, the appended bytes and a terminator. The count limits only the appended source bytes.
- `strncpy` writes the full count, padding short inputs with zeros. A full-width result may lack a terminator. The copy and append functions return the writable destination.
- `strtok` modifies the input in place. A token borrows that writable storage. Pass null to resume the same scan. Keep the buffer live and avoid interleaving scans because the function saves its position internally.
- `strxfrm` returns the required length excluding the terminator. A zero capacity permits a null destination. Only use the output as a string if the return value is less than the supplied capacity.

A successful `strchr`, `strpbrk`, `strrchr` or `strstr` call returns a read-only pointer into its first string. Check for null before reading a possible miss. A match shares the original string’s lifetime and cannot be freed independently. These declarations keep the result read-only even when the caller supplied a writable buffer.

The separate [`strings.h` catalogue](libc-coverage.md#b1-strings-header) places the **source first** in `bcopy`. It accepts overlapping ranges. Only the second pointer is writable. Use `bcmp` for equality and `memcmp` for ordering. Like `strchr` and `strrchr`, the legacy `index` and `rindex` functions return read-only matches.

Treat the message returned by `@strerror` as a read-only loan from libc. Do not write to it or free it. Copy the text if it must survive another error lookup or the end of the calling thread. The compiler protects the bytes through `ptr(&const i8)` but cannot enforce that lifetime. See the [Linux lifetime rules](https://man7.org/linux/man-pages/man3/strerror.3.html).

The original C9 audit covers 40 compiler externals on Darwin and 39 on Linux. The original eight disk functions overlap on `free`, `memcpy`, `strlen` and `strcmp`, giving 44 and 43 distinct physical functions respectively. The directory stream subset adds three functions for [binding inspection](tooling.md#inspect-the-active-bindings). On Darwin arm64, `d_type` and `d_name` start at offsets 20 and 21. On glibc arm64 and x86-64 they start at 18 and 19. The returned entry is borrowed until the next read or close on that stream.

Both hosts use 64-bit `size_t`, `ssize_t`, `long` and `off_t`, 32-bit C `int` and opaque stream pointers. `%Timespec` contains two signed 64-bit fields. Apply C default promotions to explicit variadic calls, including `fcntl`. The compiler retains its plain Darwin `realpath` spelling and frees the allocation returned for a null destination.

Keep the `@fgetc` result as `i32` until checking for EOF. Use `@feof` and `@ferror` to distinguish end of file from an error. Pass a C `int` to `@fputc` before the stream argument. The [shared consumer](../tests/native/c_bindings.xlls) uses `@rewind` to switch from writing to reading. `@ftell` returns the signed C `long` position as `i64`. `@clearerr` clears the stream indicators.

Stream operations use `ptr(%FILE)`. Importing `@tmpfile` and `@fclose` is enough to pass an inferred stream between them. Select `%FILE` too when writing the type explicitly, or use `ptr(io::%FILE)` with `&import <stdio.h> as io`. A known pointer to another named handle fails the stream argument check. The original `fopen` path and mode and the `fread` and `fwrite` buffers retain their plain `ptr` signatures. The annotation preserves the C pointer ABI and carries no ownership policy. Check for null before using a newly opened stream and close it on every exit after a successful open.

Pass `@fgets` a writable byte buffer, a positive `i32` capacity including room for the terminating NUL, and the stream. Keep the capacity within the allocation. Check the result for null before use. A successful call returns a writable pointer to the same buffer, which remains owned by the caller after the stream closes. `@fputs` accepts a read-only NUL-terminated string and leaves newline handling to the caller. For both functions keep the byte range separate from storage used by the stream to satisfy C `restrict`.

Use explicit LLVM calls for formatted I/O. Pass a read-only NUL-terminated format. For output, promote a `float` to `double` with `fpext` and narrow integers to C `int` with `sext` or `zext` according to signedness. The [shared consumer](../tests/native/c_bindings.xlls) passes both promoted types to `@snprintf`. Supply a writable buffer and its `i64` byte capacity including the terminator. Keep the destination disjoint from the format and any string inputs. A negative result indicates failure. A nonnegative result at least as large as capacity indicates that the full string did not fit. For `@fprintf`, pass the stream before the format and keep the format separate from stream storage.

Import `@scanf`, `@fscanf` and `@sscanf` by their public names. [OS guards](inputs.md#host-guards) select direct Darwin calls or glibc’s `__isoc99_` symbols. Supply writable pointers matching the format, such as a pointer to `i32` for `%d`, `float` for `%f` or `double` for `%lf`. Bound string fields to leave space for the terminator. Keep input, format and output storage separate and check the assignment count before reading outputs. Explicit LLVM calls leave these contracts with the caller.

Use `@clock_gettime(&CLOCK_MONOTONIC, &addr(~sample))` with caller-owned
`~sample: %Timespec` for elapsed time. Check for zero before reading
`~sample/tv_sec` (seconds) and `~sample/tv_nsec` (nanoseconds within the second).
For clock resolution, pass writable `%Timespec` storage on every supported
host with `@clock_getres(&CLOCK_MONOTONIC, &addr(~sample))`. Passing null
can crash on Darwin arm64. Check for zero before reading the result. To sample
UTC with C11, call `@timespec_get(&addr(~sample), &TIME_UTC)` and check for
`&TIME_UTC` on success.

`@clock()` returns process CPU ticks as `i64`. Check for the all-ones error
value before converting with `&CLOCKS_PER_SEC`. Use unsigned conversion on
Darwin and signed conversion on glibc. The process and thread CPU clock
identifiers instead select `%Timespec` readings via `@clock_gettime`.

Use a signed `i64` for `time_t` seconds. `@time` can store the result in a
writable slot or accept null. `@difftime` returns the difference in seconds
as a `double`. For UTC, pass a pointer to the seconds and caller-owned
`%Tm` storage to `@gmtime_r`. Use `@localtime_r` for local time. Check the
returned pointer for null before reading the record. The year counts from
1900 and the month counts from zero.

`@gmtime` and `@localtime` return borrowed, read-only pointers into static
storage that another conversion can overwrite. Never free those pointers.
Even in a caller-owned record, `tm_zone` borrows the zone name. Copy the
name if it must survive changes to the timezone. `@mktime` interprets and
normalizes a writable record in local time. Use `@strftime` with a separate
writable output buffer, its byte capacity, a format and a readable record.
A zero result gives no usable length.

For wall time in microseconds, import `%Timeval` and `@gettimeofday` from
`<sys/time.h>`. Call `@gettimeofday(&addr(~now), null)` with writable
`~now: %Timeval` and check for zero. The first field holds seconds. The
fractional field `tv_usec` uses `i32` on Darwin and `i64` on glibc.
For `@utimes`, supply a path and a pointer to the first of two consecutive
`%Timeval` records in access and modification order, or null for current time.

`@getitimer` writes to an `%Itimerval` record. Its `it_interval` field holds
the repeat interval and `it_value` holds the remaining time. `@setitimer`
changes the process timer and accepts a separate output for the old settings
or null. A timer expiration can deliver a signal to the process.

Use an explicit variadic call for `@open`. Combine one access mode with any
optional flags using `or i32`. To read an existing file with a NUL-terminated
path in `%path`, import `@open`, `&O_RDONLY` and `&O_CLOEXEC` from `<fcntl.h>`.

```llvm
%flags = or i32 &O_RDONLY, &O_CLOEXEC
%fd = call i32 (ptr, i32, ...) @open(ptr %path, i32 %flags)
```

Check for a negative result before using the descriptor. Close each successful
open with `@close`. When using `&O_CREAT`, pass the mode as a third `i32`
operand even on Darwin arm64, where C promotes the narrower `mode_t`.
Combine `&S_IRUSR` and `&S_IWUSR` for owner read and write permission.
The process umask can remove requested permissions. Use `&O_EXCL` with
`&O_CREAT` to fail if the path already exists. The [consumer](../tests/native/c_bindings.xlls)
uses this combination before reopening the file without a mode argument.

`&F_GETFL` and `&F_SETFL` operate on file status flags. Use `&F_GETFD` and
`&F_SETFD` for descriptor flags such as `&FD_CLOEXEC`.

Use `@getpid()` and `@getppid()` for process and parent IDs. Prefer
`@waitpid` with a specific child ID when another caller may also own children.
`@wait` can collect any child. Both accept null when no status is needed.
Otherwise pass a writable `i32` slot and read it only after a positive result.
With `&WNOHANG`, zero means no requested status is available yet. A stopped
or continued child still needs a terminal wait. The [process library](../src/lib/process.xlls)
decodes terminal statuses and retries interrupted waits.

Use `@posix_spawn` with an executable path or `@posix_spawnp` to search
PATH for a bare name. Supply a writable `i32` child ID and null-terminated
argument and environment vectors. Pass null for default file actions or
attributes. For custom file actions, initialize `%SpawnFileActions` with
`@posix_spawn_file_actions_init` before appending close or dup2 operations.
Initialize `%SpawnAttr` with `@posix_spawnattr_init`. Keep both objects in
place, leave their storage to libc and call the matching destroy function
once for each successful initialization.

Spawn calls return an error number directly. Only a zero result supplies a
child ID. Collect that child with `@waitpid` even if releasing the spawn
objects fails. See the [process fixture](../tests/native/process.xlls).

Use `@raise` for the calling thread or `@kill` with a positive process ID
for a specific process. Pass a `void (i32)` handler to `@signal`. Its return
value can represent a previous handler, a default or ignored disposition,
or installation failure. Never call it without establishing that it is
a real handler. The [process fixture](../tests/native/process.xlls) installs
a handler only in a child and exits through `@_exit`.

Use `@read` with an `i32` descriptor, writable byte storage and an `i64` byte
count. The signed `i64` result is the number of bytes read or a negative
error. A positive-length read can return fewer bytes than requested or zero
at end of file.

`@fileno` lends the stream's descriptor. Use `@dup` to acquire a separate
descriptor before `@fclose` if you need to keep the file open. Check for a
negative result and close a successful duplicate with `@close`. The two
descriptors share a file offset. The [consumer](../tests/native/c_bindings.xlls)
closes the stream before repositioning the duplicate with `@lseek`.

Import floating bounds with `&import <float.h> { &FLT_MIN, &DBL_TRUE_MIN }`.
Use `float` for `&FLT_MIN` and `double` for `&DBL_TRUE_MIN`. The `MIN` values
are the smallest positive normal numbers. The `TRUE_MIN` values include
subnormals. Use `i32` for precision, radix, exponent and subnormal metadata.
For long double, only the exponent limits and `&LDBL_HAS_SUBNORM` are available.

Import integer bounds with `&import <limits.h> { &INT_MIN, &ULLONG_MAX }`.
Use `i32` for the promoted character, short and int limits and `i64` for long
and long long. The operands are decimal constants. Choose signed or unsigned
LLVM operations to match the value. Use explicit signed or unsigned character
bounds since plain `char` varies by architecture.

Import error numbers such as `&EDOM`, `&ERANGE` and `&EILSEQ` from `<errno.h>`. Values follow the selected OS.

`@errno_location` returns the thread's `ptr(i32)` through Darwin's `@__error` or glibc's `@__errno_location`. Read it immediately after an error.

The `@skip` comments record deliberate omissions. Both hosts use the accessor for the `errno` macro and the process library for `WIFEXITED`, `WEXITSTATUS`, `WIFSIGNALED` and `WTERMSIG`. Linux also omits Darwin's `F_GETPATH` and `_NSGetExecutablePath` in favor of procfs. Host selection preserves these comments for review.

Use `@exit(i32)` for normal C process termination. The following example selects it directly and looks up the string operation through a namespace.

```llvm
&import <stdlib.h> { @exit }
&import <string.h> as text

; Exit with the byte length of the string.
define i32 @main() {
    %length = text::@strlen(&z"abc")
    %status = trunc i64 %length to i32
    @exit(%status)
    unreachable
}
```

### Numeric addresses

Import `&AF_INET` or `&AF_INET6` from `<sys/socket.h>`. Pass the family,
a NUL-terminated numeric string and writable address storage to
`@inet_pton` from `<arpa/inet.h>`. The result is 1 on success, 0 for
invalid text or -1 for an unsupported family. Read the output only on
success. Use an `i32` slot for IPv4 or `[4 x i32]` for IPv6. Both hold
network-order bytes, so leave the byte order unchanged.

Pass the same family and address to `@inet_ntop` with a separate writable
text buffer and its capacity in bytes. Use `&INET_ADDRSTRLEN` for IPv4
or `&INET6_ADDRSTRLEN` for IPv6. The read-only result aliases the buffer
on success and is null on failure. Neither call performs name resolution.

### Socket descriptors and addresses

Close every descriptor returned by `@socket` or `@accept` with `@close`
from `<unistd.h>`. A successful `@socketpair` fills a writable
`[2 x i32]` and transfers both descriptors to the caller. `@shutdown`
disables one or both directions and leaves the descriptor open.

For IPv4 and IPv6, zero the entire address record from `<netinet/in.h>`.
Set the family from `<sys/socket.h>` and the length byte on Darwin.
Store the port in network order. Pass the address of `sin_addr` or
`sin6_addr` to `@inet_pton`. The latter uses four aligned words to hold
16 network bytes. Pass the complete record and its byte length to socket
calls that take a destination.

For address and option outputs, initialize the writable `i32` length slot
with the buffer capacity in bytes. Check the returned length before
reading the output. A returned address length greater than capacity
indicates truncation. For transfers, check the signed `i64` byte count
for errors and partial progress.

### Address lists

Initialize `%Addrinfo` hints to zero before choosing a family, socket type
and flags. Use `&AI_NUMERICHOST` and `&AI_NUMERICSERV` together for numeric
input. Check the return code from `@getaddrinfo` before using its output.
Zero indicates success. Pass other codes to `@gai_strerror` and copy the
borrowed message before another lookup or thread exit. For `&EAI_SYSTEM`,
save errno before another call.

Keep the list head while following `ai_next`. The address and optional
canonical name borrow storage from the list. Pass `ai_addr` and
`ai_addrlen` to `@getnameinfo` with `&NI_NUMERICHOST` and
`&NI_NUMERICSERV` for numeric output. Supply separate buffers and byte
capacities, using null and zero for an unwanted output. Release the list
once with `@freeaddrinfo` after the last use of its contents.

### Thread lifecycle

Import `%Pthread` from `<pthread.h>` for the handle slot. Pass its address,
null for default attributes, a `ptr(ptr (ptr))` worker and a live argument
to `@pthread_create`. Check the returned error number directly. Only zero
provides a thread handle. Use `@pthread_equal` to compare live handles.

Join a joinable worker exactly once or detach it. A successful join
synchronizes the worker's writes and optionally returns its pointer through
a writable slot. Keep the argument alive until the worker has finished.
A detached worker needs its own lifetime arrangement. Never return the
address of the worker's stack storage.

Darwin supplies pthreads through libSystem. On Linux use `-pthread` when
linking with Clang. Use null or native attributes because the glibc
attribute size varies by architecture.

### Reader-writer locks

Initialize a `%PthreadRwlock` at a stable address with
`@pthread_rwlock_init`. Use null for default attributes. If supplying
`%PthreadRwlockAttr`, initialize and destroy that object separately.
Check the returned error number before using an initialized object.

Pair every successful acquisition with `@pthread_rwlock_unlock` on the
same thread. A failed try-lock gives no ownership. Destroy the unlocked
object after all participants have finished. Never copy a live lock or
read its storage field.

### Dynamic loading

Import `@dlopen`, `@dlsym`, `@dlerror` and `@dlclose` from `<dlfcn.h>`.
On Linux place `-ldl` after the objects that reference the loader. Darwin
provides these functions through libSystem.

1. Pass a NUL-terminated library path and flags to `@dlopen`. Combine
   `&RTLD_NOW` with `&RTLD_LOCAL` for immediate binding and local visibility.
   A null result means the open failed.
2. Call `@dlerror()` to clear any earlier error. Pass the live handle and
   NUL-terminated symbol name to `@dlsym`, then call `@dlerror()` again.
   A non-null error message indicates failure. A symbol can have a null
   value even when lookup succeeds.
3. Treat the error message as borrowed read-only text. Copy it before
   another loader operation if you need to keep it. Use a symbol only
   with its known exported type and while the library is open.
4. Call `@dlclose` once for each successful open, including after a failed
   lookup. Check for a zero result. Closing a reference does not guarantee
   immediate unloading.

### Memory mapping

For a private anonymous mapping, pass null for the address, a nonzero
byte length, the desired protection bits, `&MAP_PRIVATE` combined with
`&MAP_ANONYMOUS`, descriptor -1 and offset zero. For a file mapping use
a page-aligned byte offset and a descriptor compatible with the access
mode. Avoid `&MAP_FIXED` unless replacing an existing range is intentional.

Check for `MAP_FAILED` before using the address. On all supported targets,
convert the returned pointer to `i64` and compare it with -1. A null check
alone misses this error. Keep the original address and length for
`@munmap`. After a successful unmap, stop using all pointers into the range.

Use the matching advice constants for each API. `@posix_madvise` takes
`&POSIX_MADV_*` and returns an error number directly. `@madvise` takes
`&MADV_*` and returns -1 on error with errno set. Native advice can
change the contents of a mapping.

### Semaphores

Import the operations from `<semaphore.h>` and the creation flags and
permission bits from `<fcntl.h>`. Link with `-pthread` on Linux.
`@sem_open` takes a name and flags. With `&O_CREAT`, also pass the
promoted mode and initial count as two `i32` arguments. Use `&O_EXCL`
when the name must be new.

Check the returned pointer before use. Darwin returns all bits set
(convert the pointer to `i64` and compare with `-1`). glibc returns
null. Unlink a name you own with `@sem_unlink`. Existing references stay
valid until closed with `@sem_close`. Use `@sem_post` to add a unit,
`@sem_wait` to wait for one, or `@sem_trywait` to avoid blocking.
These operations return zero on success and -1 on error with errno set.

On glibc, initialize caller-owned `%Semaphore` storage with `@sem_init`.
Pass zero for the sharing flag for use within a process. Keep the storage
at a stable address and call `@sem_destroy` after the last user has finished.
Use `@sem_getvalue` only for a snapshot. Darwin supports named handles only.

### Wide strings and conversion state

Store wide strings as NUL-terminated `i32` code units. `@wcslen` excludes the
terminator. Wide memory counts are in code units. The signedness of
`wchar_t` varies by target, so use the native comparison functions when
ordering wide characters. Search results and numeric end pointers borrow
the input. Keep it alive while using them. `@wcstok` modifies its input
and saves a cursor into the same buffer.

`@mbrtowc` consumes at most the given byte count. Check its `i64` result
before using the output. Zero indicates the terminator, -1 an encoding
error and -2 an incomplete character. A positive byte count indicates
one decoded character. For `@mbsrtowcs` the destination capacity counts wide
characters. For `@wcsrtombs` it counts bytes. Both take a writable cursor
pointing to read-only input. A complete conversion through the terminator
sets the cursor to null when writing output.

`%Mbstate` is opaque. Pass a compatible state supplied by native code or
null for the conversion function's internal state. Avoid sharing internal
state across concurrent or interleaved conversions. `@mbsinit(null)`
returns nonzero and does not inspect another function's internal state.
Import `&WEOF` from `<wctype.h>`.

### Directory streams

Close each successful `@opendir` or `@fdopendir` with `@closedir`. A successful
`@fdopendir` takes ownership of its descriptor. On failure the caller keeps it.
`@dirfd` borrows the descriptor. Leave closing and repositioning to the stream.

Clear errno before `@readdir` to distinguish a null result at end of directory
(errno still zero) from an error. Read the name at `&DirentNameOffset` and
the type byte at `&DirentTypeOffset`. Allow `&DT_UNKNOWN`. Treat the entry as
read-only and copy any data you need before reading again, repositioning or
closing. Never free the entry or assume that a full record is readable.

Pass a position from `@telldir` unchanged to `@seekdir` on the same stream.
Discard saved positions after `@rewinddir`.

### File timestamps

Import `@futimens` and `@utimensat` from `<sys/stat.h>` and `%Timespec` from
`<time.h>`. Pass null to set both times to the current time. For explicit
times pass the address of a `[2 x %Timespec]` array with access time first
and modification time second. Both calls borrow the pair for the duration
of the call. The standalone header uses `ptr(&const)`, so the caller must
check the element type and count.

Use `@futimens` with a file descriptor or `@utimensat` with a directory
descriptor, a relative path, the timestamp argument and flags. Zero flags
follow the final symlink. Both calls return zero on success.

### Installation and lookup

`make install` installs only `PREFIX/bin/xllc`. Set `DESTDIR` to prepend a staging directory to that path. The default `PREFIX` is `/usr/local`. Installation is opt-in. To stage a relocatable package without modifying the system, run the following from the checkout.

```sh
make install DESTDIR="$PWD/build/stage" PREFIX=/opt/xllc
build/stage/opt/xllc/bin/xllc inspect example.xlls
```

With `XLLC_BINDINGS_DIR` unset, a native compiler resolves angle imports from its embedded header inventory. Only requested catalogues are parsed. Repeated imports share the same source, while each directive keeps its own location. You can move the executable by itself. Older binding trees beside the executable are ignored. LLVM and system libraries are still required for the corresponding build steps.

An absolute `XLLC_BINDINGS_DIR` replaces the embedded provider entirely. A missing file produces `unreadable_source` with the attempted path. Empty or relative settings produce `missing_bindings_directory` at the first header request. Quoted paths resolve against the importing file independently of this setting. For a disk comparison, run `XLLC_BINDINGS_DIR="$PWD/bindings" build/xllc inspect example.xlls`.

An unknown builtin key produces `unknown_header`. When a header exists but a namespace reference requests a missing export, the diagnostic is `missing_import_export`. Explicit selections activate declarations even if unused. Namespace imports activate functions on use.

Run `make test TEST=native_embedded_bindings` for cache, activation, source ranges, reports and depfiles. Run `make test TEST=native_installed_bindings` to stage the executable and link a consumer outside the checkout with both embedded and explicit disk bindings. The test also checks invalid and incomplete overrides and runs the [local archive example](#registering-application-headers) through both registration methods.

Run `make test TEST=native_c_bindings` with a matched LLVM toolchain. The test compares reviewed symbols and signatures with the host C headers, checks declaration locations and links all active functions. The [host probe](../tests/native/c_bindings.xlls) exercises character imports, memory operations, errno and variadic conversions before printing `42`.

## Logical binding keys

A provider declares one ecosystem and one key on its first meaningful line.
For example, save this interface as `interface.xlls`.

```llvm
&binding web <web/dom>
declare void @dom_text(i32, ptr, i32)
```

A consumer can select it with `&import <web/dom> { @dom_text }` and
`-I interface.xlls`. A marked include also registers the key. Both stages
match the bytes inside the brackets exactly. The component separator is
`/`. Each component contains one or more ASCII letters, digits, underscores
or hyphens. C keys require a final `.h`. Web keys may include that suffix.
`web/dom`, `web/DOM` and `web/dom.h` are three distinct keys.

The ecosystem belongs to the provider. Two registered files claiming
the same key conflict even across ecosystems. No path normalization or
suffix inference applies to registered keys. Use quotes to import a
relative source path. The web marker supplies declarations only.
The consumer still supplies the implementation and target toolchain.

## Registering application headers

With a native compiler, you can add a header or replace one installed header without maintaining a copy of the full inventory. The following project uses two functions from a local library and `CHAR_BIT` from the embedded `<limits.h>`. Start in an empty project directory with `xllc`, Clang and `llvm-ar` on your path and `XLLC_BINDINGS_DIR` unset.

Save the first interface as `acme`. Its first non-comment, nonblank line declares the identity. Use one unconditional `&binding c <key.h>` per C interface. The filename is independent of the key.

```llvm
&binding c <funky.h>
declare i32 @funky(i32)
```

Save the second interface as `output.xlls`. This replaces **all** of `<stdio.h>` for this compilation.

```llvm
&binding c <stdio.h>
declare i32 @finish(i32)
```

Save the consumer as `main.xlls`. An active marked include registers its header across the module. Each file that uses a name still selects it with an import.

```llvm
&include "acme"
&include "output.xlls"
&import <funky.h> { @funky }
&import <stdio.h> { @finish }
&import <limits.h> { &CHAR_BIT }

define i32 @main() {
    %value = @funky(&CHAR_BIT)
    %code = @finish(%value)
    &ret %code
}
```

Includes resolve relative to the including file. The compiler discovers registrations through active includes before resolving angle imports, so an import may precede the include. A marked include registers the interface without inserting its body. Ordinary includes and quoted imports retain their existing behavior.

### Build and inspect the consumer

Create the implementation and pass the archive explicitly at link time. A successful run exits with status 42.

```sh
printf '%s\n' 'int funky(int x) { return x * 5; }' 'int finish(int x) { return x + 2; }' > local.c
clang -c local.c -o local.o
llvm-ar rcs liblocal.a local.o
xllc inspect main.xlls --json
xllc build main.xlls --link-input liblocal.a -o app
./app
echo "$?"
```

In the module JSON, follow each import’s `provider_source` index into `sources`. Expect the canonical paths of `acme` and `output.xlls`, followed by `builtin/limits.xlls` for the third import.

To supply interfaces at build time, **remove the two include lines** and keep the imports. Repeat `-I PATH` or `-IPATH` for individual files or directories. Relative paths start in the invocation directory. Each explicitly named file must be readable and marked even when unused, regardless of its extension.

For a tree of application headers, run `xllc inspect --bindings -I vendor --json` and pass the same `-I vendor` to the build. Discovery descends into visible directories and considers regular `.xlls` files, including file symlinks. It skips nested directory links, special entries and unmarked helpers. An explicit directory link is followed. Overlapping trees share registrations. An invalid initial marker or a broken candidate link fails discovery even when the key is unused.

The compiler scans the initial marker and reads the full file on demand. A changed key or ecosystem produces `changed_binding`. Keep the marker stable during compilation and retry.

```sh
xllc inspect main.xlls -I acme -Ioutput.xlls --json
xllc inspect --bindings -I acme -Ioutput.xlls --json
xllc inspect --bindings stdio.h -Ioutput.xlls --source
xllc build main.xlls -I acme -Ioutput.xlls --link-input liblocal.a -o app
```

Standalone inspection sees explicit files, discovered trees and the base provider. In this example both user keys have `registration` set to `cli`. Only `stdio.h` has `shadows_base` set to true. Use `--source` to retrieve the exact bytes for a diagnostic range. Use module inspection for headers registered through includes.

### Track changes with Make

For the flag-based version, put this rule in `Makefile` alongside the archive. Keep the registration list as a prerequisite so Make can run the first build. Changes to the list itself also require a rebuild, so the rule depends on the Makefile.

```make
bindings := acme output.xlls

app: main.xlls $(bindings) liblocal.a Makefile
	xllc build main.xlls $(addprefix -I,$(bindings)) --link-input liblocal.a --depfile app.d -o $@

-include app.d
```

The generated depfile records visited directories, every candidate file including unmarked helpers, explicit files and active includes. For the source version, restore the includes and remove the `bindings` variable and its two uses. Keep the archive as a link input and prerequisite.

### Resolve registration errors

- For `duplicate_binding`, compare both reported sites. Repeated flags, aliases and active includes of the same canonical file share one registration. The diagnostic points to both conflicting markers. If two different files claim one key, keep one provider or give one a distinct key and update its imports. Changing flag order cannot resolve a conflict.
- For `missing_import_export`, check the selected file. In this example, importing `@puts` from `<stdio.h>` fails. Remove the replacement to restore the base header or supply the required declarations in the replacement. There is no fallback for missing names.
- For `missing_bindings_directory`, unset `XLLC_BINDINGS_DIR` to use the embedded base or set an absolute directory for the entire base. The first header request validates the setting even when a registration wins.

## Maintaining the header inventory

Start every `.xlls` file under `bindings/` with one unconditional binding declaration after the license and any blank lines. For example, `bindings/sys/wait.xlls` declares `&binding c <sys/wait.h>` before any host guards. The [inventory generator](../tools/generate_bindings.py) sorts by declared key and keeps this line in the compacted source. The compiler consumes the line during source collection.

Match the key to the relative path, including case, with `.h` replacing `.xlls`. Update both on rename. Bootstrap and disk imports use that path. Duplicate keys and keys differing only in ASCII case are rejected. External disk overrides can still supply unmarked files.

Run `make test TEST=binding_inventory` to check both host selections and `make test TEST=native_header_inventory` to compare the generated sources with the embedded bytes. Check active omission reasons in `build/bindings.skips`.

## Testing disk catalogues

For a disk override the [internal loader](../src/catalogue/catalogue.xlls) replaces the final `.h` with `.xlls` beneath the selected directory. For example, `<sys/wait.h>` loads `sys/wait.xlls`. Each slash-separated stem component must contain one or more ASCII letters, digits, underscores or hyphens. The [maintained header inventory](../tools/bindings.py) rejects case-insensitive collisions. Quoted paths resolve relative to the requesting source.

Imports share the ordinary source graph, parser and resolver. Each provider exposes the public names of its own include closure. The standalone loader probe uses an isolated snapshot to test caching without changing an already frozen module.

Run `make test TEST=native_catalogue` to build the [loader probe](../tests/native/catalogue.xlls) with both compilers. It exercises plain external LLVM declarations, including variadic functions, and applies `&export` mappings after collection. The probe calls the loader directly.

## Inspecting imports

Native `inspect` validates imports and qualified names after collecting the entire module. For example, save this source as `example.xlls` and run the command below from the repository root.

```llvm
@release = internal constant ptr libc::@free
&import <stdlib.h> as libc
```

```sh
build/xllc inspect example.xlls
```

Quoted paths resolve relative to the file containing the import and need no environment setting. Each physical file supplies its own registrations. Several imports can contribute to one namespace when overlapping exports agree on the physical function and signature.

Inspection lists each selected physical function alongside ordinary declarations. A compatible explicit declaration or external definition supplies the function directly. Expansion appends missing declarations in first-use order and preserves the original LLVM spelling. Unused exports reserve no module names. Use qualified names only as operands. A global callback such as `@release` above selects its target just like a call.

Use `make test TEST=native_imports` to check lookup and visibility. Run `make test TEST=native_import_calls` to execute the [host example](../tests/native/import_calls.xlls) and check ABI conflicts and diagnostic locations. Use explicit native LLVM calls for variadic functions. Run `make test TEST=native_catalogue_link` to exercise archive ordering and executable publication.

## Using a library

A library can ship the following files together. The consumer can also maintain the binding alongside a third-party library.

```text
project/
  src/main.xlls
  vendor/foo/foo.xlls
  vendor/foo/generated/foo.ll
  vendor/foo/lib/libfoo.a
```

```llvm
; vendor/foo/generated/foo.ll — ordinary LLVM, independently assemblable
declare ptr @foo_create()
declare void @foo_destroy(ptr)
declare i32 @foo_process(ptr, ptr)
declare i32 @foo_version()
```

```llvm
; vendor/foo/foo.xlls — XLLC interface over the unchanged declarations
&include "generated/foo.ll"

&export @foo_create as @create
&export @foo_destroy as @destroy
&export @foo_process as @process
```

```llvm
; src/main.xlls — process one message and release the context
&import "../vendor/foo/foo.xlls" as foo

; Return an error if the library cannot create a context.
define i32 @main() {
    ~ctx: ptr = foo::@create()
    ; Avoid calling the processor with a null context.
    &if icmp eq ptr ~ctx, null {
        &ret 1
    }
    ~result: i32 = foo::@process(~ctx, &z"hello")
    foo::@destroy(~ctx)
    &ret ~result
}
```

From the project directory, select the archive directly or ask the host linker to search for the library. Either command requires an ABI-compatible implementation.

```sh
xllc build src/main.xlls --link-input vendor/foo/lib/libfoo.a -o main
xllc build src/main.xlls -Lvendor/foo/lib -lfoo -o main
```

A catalogue can also contain declarations inline. An imported source can mix prototypes, definitions, types, constants and imports. `&include` composes ordinary source, and `&embed` incorporates bytes.

## Names and exports

Write the file-local namespace before the complete LLVM global, as in `libc::@malloc`. Keep both colons adjacent to the names. The namespace starts with an ASCII letter or underscore and continues with letters, digits or underscores. The suffix retains its sigil and can also name a type, constant or enum member. Qualified references resolve to the original physical declaration or literal value. Declare new names without a namespace.

```llvm
; All three imports contribute to one namespace in this file.
&import <stdlib.h> as libc
&import <string.h> as libc
&import <stdio.h> as libc

; The function address is a use even without a direct call.
@release_callback = internal constant ptr libc::@free

; Only malloc and free are required by this example.
define ptr @allocate(i64 %bytes) {
    &ret libc::@malloc(%bytes)
}
```

Use standalone module-scope directives. Angle brackets select a registered binding or a shipped header by key. Quoted paths select a user catalogue relative to the importing source. Apply the existing include path rules to file requests, including nested includes relative to their own containing file. No C header search, macro expansion or host header parsing. Providers may contain ordinary XLLC source. An `&export @physical as @local` directive replaces a public name in the provider interface and preserves its LLVM spelling. Private and internal names cannot be exported. A nested import never contributes to that public interface.

Every eligible declaration is exposed under its physical name by default. `&export @physical as @local` replaces only that entry. It refers to the declaration's original name regardless of order. Other declarations retain their default names. In the example `foo::@create` refers to `@foo_create`, `foo::@foo_version` remains available, and `foo::@foo_create` is unavailable. Diagnose unknown mapping targets, contradictory mappings and collisions with default names. Do not generate wrappers, LLVM aliases, renamed definitions or symbol mangling. Namespace imports require qualified lookup.

Native discovery also records explicit selections and empty registrations for either provider spelling. Each entry is one sigil-bearing name. Separate entries with commas, optionally ending with a trailing comma. Lists can span lines and contain comments. Select enum members individually. Wildcards, per-entry aliases and nested namespaces are invalid.

```llvm
&import <stdlib.h> { @malloc, @free }
&import "helpers.xlls" {}
```

These forms load the provider and appear in the [inspection inventory](tooling.md#import-inventory). An explicit selection binds the exact exposed name in that physical file and activates its external declaration even without a use. A mapped name works in shorthand calls, native calls and address operands. Duplicate selections require the same physical function and exact source signature. Use separate namespaces for distinct pointer annotations. Empty braces grant no names. Every retained definition and initializer still participates and can activate an external declaration it uses. Qualified types such as `lexer::%Token`, constants such as `lexer::&Size` and individual members such as `lexer::&Code::One` resolve in the registering file.

A namespace belongs to the physical source containing the directive and is visible throughout that file, including before the directive. It never leaks to the including file, included files or siblings. Repeating an identical registration is harmless. Several catalogues may contribute to a namespace. A second source can import stdlib.h as `mem`, use `mem::@free` and share the same declaration as `libc::@free`. A source may bind the same catalogue under several names. Preserve ordinary module-wide visibility for explicit LLVM declarations and definitions.

## Discovery and lowering

1. Share [immutable inputs](inputs.md) and canonical file resolution. After selecting the target-specific header path or resolving a quoted path from the requester, use the canonical source ID as the catalogue root. Both spellings share one interface when they resolve to the same file. Each registration retains its own directive, spelling and local namespace. Distinct roots keep separate declaration and export tables even when they include the same fragment. Visit a shared file once and reuse its declarations across all applicable public interfaces. Retain the physical origin of each declaration, including those from nested fragments.
2. Collect source-local registrations as ordered rows containing source ID, namespace or explicit selections, provider ID and directive span. Linear search suffices initially. During pass 1 retain spans of qualified references in headers, bodies and global operands. Resolve after collecting registrations and explicit declarations. Preserve the shallow inspection scan. Skip comments, strings and quoted identifiers. `@libc.free` and `@"libc::free"` remain ordinary LLVM names.
3. Look up the exposed name only among that source's registered providers. Reject unknown namespaces, missing exports and ambiguous physical targets at the use, with related sites and a suggested import or rename. When several providers expose the same name for one compatible physical symbol, retain every matching registration in local import order. Validate the entire match set before activating any provider for this use. Distinct namespaces can expose different physical functions with the same short name.
4. Register definitions before activating external declarations by physical symbol. Reuse an existing compatible declaration, or create one external declaration in deterministic first-use order. Preserve the original ABI and authored attributes. Compare lowered result, parameters, variadic flag, calling convention and ABI-relevant attributes. Reject uncertain compatibility, conflicting managed contracts, incompatible declarations and occupied names including unrelated internal definitions or globals. Report both origins. The conflict data also identifies the activating operand or selection through `activation_path`, `activation_start` and `activation_end`. An inactive external never reserves a module name.
5. Independent namespaces may supply different pointer annotations on plain fixed-arity external declarations with identical lowered scalar and pointer types. Keep exact source matching for a shared namespace and for definitions. Pass 2 lowers the selected physical header once and uses each provider’s source signature for shorthand calls. In native operands replace only the qualified identifier through the mapped edit stack. A function pointer, callback argument, comparison, global initializer or native variadic call selects the same underlying symbol. Preserve native call arguments and attributes. A retained provider operand can activate an external in its include closure. Leave indirect calls and C variadic promotions to explicit LLVM.

```llvm
; Representative operands within a function that imports libc.
~release: ptr = libc::@free
call void @register_cleanup(ptr libc::@free)
%same = icmp eq ptr %callback, libc::@free
call i32 (ptr, ...) libc::@printf(ptr &z"%d\0A", i32 42)
```

## Linking and provenance

The build supplies the implementation. Remove legacy `&link` and `&link file` directives, including those in nested fragments. Pass [link arguments](driver.md#output-and-tool-selection) explicitly when building an executable. Moving an archive requires changing only the build command. Relative link paths start at the command working directory.

Repeated imports, shared declarations and callback addresses have no effect on the link command. Put each archive after the objects that reference it. Repeat libraries where the host linker requires another search. Inspection, checking and non-executable builds need no implementation archive.

Successful inspection includes an [ordered import inventory](tooling.md#import-inventory). Each registration shows how many exports are available and which names the source actually uses. Follow the binding locations to the first qualified reference, original LLVM declaration, explicit mapping and selected module declaration. A provider with no selected names still has a registration. Run `make test TEST=native_inspect_imports` to check text and JSON navigation.

For example, the following fields summarize the allocator registration when a callback takes the address of `free` before a call to `malloc`. The full row also includes the current export count, source ranges, the provider source and individual bindings.

```json
{"source":0,"namespace":"libc","header":"stdlib.h","symbols":["free","malloc"]}
```

[Reports and depfiles](inputs.md#reports-and-make) record every on-disk catalogue and included fragment read, even when unused. Embedded headers have stable `builtin/` paths in reports and no consumer Make prerequisites. [Command reports](driver.md#version-2-command-reports) list explicit object and archive dependencies in `link_inputs` and retain the actual link invocation. Run `make test TEST=native_catalogue_report` to compare source inventories and Make dependencies.

## Packaging comparison

**Original C5 recommendation.** The pilot retained the disk provider. It already handles guarded includes and preserves paths for tools. The embedded prototype removes one deployment file and saves about 52–64 microseconds per fresh lookup in this experiment. A catalogue is already cached within a compilation. These measurements do not establish an end-to-end compiler speedup. Revisit bundling if shipping a separate bindings directory proves costly, after defining versioning, virtual include resolution and diagnostic source access for each supported target.

### What the probes compare

The [disk fixture](../tests/native/provider_disk.xlls) calls `@catalogues.load` for `stdlib.h`. The [embedded fixture](../tests/native/provider_embedded.xlls) borrows the same [leaf](../bindings/stdlib.xlls) as a single indexed source. An explicit directory still selects disk in the bundled executable. Both paths use `@catalogue.collect` and `@catalogue.find`. The [shared probe](../tests/native/provider_probe.xlls) reports fixture version `v1`, host ABI (`darwin64` or `linux64`) and any consumer file path, then prints the chosen source span. The test compares each selection byte for byte against `declare ptr @malloc(i64)` and `declare void @free(ptr)`.

| Property | Disk | Embedded prototype |
|---|---|---|
| Targets | 64-bit Darwin and Linux, including the guarded scanner fixtures | Same stdlib declarations only. No nested includes, target selection inside the payload or cross-compilation |
| Build and bootstrap | Ordinary source includes suffice for the loader. The leaf is absent from the probe build dependencies | The native compiler reads the leaf through `&embed`. Its build report lists the asset and its depfile tracks edits |
| Deployment and consumer inputs | Install the bindings directory. Consumers read and track the canonical leaf, so an edit takes effect on the next invocation | The probe works after deletion of the leaf and adds no consumer file. Updating it requires rebuilding and redistributing the binary |
| Diagnostics | A missing file fails lookup. The parser names the physical file | The parser names `builtin/v1/stdlib.xlls`. A malformed export produces the same `unknown_export` at line 2, column 9 after rebuilding |

The source-only bootstrap continues to build the compiler with Python before the native test builds either probe. The prototype adds no Python syntax, previous binary requirement or live compiler option. A future bundled provider should carry its version and target in consumer reports and keep the original asset dependencies on the compiler build.

### Measurements

Run `XLLC_PROVIDER_BENCH=1 make test TEST=native_provider` with a matched LLVM toolchain. The ordinary test omits timings. These historical samples used the original 246-byte allocator leaf before adding `@exit`. They used macOS arm64, Python 3.14.2 and Clang `-O2` on native bitcode. Each number is the median of 11 timed batches after one warm-up batch, divided by 1,000 fresh contexts per batch. Each context loads, indexes, parses, selects `@malloc` and frees its state. Each batch includes one process launch and one output. Disk reads use a warm filesystem cache.

| LLVM | Disk executable | With bundle | Disk per load | Bundle per load |
|---|---:|---:|---:|---:|
| 16.0.6 | 101,256 B | 101,288 B | 58.95 µs | 6.66 µs |
| 22.1.8 | 101,224 B | 101,288 B | 69.72 µs | 6.03 µs |

Both executables retain the disk loader. The 32 B and 64 B increases reflect final linked file sizes, including alignment and optimizer effects. They do not predict growth for a full catalogue set. The test places the disk leaf in a temporary directory with spaces and uses an absolute path. Filesystem layout, cache state and process startup affect the timings.

## Original pilot boundaries

The [adoption plan](bindings-plan.md) supersedes these initial restrictions in stages.

The pilot used ordinary includes. The compiler now uses explicit brace imports from the maintained headers. The [bootstrap](bootstrap.md) resolves these through the same explicit `BINDINGS_DIR` selection as both native translations. A previous compiler binary is unnecessary.

Defer external globals, qualified type and constant imports, layout-sensitive records, implementation-module exports and automatic renaming of local definitions. A later separate Clang-based generator could translate vendor headers into reviewable .ll declarations plus .xlls mappings for a chosen target, include path and defines. Check ABI lowering and unsupported macros, inline functions and layouts explicitly. Use a C wrapper when necessary. Generating bindings and parsing arbitrary C headers are outside the initial compiler track.
