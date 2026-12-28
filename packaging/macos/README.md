# macOS packaging

Native Darwin host:

```sh
make -C packaging/macos
```

bundles `vmcontacts.app` with PyInstaller and writes
`packaging/macos/out/<pkg>-<ver>.pkg` via `pkgbuild`. The package installs the
app in `/Applications` and the `vmcontacts` command in `/usr/local/bin`.
`make -C packaging/macos dmg` writes a disk image instead.

On non-macOS hosts, use **gh-makerelease** with:

```
<project>/.config/vmcontacts/macos.build-host
$HOME/.config/vmcontacts/macos.build-host
```
