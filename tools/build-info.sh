#!/bin/sh
# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0
# Copyright (c) 2026 wove contributors

set -eu
export LC_ALL=C
root=$(CDPATH= cd -P -- "$(dirname -- "$0")/.." && pwd -P)
output="$root/build/version.txt"

# Report invalid metadata before changing the embedded asset.
fail() {
	printf 'build-info: %s\n' "$1" >&2
	exit 1
}

# Query mode lets Make detect revision changes without modifying the tree.
case "$#:$*" in
	0:|1:--check) ;;
	*) fail 'usage: sh tools/build-info.sh [--check]' ;;
esac

# Explicit metadata permits source archive builds without a Git checkout.
if [ "${XLLC_BUILD_VERSION+x}" = x ]; then
	version=$XLLC_BUILD_VERSION
else
	# Pin Git to this checkout, including a linked worktree's .git file.
	metadata=$(
		unset GIT_COMMON_DIR
		TZ=UTC git -C "$root" --git-dir=.git --work-tree=. log -1 --no-show-signature \
			--date=format-local:%y%m%d.%H%M --format=%ad-%H 2>/dev/null
	) || fail 'Git metadata unavailable; set XLLC_BUILD_VERSION to YYMMDD.HHMM-SHA'
	version="${metadata%-*}-$(printf '%.7s' "${metadata##*-}")"
fi

# Check the fixed shape before interpreting calendar and clock fields.
case $version in
	[0-9][0-9][0-9][0-9][0-9][0-9].[0-9][0-9][0-9][0-9]-[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]) ;;
	*) fail 'XLLC_BUILD_VERSION must use YYMMDD.HHMM-SHA (seven lowercase hex digits)' ;;
esac

# Two-digit years represent 1969–2068, so divisibility by four suffices.
printf '%s\n' "$version" | awk -F '[.-]' '
{
	year = substr($1, 1, 2) + 0
	month = substr($1, 3, 2) + 0
	day = substr($1, 5, 2) + 0
	hour = substr($2, 1, 2) + 0
	minute = substr($2, 3, 2) + 0
	days = 31
	# April, June, September and November have thirty days.
	if (month == 4 || month == 6 || month == 9 || month == 11) {
		days = 30
	}
	# February includes the leap day only in leap years.
	if (month == 2) {
		days = 28 + (year % 4 == 0)
	}
	exit !(month >= 1 && month <= 12 && day >= 1 && day <= days && hour < 24 && minute < 60)
}' || fail 'XLLC_BUILD_VERSION has an invalid date or time'

# Preserve timestamps on unchanged builds, including repeated standalone runs.
if printf '%s\n' "$version" | cmp -s "$output" -; then
	exit 0
fi
# A read-only probe must leave missing or stale output for Make to regenerate.
if [ "${1-}" = --check ]; then
	exit 1
fi

# Rename a completed sibling so parallel readers always get one whole line.
[ ! -d "$output" ] || fail 'output path is a directory'
mkdir -p -- "$(dirname -- "$output")"
temporary=$(mktemp -- "$output.XXXXXX")
trap 'rm -f -- "$temporary"' 0
trap 'exit 1' HUP INT TERM
printf '%s\n' "$version" > "$temporary"
mv -f -- "$temporary" "$output"
