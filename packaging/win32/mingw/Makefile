# SPDX-License-Identifier: AGPL-3.0-or-later
# Portable MinGW-w64 build: <pkg>_mingw-<ver>.exe
#
# Native Windows/MSYS: meson without a cross file.
# Linux: meson --cross-file meson-cross.ini (mingw-w64).

include ../../lib/common.mk

KIND    := mingw
OUTDIR  := $(CURDIR)/out
STAGE   := $(CURDIR)/stage
BUILD   := $(CURDIR)/build
CROSS   := $(CURDIR)/meson-cross.ini
ARTIFACT := $(OUTDIR)/$(NAME)_mingw-$(VERSION).exe
MINGW_CC := $(shell command -v x86_64-w64-mingw32-gcc 2>/dev/null)
CC_WIN ?= x86_64-w64-mingw32

.PHONY: all local stage exe clean

all:
	"$(HOST_SH)" run $(KIND) -- $(MAKE) -C "$(CURDIR)" local

local: $(ARTIFACT)

stage:
	rm -rf "$(STAGE)" "$(BUILD)"
	mkdir -p "$(STAGE)" "$(BUILD)"
	@set -e; \
	cd "$(SRCDIR)"; \
	if [ -n "$$OS" ] && [ "$$OS" = Windows_NT ]; then \
		meson setup "$(BUILD)" --prefix=/ --buildtype=release; \
	elif [ -n "$(MINGW_CC)" ]; then \
		meson setup "$(BUILD)" --cross-file "$(CROSS)" --prefix=/ --buildtype=release; \
	else \
		echo "mingw: need MSYS/MinGW or x86_64-w64-mingw32-gcc" >&2; \
		exit 1; \
	fi
	meson compile -C "$(BUILD)"
	DESTDIR="$(STAGE)" meson install -C "$(BUILD)"
	cp "$(BUILD)/vmcontacts" "$(STAGE)/share/$(NAME)/vmcontacts.py"
	rm -f "$(STAGE)/bin/$(NAME)"
	mkdir -p "$(STAGE)/bin"
	$(CC_WIN)-windres launcher.rc -O coff -o "$(BUILD)/launcher.res"
	$(CC_WIN)-gcc -O2 -municode -mwindows launcher.c "$(BUILD)/launcher.res" -o "$(STAGE)/bin/$(NAME).exe"
	$(CC_WIN)-gcc -O2 -municode -DVMC_CLI launcher.c "$(BUILD)/launcher.res" -o "$(STAGE)/bin/$(NAME)-cli.exe"
	cp "$(SRCDIR)/packaging/desktop/requirements.txt" "$(STAGE)/share/$(NAME)/"

$(ARTIFACT): stage
	mkdir -p "$(OUTDIR)"
		@set -e; \
	rm -f "$(ARTIFACT)"; \
	if command -v 7z >/dev/null 2>&1; then \
		( cd "$(STAGE)" && 7z a -bd -sfx "$(ARTIFACT)" . >/dev/null ); \
	else \
		( cd "$(STAGE)" && zip -qr -9 "$(ARTIFACT)" . ); \
	fi
	@echo "$(ARTIFACT)"

exe: $(ARTIFACT)

clean:
	rm -rf "$(OUTDIR)" "$(STAGE)" "$(BUILD)"
