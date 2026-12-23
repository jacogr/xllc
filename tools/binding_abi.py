# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Reviewed C11 inventories and simple LLVM ABI checks shared by tests and the audit."""

from pathlib import Path
import re
import runpy
import sys


BOOTSTRAP = runpy.run_path(str(Path(__file__).resolve().parents[1] / "bootstrap/xllc.py"))
# C11 7.4 addresses only. Exclude macro expansions, wide characters and locale extensions.
CHARACTERS = """isalnum isalpha isblank iscntrl isdigit isgraph islower isprint
	ispunct isspace isupper isxdigit tolower toupper""".split()

# C11 7.30 also exposes named character classes and transformations.
WIDE_CHARACTERS = """iswalnum iswalpha iswblank iswcntrl iswdigit iswgraph iswlower iswprint
	iswpunct iswspace iswupper iswxdigit towlower towupper wctype iswctype wctrans towctrans""".split()

# Shared error names from Darwin and both glibc header probes. Clang supplies the values.
ERROR_NUMBERS = """E2BIG EACCES EADDRINUSE EADDRNOTAVAIL EAFNOSUPPORT EAGAIN EALREADY EBADF EBADMSG EBUSY ECANCELED ECHILD
	ECONNABORTED ECONNREFUSED ECONNRESET EDEADLK EDESTADDRREQ EDOM EDQUOT EEXIST EFAULT EFBIG EHOSTDOWN
	EHOSTUNREACH EIDRM EILSEQ EINPROGRESS EINTR EINVAL EIO EISCONN EISDIR ELOOP EMFILE EMLINK EMSGSIZE
	EMULTIHOP ENAMETOOLONG ENETDOWN ENETRESET ENETUNREACH ENFILE ENOBUFS ENODATA ENODEV ENOENT ENOEXEC
	ENOLCK ENOLINK ENOMEM ENOMSG ENOPROTOOPT ENOSPC ENOSR ENOSTR ENOSYS ENOTBLK ENOTCONN ENOTDIR ENOTEMPTY
	ENOTRECOVERABLE ENOTSOCK ENOTSUP ENOTTY ENXIO EOPNOTSUPP EOVERFLOW EOWNERDEAD EPERM EPFNOSUPPORT EPIPE
	EPROTO EPROTONOSUPPORT EPROTOTYPE ERANGE EREMOTE EROFS ESHUTDOWN ESOCKTNOSUPPORT ESPIPE ESRCH ESTALE
	ETIME ETIMEDOUT ETOOMANYREFS ETXTBSY EUSERS EWOULDBLOCK EXDEV""".split()

# C11 gives float and double the same families of limits at different precisions.
FLOAT_VALUES = {ctype: [prefix + suffix for suffix in ("MAX", "MIN", "TRUE_MIN", "EPSILON")]
	for ctype, prefix in (("float", "FLT_"), ("double", "DBL_"))}
FLOAT_INTEGERS = ["FLT_RADIX", "FLT_EVAL_METHOD"]
FLOAT_INTEGERS.extend(prefix + suffix for prefix in ("FLT_", "DBL_", "LDBL_")
	for suffix in ("MIN_EXP", "MAX_EXP", "MIN_10_EXP", "MAX_10_EXP", "HAS_SUBNORM"))
FLOAT_INTEGERS.extend(prefix + suffix for prefix in ("FLT_", "DBL_")
	for suffix in ("MANT_DIG", "DIG", "DECIMAL_DIG"))

# POSIX flags shared by both OS selections. The values come from the host header.
FCNTL_FLAGS = """F_DUPFD F_GETFD F_SETFD F_GETFL F_SETFL FD_CLOEXEC F_DUPFD_CLOEXEC
	O_RDONLY O_WRONLY O_RDWR O_ACCMODE O_APPEND O_CLOEXEC O_CREAT O_DSYNC O_EXCL
	O_NOCTTY O_NONBLOCK O_SYNC O_TRUNC
	S_IRUSR S_IWUSR S_IXUSR S_IRWXU S_IRGRP S_IWGRP S_IXGRP S_IRWXG
	S_IROTH S_IWOTH S_IXOTH S_IRWXO""".split()


