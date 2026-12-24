# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

include graph.d

# Keep duplicates and discovery order while dropping the private work directory.
result\ \#$$\%\ file.bc:
	@echo '$(subst $(CURDIR)/,,$+)'
