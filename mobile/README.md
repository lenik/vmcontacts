# vmcontacts mobile

Go core plus a Flutter shell for iOS and Android. The desktop app stays
Python/wxPython; phones share this smaller runtime.

## Core

`core/` is a Go 1.22 module. It stores contacts as JSON, keeps secrets in an
AES-GCM vault, speaks SSH/SFTP itself, and serves a localhost HTTP API that
Flutter (or `gomobile`) can call.

```bash
cd core
go test ./...
go run ./cmd/vmcontacts-mobile -dir /tmp/vmcontacts-mobile
```

`POST /api` with `{"op":"...","args":...}`:

| op | args |
| --- | --- |
| snapshot | — |
| save_contact / delete_contacts | contact or `[id, …]` |
| save_group / delete_group | group or id |
| connect | `{id, password, index, sudo, term}` |
| files_open / files_list / files_close | session + path |
| probe / alerts | optional ids |
| import / export / import_ssh | backup JSON or `~/.ssh/config` text |
| sync_cloud | pull/push the library with the cloud HTTPS URL and API key |
| discover / power | provider account or `{id, action}` |

SSH terminals upgrade `/term?id=` to a WebSocket and render `/web/term.html`
with xterm.js. RDP, VNC and the web console return `rdp://`, `vnc://` or
`https://` for the OS to open.

`Start(dir)` / `Stop()` / `Origin()` in package `vmc` (`core/bind`) are the
gomobile entry points.

## Flutter

`app/` is the iOS/Android UI. It starts the Go listener through a platform
channel and talks JSON to it. Use a current Flutter SDK (3.50 or later; the
copy under `/opt/android/flutter` is too old).

```bash
export PATH="/opt/flutter-sdk/flutter/bin:$PATH"   # not /opt/android/flutter (1.20)
make gomobile      # once; uses go.mod-pinned golang.org/x/mobile
make bind          # arm64 only by default (~seconds when NDK is warm)
make apk-only      # Flutter APK; skips bind if vmc.aar is current
make apk           # bind + APK
make bind-release BIND_TARGET=android/arm64,android/amd64  # both ABIs for devices + emulator
```

Gradle stays on the default user home (`~/.gradle`). An empty
`GRADLE_USER_HOME` re-downloads the wrapper and every Maven artifact.
`make apk` links engine jars already in that cache into a local Maven repo;
`storage.googleapis.com` is too slow to fetch them on every build.
Set `BIND_TARGET=android/amd64` for the x86_64 emulator without rebuilding
arm64. `make apk` builds arm64 and x86_64 only.

iOS IPAs still have to be signed on a Mac, after:

```bash
cd core && gomobile bind -target=ios -o ../app/ios/Frameworks/Vmc.xcframework ./bind
```
