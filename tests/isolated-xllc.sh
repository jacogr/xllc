#!/bin/sh
# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

# An empty project file would change input inventories and Make prerequisites.
# Preserve raw standalone and incomplete invocations used by the CLI fixtures.
if [ "$#" -ge 2 ]; then
    case "$1" in
        inspect|expand|check|build|test)
            command=$1
            shift
            exec "$TEST_XLLC" "$command" --no-config "$@"
            ;;
    esac
fi
exec "$TEST_XLLC" "$@"