def fcntl_omissions(host):
	"""Separate architecture-specific flags and the Darwin-only descriptor path command."""
	return {"O_DIRECTORY", "O_NOFOLLOW"} | ({"F_GETPATH"} if host == "linux" else set())


# C11 promotes the narrow limits to int. Preserve distinct LP64 types at equal widths.
INTEGER_CONSTANTS = {
	"dlfcn.h": {("int", 32): "RTLD_LAZY RTLD_NOW RTLD_LOCAL RTLD_GLOBAL RTLD_NOLOAD RTLD_NODELETE".split()},
	"sys/mman.h": {("int", 32): """PROT_NONE PROT_READ PROT_WRITE PROT_EXEC MAP_SHARED MAP_PRIVATE
		MAP_FIXED MAP_ANONYMOUS MS_ASYNC MS_INVALIDATE MS_SYNC MADV_NORMAL MADV_RANDOM MADV_SEQUENTIAL
		MADV_WILLNEED MADV_DONTNEED POSIX_MADV_NORMAL POSIX_MADV_RANDOM POSIX_MADV_SEQUENTIAL
		POSIX_MADV_WILLNEED POSIX_MADV_DONTNEED""".split()},
	"netdb.h": {("int", 32): """AI_PASSIVE AI_CANONNAME AI_NUMERICHOST AI_NUMERICSERV AI_ADDRCONFIG
		AI_V4MAPPED AI_ALL NI_NUMERICHOST NI_NUMERICSERV NI_NAMEREQD NI_DGRAM NI_NOFQDN EAI_AGAIN
		EAI_BADFLAGS EAI_FAIL EAI_FAMILY EAI_MEMORY EAI_NONAME EAI_SERVICE EAI_SOCKTYPE EAI_SYSTEM EAI_OVERFLOW""".split()},
	"arpa/inet.h": {("int", 32): ["INET_ADDRSTRLEN", "INET6_ADDRSTRLEN"]},
	"sys/socket.h": {("int", 32): """AF_INET AF_INET6 AF_UNIX AF_UNSPEC SOCK_STREAM SOCK_DGRAM
		SHUT_RD SHUT_WR SHUT_RDWR MSG_PEEK SOL_SOCKET SO_TYPE SO_ERROR SO_REUSEADDR""".split()},
	"netinet/in.h": {("int", 32): ["IPPROTO_TCP", "IPPROTO_UDP"]},
	"signal.h": {("int", 32): """SIGHUP SIGINT SIGQUIT SIGILL SIGTRAP SIGABRT SIGFPE SIGKILL SIGSEGV
		SIGPIPE SIGALRM SIGTERM SIGTTIN SIGTTOU SIGBUS SIGSTOP SIGTSTP SIGCONT SIGCHLD SIGUSR1 SIGUSR2""".split()},
	"locale.h": {("int", 32): "LC_ALL LC_COLLATE LC_CTYPE LC_MONETARY LC_NUMERIC LC_TIME".split()},
	"sys/wait.h": {("int", 32): ["WNOHANG", "WUNTRACED", "WCONTINUED"]},
	"dirent.h": {
		("int", 32): "DT_UNKNOWN DT_DIR DT_REG DT_LNK".split(),
		("size_t", 64): ["DirentTypeOffset", "DirentNameOffset"],
	},
	"sys/time.h": {("int", 32): ["ITIMER_REAL", "ITIMER_VIRTUAL", "ITIMER_PROF"]},
	"time.h": {
		("int", 32): "CLOCK_REALTIME CLOCK_MONOTONIC CLOCK_PROCESS_CPUTIME_ID CLOCK_THREAD_CPUTIME_ID TIME_UTC".split(),
		("clock_t", 64): ["CLOCKS_PER_SEC"],
	},
	"errno.h": {("int", 32): ERROR_NUMBERS},
	"float.h": {("int", 32): FLOAT_INTEGERS},
	"limits.h": {
		("int", 32): "CHAR_BIT MB_LEN_MAX SCHAR_MIN SCHAR_MAX UCHAR_MAX SHRT_MIN SHRT_MAX USHRT_MAX INT_MIN INT_MAX".split(),
		("unsigned int", 32): ["UINT_MAX"],
		("long", 64): ["LONG_MIN", "LONG_MAX"],
		("unsigned long", 64): ["ULONG_MAX"],
		("long long", 64): ["LLONG_MIN", "LLONG_MAX"],
		("unsigned long long", 64): ["ULLONG_MAX"],
	},
}

