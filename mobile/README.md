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
make bind          # needs the Android NDK; writes app/android/app/libs/vmc.aar
cd app && flutter pub get && flutter run
# or
make apk
```

iOS IPAs still have to be signed on a Mac, after:

```bash
cd core && gomobile bind -target=ios -o ../app/ios/Frameworks/Vmc.xcframework ./bind
```
