# SPDX-License-Identifier: BSD-2-Clause-Patent
CC ?= cc
HOST_CFLAGS := -std=c99 -O1 -Wall -Wextra -Werror -fsanitize=address,undefined -I.
BUILD := build

.PHONY: test clean

$(BUILD):
	mkdir -p $(BUILD)

test: | $(BUILD)
	$(CC) $(HOST_CFLAGS) tests/test_cover_keymap.c -o $(BUILD)/test_cover_keymap
	./$(BUILD)/test_cover_keymap

clean:
	rm -rf $(BUILD)
