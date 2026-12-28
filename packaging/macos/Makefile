# macOS packaging
#
# Native Darwin: bundle vmcontacts.app with PyInstaller, then pkgbuild.
# Other hosts: $HOME/.config/vmcontacts/macos.build-host (see packaging/lib/host.sh).

include ../lib/common.mk

KIND    := macos
OUTDIR  := $(CURDIR)/out
STAGE   := $(CURDIR)/stage
BUILD   := $(CURDIR)/build
DESKTOP := $(SRCDIR)/packaging/desktop
PYTHON  ?= python3
IDENTIFIER ?= net.bodz.$(NAME)
ARTIFACT := $(OUTDIR)/$(NAME)-$(VERSION).pkg

.PHONY: all local stage pkg dmg clean

all:
	"$(HOST_SH)" run $(KIND) -- $(MAKE) -C "$(CURDIR)" local

local: $(ARTIFACT)

stage:
	rm -rf "$(STAGE)" "$(BUILD)"
	mkdir -p "$(STAGE)/Applications" "$(STAGE)/usr/local/bin" "$(BUILD)/$(NAME).iconset"
	$(PYTHON) -m venv "$(BUILD)/venv"
	"$(BUILD)/venv/bin/python" -m pip install --disable-pip-version-check -r "$(DESKTOP)/requirements.txt"
	for s in 16 32 128 256 512; do \
		sips -z $$s $$s "$(DESKTOP)/vmcontacts.png" --out "$(BUILD)/$(NAME).iconset/icon_$${s}x$${s}.png" >/dev/null; \
		d=$$((s * 2)); \
		sips -z $$d $$d "$(DESKTOP)/vmcontacts.png" --out "$(BUILD)/$(NAME).iconset/icon_$${s}x$${s}@2x.png" >/dev/null; \
	done
	iconutil -c icns "$(BUILD)/$(NAME).iconset" -o "$(BUILD)/$(NAME).icns"
	VMCONTACTS_VERSION="$(VERSION)" VMCONTACTS_ICNS="$(BUILD)/$(NAME).icns" \
		"$(BUILD)/venv/bin/python" -m PyInstaller --noconfirm --clean \
		--distpath "$(BUILD)/dist" --workpath "$(BUILD)/work" "$(DESKTOP)/vmcontacts.spec"
	cp -R "$(BUILD)/dist/$(NAME).app" "$(STAGE)/Applications/"
	ln -s "/Applications/$(NAME).app/Contents/MacOS/$(NAME)" "$(STAGE)/usr/local/bin/$(NAME)"

$(ARTIFACT): stage
	mkdir -p "$(OUTDIR)"
	pkgbuild --root "$(STAGE)" \
		--identifier "$(IDENTIFIER)" \
		--version "$(VERSION)" \
		--install-location / \
		"$(ARTIFACT)"
	@echo "$(ARTIFACT)"

pkg: $(ARTIFACT)

dmg: stage
	mkdir -p "$(OUTDIR)"
	hdiutil create -ov -volname "$(NAME)" -srcfolder "$(STAGE)/Applications/$(NAME).app" "$(OUTDIR)/$(NAME)-$(VERSION).dmg"

clean:
	rm -rf "$(OUTDIR)" "$(STAGE)" "$(BUILD)"