# Keep the S6 comparator sample separate from shipped conversions.
CALLBACKS = ["qsort", "bsearch"]

# These conversions can store a borrowed pointer into the input.
END_POINTERS = {
	"stdlib.h": ["strtol", "strtoll", "strtoul", "strtoull", "strtod", "strtof"],
	"inttypes.h": ["strtoimax", "strtoumax"],
}

# Keep the original S6 stream sample independent of formatted I/O.
STREAMS = "fopen fread fwrite ferror fclose tmpfile fseek fflush fgetc fputc feof clearerr ftell rewind fgets fputs".split()

# C11 scalar functions pair a double entry point with its float suffix.
MATH = """sqrt fabs floor ceil sin cos exp log pow hypot
	acos asin atan atan2 tan acosh asinh atanh cosh sinh tanh
	exp2 expm1 log10 log1p log2 logb ilogb ldexp scalbn scalbln
	cbrt erf erfc tgamma lgamma nearbyint rint lrint llrint round lround llround trunc
	fmod remainder copysign nextafter fdim fmax fmin fma frexp modf remquo nan""".split()

# C11 classification and comparison macros do not provide a fixed scalar prototype.
MATH_MACROS = """fpclassify isfinite isinf isnan isnormal signbit
	isgreater isgreaterequal isless islessequal islessgreater isunordered""".split()

# The byte-order operations are function-like macros on Darwin.
BYTE_ORDER = ["htonl", "htons", "ntohl", "ntohs"]
LEGACY_INET = ["inet_addr", "inet_ntoa"]

# C11 7.29 wide string, numeric, memory and conversion functions.
WIDE_STRINGS = """wcscpy wcsncpy wcscat wcsncat wcscmp wcscoll wcsncmp wcsxfrm
	wcschr wcscspn wcspbrk wcsrchr wcsspn wcsstr wcstok wcslen
	wmemchr wmemcmp wmemcpy wmemmove wmemset""".split()
WIDE_NUMBERS = "wcstod wcstof wcstol wcstoll wcstoul wcstoull".split()
WIDE_CONVERSIONS = "btowc wctob mbsinit mbrlen mbrtowc wcrtomb mbsrtowcs wcsrtombs".split()
WIDE_MACROS = ["WCHAR_MIN", "WCHAR_MAX", "WEOF"]
WIDE_DEFERRED = """wcstold wcsftime fwide fwprintf fwscanf swprintf swscanf vfwprintf vfwscanf
	vswprintf vswscanf vwprintf vwscanf wprintf wscanf fgetwc fgetws fputwc fputws
	getwc getwchar putwc putwchar ungetwc""".split()

# These operations require architecture-specific layouts or fixed mode_t attributes.
STAT_DEFERRED = """stat lstat fstat fstatat chmod fchmod fchmodat mkdir mkdirat
	mkfifo mkfifoat mknod mknodat umask""".split()

# Defer narrow fixed arguments and configuration requiring flags or additional records.
SPAWN_DEFERRED = ["posix_spawn_file_actions_addopen"] + [
	"posix_spawnattr_" + op + field for op in ("get", "set")
	for field in ("flags", "sigmask", "sigdefault", "pgroup")]

