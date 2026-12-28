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

`Start(dir)` / `Stop()` in package `core` are the gomobile entry points.

## Flutter

`app/` is the iOS/Android UI. It starts the Go listener and talks JSON to it.
Build needs a current Flutter SDK (the copy under `/opt/android/flutter` is too
old) and, for a native core, the Android NDK or Xcode:

```bash
cd app
flutter pub get
flutter run
```

iOS IPAs still have to be signed on a Mac.
