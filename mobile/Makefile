# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

ANDROID_HOME ?= /opt/android/sdk
ANDROID_NDK_HOME ?= $(ANDROID_HOME)/ndk/27.1.12297006
JAVA_HOME ?= /opt/java/jdk-21
# /opt/android/flutter is 1.20 and too old; prefer /opt/flutter-sdk/flutter.
FLUTTER ?= $(firstword $(wildcard /opt/flutter-sdk/flutter/bin/flutter) flutter)
GOMOBILE ?= $(shell go env GOPATH)/bin/gomobile
# gomobile bind ABIs: single arm64 for fast iteration, both for release/APK smoke tests.
BIND_TARGET ?= android/arm64
BIND_API ?= 24
# Debug APK ABIs: arm64 devices and the x86_64 emulator. Skip armeabi-v7a.
APK_PLATFORM ?= android-arm64,android-x64
AAR = app/android/app/libs/vmc.aar
GO_SRCS := $(shell find core -name '*.go' -not -path '*/vendor/*')
BIND_STAMP = app/android/app/libs/.vmc-bind.stamp
ENGINE_STAMP := $(dir $(FLUTTER))cache/engine.stamp
GRADLE_FLUTTER_CACHE ?= $(HOME)/.gradle/caches/modules-2/files-2.1/io.flutter
FLUTTER_MAVEN := app/android/flutter-maven

export ANDROID_HOME ANDROID_NDK_HOME JAVA_HOME

.PHONY: test bind bind-release apk apk-only flutter-apk release-apk seed-flutter-maven install clean-bind ios gomobile

test:
	cd core && go test ./...

gomobile: $(GOMOBILE)

$(GOMOBILE):
	cd core && go install golang.org/x/mobile/cmd/gomobile
	ANDROID_HOME=$(ANDROID_HOME) ANDROID_NDK_HOME=$(ANDROID_NDK_HOME) JAVA_HOME=$(JAVA_HOME) $(GOMOBILE) init

$(BIND_STAMP): $(GO_SRCS) $(GOMOBILE)
	mkdir -p app/android/app/libs
	cd core && $(GOMOBILE) bind -target=$(BIND_TARGET) -androidapi $(BIND_API) -o ../$(AAR) ./bind
	touch $@

# Rebuild the AAR only when Go sources change (or after clean-bind).
bind: $(BIND_STAMP)

bind-release: $(GOMOBILE)
	mkdir -p app/android/app/libs
	cd core && $(GOMOBILE) bind -target=android/arm64,android/amd64 -androidapi $(BIND_API) -o ../$(AAR) ./bind
	touch $(BIND_STAMP)

clean-bind:
	rm -f $(AAR) app/android/app/libs/vmc-sources.jar $(BIND_STAMP)

# Link engine jars already stored under ~/.gradle into a local Maven repo so
# assembleDebug does not pull them from storage.googleapis.com again.
seed-flutter-maven:
	python3 scripts/seed-flutter-maven.py "$(ENGINE_STAMP)" "$(GRADLE_FLUTTER_CACHE)" "$(FLUTTER_MAVEN)"

flutter-apk: seed-flutter-maven
	cd app && $(FLUTTER) build apk --debug --target-platform $(APK_PLATFORM)

release-apk: seed-flutter-maven
	cd app && $(FLUTTER) build apk --release --target-platform $(APK_PLATFORM)

install: flutter-apk
	adb install -r app/build/app/outputs/flutter-apk/app-debug.apk

# Flutter only; assumes vmc.aar is already present.
apk-only: flutter-apk

apk: bind flutter-apk

ios:
	@echo "gomobile bind -target=ios must run on macOS with Xcode."
	@echo "  cd core && gomobile bind -target=ios -o ../app/ios/Frameworks/Vmc.xcframework ./bind"