# Disposition sentinels have pointer values and cannot be called as handlers.
SIGNAL_SENTINELS = ["SIG_DFL", "SIG_IGN", "SIG_ERR"]

# These function-like macros compute status values and have no address to import.
WAIT_MACROS = "WIFEXITED WEXITSTATUS WIFSIGNALED WTERMSIG WIFSTOPPED WSTOPSIG WIFCONTINUED".split()

# Darwin declares these deprecated functions without providing usable operations.
UNNAMED_SEMAPHORES = ["sem_init", "sem_destroy", "sem_getvalue"]

# Group the lock contracts separately from operations that need a native mutex.
RWLOCK = """pthread_rwlock_init pthread_rwlock_destroy pthread_rwlock_rdlock pthread_rwlock_wrlock
	pthread_rwlock_tryrdlock pthread_rwlock_trywrlock pthread_rwlock_unlock""".split()
SYNC_DEFERRED = """pthread_mutex_init pthread_mutex_destroy pthread_mutex_lock pthread_mutex_trylock
	pthread_mutex_unlock pthread_cond_init pthread_cond_destroy pthread_cond_signal pthread_cond_broadcast
	pthread_cond_wait pthread_cond_timedwait""".split()

# Protect the shipped subset independently of the files under review. Other
# reviewed names can be added without changing the runner or its tests.
REQUIRED = {
	"dlfcn.h": ["dlopen", "dlsym", "dlerror", "dlclose"],
	"sys/mman.h": "mmap munmap mprotect msync mlock munlock madvise posix_madvise".split(),
	"semaphore.h": "sem_open sem_close sem_unlink sem_post sem_wait sem_trywait".split(),
	"pthread.h": RWLOCK + """pthread_create pthread_join pthread_detach pthread_equal pthread_self
		pthread_rwlockattr_init pthread_rwlockattr_destroy""".split(),
	"netdb.h": ["getaddrinfo", "freeaddrinfo", "getnameinfo", "gai_strerror"],
	"sys/socket.h": """socket socketpair bind listen accept connect shutdown sockatmark getsockname
		getpeername getsockopt setsockopt send recv sendto recvfrom""".split(),
	"arpa/inet.h": ["inet_pton", "inet_ntop"],
	"wchar.h": WIDE_STRINGS + WIDE_NUMBERS + WIDE_CONVERSIONS,
	"locale.h": ["setlocale", "localeconv"],
	"sys/time.h": ["gettimeofday", "getitimer", "setitimer", "utimes"],
	"sys/stat.h": ["futimens", "utimensat"],
	"time.h": """clock clock_gettime clock_getres timespec_get time difftime
		gmtime localtime gmtime_r localtime_r mktime strftime""".split(),
	"dirent.h": "opendir fdopendir dirfd readdir rewinddir telldir seekdir closedir".split(),
	"fcntl.h": ["open", "fcntl"],
	"spawn.h": """posix_spawn posix_spawnp posix_spawnattr_init posix_spawnattr_destroy
		posix_spawn_file_actions_init posix_spawn_file_actions_destroy
		posix_spawn_file_actions_addclose posix_spawn_file_actions_adddup2""".split(),
	"signal.h": ["raise", "kill", "signal"],
	"sys/wait.h": ["wait", "waitpid"],
	"unistd.h": "read write dup dup2 close fsync lseek fork execvp getpid getppid".split(),
	"math.h": [name + suffix for name in MATH for suffix in ("", "f")],
	"stdlib.h": ["aligned_alloc", "atof", "atoi", "atol", "atoll"] + END_POINTERS["stdlib.h"],
	"inttypes.h": END_POINTERS["inttypes.h"],
	"ctype.h": CHARACTERS,
	"wctype.h": WIDE_CHARACTERS,
	"string.h": """memchr memcmp memcpy memmove memset strcat strchr strcmp strcoll strcpy strcspn
		strerror strlen strncat strncmp strncpy strpbrk strrchr strspn strstr strtok strxfrm""".split(),
	"strings.h": "bcmp bcopy bzero ffs index rindex strcasecmp strncasecmp".split(),
	"stdio.h": STREAMS + ["fprintf", "snprintf", "scanf", "fscanf"],
}
# ISO C11 7.24 excludes optional Annex K. Streams cover a sample of 7.21.
PILOTS = {
	"dlfcn.h": REQUIRED["dlfcn.h"],
	"sys/mman.h": REQUIRED["sys/mman.h"] + ["shm_open", "shm_unlink"],
	"mach/mach_time.h": """mach_absolute_time mach_timebase_info mach_wait_until mach_approximate_time
		mach_continuous_time mach_continuous_approximate_time""".split(),
	"semaphore.h": REQUIRED["semaphore.h"] + UNNAMED_SEMAPHORES,
	"pthread.h": REQUIRED["pthread.h"] + SYNC_DEFERRED + ["pthread_attr_init", "pthread_attr_destroy", "pthread_exit", "pthread_cancel"],
	"netdb.h": REQUIRED["netdb.h"] + ["gethostbyname", "gethostbyaddr"],
	"sys/socket.h": REQUIRED["sys/socket.h"] + ["sendmsg", "recvmsg"],
	"arpa/inet.h": REQUIRED["arpa/inet.h"] + LEGACY_INET,
	"wchar.h": REQUIRED["wchar.h"] + WIDE_DEFERRED,
	"locale.h": REQUIRED["locale.h"],
	"sys/stat.h": REQUIRED["sys/stat.h"] + STAT_DEFERRED,
	"dirent.h": REQUIRED["dirent.h"] + ["readdir_r", "scandir", "alphasort"],
	"sys/time.h": REQUIRED["sys/time.h"],
	"time.h": REQUIRED["time.h"],
	"fcntl.h": REQUIRED["fcntl.h"],
	"spawn.h": REQUIRED["spawn.h"],
	"signal.h": REQUIRED["signal.h"],
	"sys/wait.h": REQUIRED["sys/wait.h"],
	"unistd.h": REQUIRED["unistd.h"],
	"math.h": REQUIRED["math.h"],
	"inttypes.h": REQUIRED["inttypes.h"],
	"ctype.h": CHARACTERS,
	"wctype.h": WIDE_CHARACTERS,
	# ISO C11 7.22.5 exercises fixed-arity comparison callbacks.
	"stdlib.h": CALLBACKS + REQUIRED["stdlib.h"] + ["strtold"],
	"string.h": REQUIRED["string.h"],
	"strings.h": REQUIRED["strings.h"],
	"stdio.h": REQUIRED["stdio.h"],
}


