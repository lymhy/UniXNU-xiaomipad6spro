# SPDX-License-Identifier: BSD-2-Clause-Patent
CC ?= cc
AARCH64_CC ?= aarch64-linux-gnu-gcc
AARCH64_OBJCOPY ?= aarch64-linux-gnu-objcopy
AARCH64_OBJDUMP ?= aarch64-linux-gnu-objdump

HOST_CFLAGS := -std=c99 -O1 -Wall -Wextra -Werror -fsanitize=address,undefined -I.
TARGET_CFLAGS := -ffreestanding -fno-pic -fno-pie -mcmodel=tiny -mstrict-align -O2 -Wall -Wextra -Werror -c

BUILD := build

.PHONY: all clean test check-relocs

all: $(BUILD)/selector.bin

$(BUILD):
	mkdir -p $(BUILD)

$(BUILD)/selector.o: selector.c bootflag.h selector_fdt.h | $(BUILD)
	$(AARCH64_CC) $(TARGET_CFLAGS) selector.c -o $@

$(BUILD)/selector.bin: $(BUILD)/selector.o check-relocs
	$(AARCH64_OBJCOPY) -O binary -j .text $(BUILD)/selector.o $@

check-relocs: $(BUILD)/selector.o
	@relocs=$$($(AARCH64_OBJDUMP) -r $< | grep -v 'R_AARCH64_CALL26\|R_AARCH64_JUMP26\|file format\|RELOCATION' || true); \
	if [ -n "$$(echo "$$relocs" | tr -d '[:space:]')" ]; then \
		echo "Unexpected relocations in selector.o:"; \
		echo "$$relocs"; \
		exit 1; \
	fi

test: | $(BUILD)
	$(CC) $(HOST_CFLAGS) tests/test_bootflag.c -o $(BUILD)/test_bootflag
	./$(BUILD)/test_bootflag

clean:
	rm -rf $(BUILD)
