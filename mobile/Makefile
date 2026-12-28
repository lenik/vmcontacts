# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

ANDROID_HOME ?= /opt/android/sdk
ANDROID_NDK_HOME ?= $(ANDROID_HOME)/ndk/27.1.12297006
JAVA_HOME ?= /opt/java/jdk-21
FLUTTER ?= flutter
GOMOBILE ?= $(shell go env GOPATH)/bin/gomobile
AAR = app/android/app/libs/vmc.aar

.PHONY: test bind apk ios

test:
	cd core && go test ./...

$(GOMOBILE):
	go install golang.org/x/mobile/cmd/gomobile@latest
	$(GOMOBILE) init

bind: $(GOMOBILE)
	mkdir -p app/android/app/libs
	cd core && ANDROID_HOME=$(ANDROID_HOME) ANDROID_NDK_HOME=$(ANDROID_NDK_HOME) JAVA_HOME=$(JAVA_HOME) \
		$(GOMOBILE) bind -v -target=android/arm64,android/amd64 -androidapi 24 -o ../$(AAR) ./bind

apk: bind
	cd app && $(FLUTTER) build apk --debug

ios:
	@echo "gomobile bind -target=ios must run on macOS with Xcode."
	@echo "  cd core && gomobile bind -target=ios -o ../app/ios/Frameworks/Vmc.xcframework ./bind"