def probe_header(header):
	"""Select the native feature profile needed by each reviewed header."""
	prefix = ""
	if header in ("dirent.h", "sys/stat.h"):
		# Include DT_* extensions and the file creation interfaces under strict C11.
		# Older Clang exposes only the macOS deployment macro. New SDKs test the
		# generic spelling and otherwise select the pre-10.8 dirfd macro.
		prefix = """#ifdef __linux__
#define _DEFAULT_SOURCE
#else
#define _DARWIN_C_SOURCE
#if !defined(__ENVIRONMENT_OS_VERSION_MIN_REQUIRED__) && defined(__ENVIRONMENT_MAC_OS_X_VERSION_MIN_REQUIRED__)
#define __ENVIRONMENT_OS_VERSION_MIN_REQUIRED__ __ENVIRONMENT_MAC_OS_X_VERSION_MIN_REQUIRED__
#endif
#endif
"""
	if header in ("time.h", "semaphore.h", "pthread.h", "netdb.h", "sys/socket.h", "fcntl.h", "spawn.h", "sys/wait.h", "unistd.h"):
		# Keep Darwin's full SDK profile including F_GETPATH.
		prefix = "#ifdef __linux__\n#define _POSIX_C_SOURCE 200809L\n#endif\n"
	if header in ("time.h", "signal.h", "sys/mman.h"):
		# Expose public tm fields, glibc signal and the native anonymous mapping flags.
		prefix += "#ifdef __linux__\n#define _DEFAULT_SOURCE 1\n#endif\n"
	return prefix + f"#include <{header}>\n"


def address_probe(header, names=None):
	"""Take each public address so macros cannot substitute a call or hide a redirect."""
	source = probe_header(header)
	if header == "dlfcn.h":
		# Distinguish borrowed names, loader handles, error text and symbol addresses.
		source += """_Static_assert(_Generic(&dlopen, void *(*)(const char *, int): 1, default: 0), "dlopen");
_Static_assert(_Generic(&dlsym, void *(*)(void *, const char *): 1, default: 0), "dlsym");
_Static_assert(_Generic(&dlerror, char *(*)(void): 1, default: 0), "dlerror");
_Static_assert(_Generic(&dlclose, int (*)(void *): 1, default: 0), "dlclose");
"""
	if header == "sys/mman.h":
		# Check the failure pointer and contracts hidden by opaque LLVM pointers.
		source += """#include <stddef.h>
typedef void *(*map_fn)(void *, size_t, int, int, int, off_t);
typedef int (*lock_fn)(const void *, size_t);
_Static_assert(_Generic(&mmap, map_fn: 1, default: 0), "mmap");
_Static_assert(_Generic(&mlock, lock_fn: 1, default: 0), "mlock");
_Static_assert(_Generic(&munlock, lock_fn: 1, default: 0), "munlock");
_Static_assert(MAP_FAILED == (void *)-1, "mapping failure sentinel");
"""
	if header == "semaphore.h":
		# Check the handle and name before pointer erasure, including the variadic boundary.
		source += """typedef sem_t *(*open_sem_fn)(const char *, int, ...);
_Static_assert(_Generic(&sem_open, open_sem_fn: 1, default: 0), "sem_open");
#ifdef __linux__
_Static_assert(SEM_FAILED == (sem_t *)0, "glibc failure sentinel");
#else
_Static_assert(SEM_FAILED == (sem_t *)-1, "Darwin failure sentinel");
#endif
"""
	if header == "pthread.h":
		# Compare the callback and output pointer depth before LLVM erases their types.
		source += """typedef void *(*worker_fn)(void *);
typedef int (*init_lock_fn)(pthread_rwlock_t *, const pthread_rwlockattr_t *);
_Static_assert(_Generic(&pthread_rwlock_init, init_lock_fn: 1, default: 0), "pthread_rwlock_init");
typedef int (*start_fn)(pthread_t *, const pthread_attr_t *, worker_fn, void *);
_Static_assert(_Generic(&pthread_create, start_fn: 1, default: 0), "pthread_create");
_Static_assert(_Generic(&pthread_join, int (*)(pthread_t, void **): 1, default: 0), "pthread_join");
_Static_assert(sizeof(pthread_t) == 8 && _Alignof(pthread_t) == 8, "thread handle");
#ifdef __linux__
_Static_assert(_Generic((pthread_t)0, unsigned long: 1, default: 0), "glibc handle");
#endif
"""
	if header == "netdb.h":
		# Verify the list output depth and length slots before LLVM erases the pointees.
		source += """typedef int (*lookup)(const char *, const char *, const struct addrinfo *, struct addrinfo **);
typedef int (*format_address)(const struct sockaddr *, socklen_t, char *, socklen_t, char *, socklen_t, int);
_Static_assert(_Generic(&getaddrinfo, lookup: 1, default: 0), "getaddrinfo");
_Static_assert(_Generic(&getnameinfo, format_address: 1, default: 0), "getnameinfo");
_Static_assert(_Generic(&freeaddrinfo, void (*)(struct addrinfo *): 1, default: 0), "freeaddrinfo");
_Static_assert(_Generic(&gai_strerror, const char *(*)(int): 1, default: 0), "gai_strerror");
"""
	if header == "sys/socket.h":
		# Result lengths and descriptor slots pass through opaque pointers.
		source += """_Static_assert(sizeof(int) == 4 && sizeof(socklen_t) == 4 && (socklen_t)-1 > 0, "socket lengths");
_Static_assert(sizeof(size_t) == 8 && sizeof(ssize_t) == 8 && (ssize_t)-1 < 0, "transfer counts");
_Static_assert(_Generic(&socketpair, int (*)(int, int, int, int *): 1, default: 0), "descriptor pair");
"""
	if header == "arpa/inet.h":
		# Verify family-specific storage and C pointer types before LLVM erases them.
		source += """#include <stddef.h>
_Static_assert(sizeof(struct in_addr) == 4 && _Alignof(struct in_addr) == 4, "IPv4 storage");
_Static_assert(sizeof(struct in6_addr) == 16 && _Alignof(struct in6_addr) == 4, "IPv6 storage");
_Static_assert(offsetof(struct in_addr, s_addr) == 0 && offsetof(struct in6_addr, s6_addr) == 0, "address bytes");
_Static_assert(sizeof(socklen_t) == 4 && (socklen_t)-1 > 0, "text capacity");
_Static_assert(_Generic(&inet_pton, int (*)(int, const char *, void *): 1, default: 0), "inet_pton");
_Static_assert(_Generic(&inet_ntop, const char *(*)(int, const void *, char *, socklen_t): 1, default: 0), "inet_ntop");
"""
	if header == "wchar.h":
		# The conversion state remains opaque. Only pointed-to code units use this layout.
		source += """_Static_assert(sizeof(wchar_t) == 4 && _Alignof(wchar_t) == 4, "wide code unit");
_Static_assert(sizeof(wint_t) == 4 && WEOF == (wint_t)-1, "wide sentinel");
_Static_assert(sizeof(size_t) == 8, "wide counts");
_Static_assert(_Generic(&mbsinit, int (*)(const mbstate_t *): 1, default: 0), "state query");
_Static_assert(_Generic(&mbrtowc, size_t (*)(wchar_t *, const char *, size_t, mbstate_t *): 1, default: 0), "decode");
_Static_assert(_Generic(&wcrtomb, size_t (*)(char *, wchar_t, mbstate_t *): 1, default: 0), "encode");
_Static_assert(_Generic(&mbsrtowcs, size_t (*)(wchar_t *, const char **, size_t, mbstate_t *): 1, default: 0), "byte cursor");
_Static_assert(_Generic(&wcsrtombs, size_t (*)(char *, const wchar_t **, size_t, mbstate_t *): 1, default: 0), "wide cursor");
"""
	if header == "locale.h":
		# Verify the borrowed record identity and the input qualification before pointer erasure.
		source += """_Static_assert(_Generic(&localeconv, struct lconv *(*)(void): 1, default: 0), "localeconv");
_Static_assert(_Generic(&setlocale, char *(*)(int, const char *): 1, default: 0), "setlocale");
"""
	if header == "sys/stat.h":
		# C array parameters decay to pointers. LLVM also erases pointee constness.
		source += """#include <time.h>
_Static_assert(_Generic(&futimens, int (*)(int, const struct timespec *): 1, default: 0), "futimens");
_Static_assert(_Generic(&utimensat, int (*)(int, const char *, const struct timespec *, int): 1, default: 0), "utimensat");
_Static_assert(sizeof(struct timespec[2]) == 32 && _Alignof(struct timespec[2]) == 8, "timestamp pair");
"""
	if header == "signal.h":
		# LLVM erases the handler prototype on both sides of the registration call.
		source += """typedef void (*handler_t)(int);
_Static_assert(_Generic(&signal, handler_t (*)(int, handler_t): 1, default: 0), "signal callback");
"""
	if header in ("sys/wait.h", "unistd.h", "signal.h", "spawn.h"):
		# Negative process selectors and errors require a signed pid_t.
		source += '_Static_assert(_Generic((pid_t)0, int: 1, default: 0) && sizeof(pid_t) == 4, "pid_t");\n'
	if header == "dirent.h":
		# The offsets describe a borrowed entry. Never use sizeof as a read length.
		source += """_Static_assert(_Alignof(struct dirent) == 8, "dirent alignment");
#ifdef __APPLE__
_Static_assert(sizeof(struct dirent) == 1048, "Darwin dirent size");
#else
_Static_assert(sizeof(struct dirent) == 280, "glibc dirent size");
#endif
_Static_assert(sizeof(((struct dirent *)0)->d_type) == 1, "entry type byte");
_Static_assert(sizeof(((struct dirent *)0)->d_name[0]) == 1, "entry name byte");
"""
	if header == "time.h":
		# LLVM integers erase the host signedness of clock ticks and identifiers.
		source += """_Static_assert(sizeof(clockid_t) == 4 && sizeof(clock_t) == 8, "clock widths");
_Static_assert(_Generic((time_t)0, long: 1, default: 0) && sizeof(time_t) == 8, "time_t");
#ifdef __APPLE__
_Static_assert((clock_t)-1 > 0 && (clockid_t)-1 > 0, "Darwin clock types");
#else
_Static_assert((clock_t)-1 < 0 && (clockid_t)-1 < 0, "glibc clock types");
#endif
"""
	if header == "wctype.h":
		# WEOF has no linkable address. Check the bits used by the wide import smoke test.
		source += '_Static_assert(sizeof(wint_t) == 4 && WEOF == (wint_t)-1, "unexpected wide sentinel");\n'
	return source + "".join(
		f"__typeof__(&{name}) probe_{name} = &{name};\n" for name in (PILOTS[header] if names is None else names))


def addresses(ir):
	"""Recover the actual LLVM symbol chosen by the active SDK."""
	return dict(re.findall(r"^@probe_(\w+) = .*?ptr (@[^, ]+)", ir, re.M))


def signatures(ir, *, extended=False):
	"""Check simple C prototypes, including fixed floating slots in extended mode."""
	result = {}
	source = ir.encode()
	for span in BOOTSTRAP["spans"](source, 0, len(source)):
		# Keep quoted newlines inside their statement, even for an unsupported declaration.
		if not source.startswith(b"declare ", span.start):
			continue
		line = source[span].decode()
		# Ignore non-ABI pointer facts, leaving unfamiliar types and attributes unverified.
		line = re.sub(r"\s+(?:noundef|nocapture|readonly|writeonly|noalias|nonnull)\b", "", line)
		line = re.sub(r"\s*,\s*", ", ", line)
		match = re.fullmatch(r"declare (ptr|i32|i64|void|float|double) (@[^ (]+)\(([^()]*)\)(?: #\d+)?", line)
		if not match or (not extended and match[1] in ("void", "float", "double")):
			# Keep the original string.h subset unchanged.
			continue
		# Require at least one fixed parameter before an optional final C ellipsis.
		fixed = match[3].removesuffix(", ...") if extended else match[3]
		# Floating slots are fixed arguments. No variadic promotions are inferred.
		slot = r"(?:ptr|i32|i64|float|double)" if extended else r"(?:ptr|i32|i64)"
		if (extended and not match[3]) or re.fullmatch(rf"{slot}(?:, {slot})*", fixed):
			# Preserve argument order and arity independently of the physical name.
			result[match[2]] = f"{match[1]}({match[3]})"
	return result


def linker_name(symbol):
	"""Compare simple LLVM names after Darwin prefixing and explicit prefix suppression."""
	name = symbol[1:].strip('"')
	if name.startswith(r"\01"):
		# Clang emits this form for Darwin strerror even without a redirect.
		return name[3:]
	return "_" + name if sys.platform == "darwin" else name
