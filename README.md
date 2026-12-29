# vmcontacts

`vmcontacts` manages remote machines the way an address book manages contacts.
It is a Python desktop application built with wxPython.

![vmcontacts icon view](docs/screenshots/main.png)

## Features

- Nested groups with inherited defaults, tags, favorites, recent contacts and smart groups.
- Icon and list views with live state, public IP addresses and GeoIP regions.
- SSH, RDP, VNC, TigerVNC, SPICE, Docker exec, web console and custom command endpoints.
- Routes through SSH jump hosts and HTTP or SOCKS5 proxies.
- Custom icons, descriptions and metadata.
- Import and sync from AWS EC2, Aliyun ECS, Google Cloud, Docker, Proxmox VE and OpenStack, with power control.
- Cloud and guest imports keep every address; the contact editor can pick the default IP.
- Adaptive state monitoring, uptime history and notifications.
- Optional connection log recording endpoint, route, time and exit status.
- SFTP file explorer with a folder tree, breadcrumbs, list and grid views, and saved SSH port forwards.
- Root access through `sudo` for SSH sessions and the file explorer.
- Tabler icons throughout the interface.
- JSON backup, `~/.ssh/config` import and Remmina import.
- Cloud library on a self-hosted backend, with user login, per-user access keys, and sync for desktop, mobile and the web UI.
- Default passwords derived on demand with `kdp`, salted by Proxmox VM ID, cloud instance ID or Docker image name.
- Cloud imports record image names, detect the guest distribution, and show matching OS icons.
- Direct connections to Proxmox guests through host port mapping.
- Color themes from the installed `vibe-themes-gtk` package under View > Theme.

## Usage

```bash
vmcontacts
vmcontacts list tag:prod state:down
vmcontacts connect web-1
vmcontacts status
vmcontacts import aws -o region=us-east-1 -g Cloud/AWS
vmcontacts import docker -o host=docker-host -o images=true
vmcontacts import proxmox -o host=pve-host -o sudo=true
vmcontacts import proxmox -o url=https://pve:8006 -o token_id='user@pve!vmc' --secret-env PVE_TOKEN -o host=pve-host -o portmap=true
vmcontacts password win10
vmcontacts import ssh-config
vmcontacts export backup.json
vmcontacts sync
```

Press `Ctrl+K` in the window for quick connect.

The large icons in the details pane open each endpoint and the file explorer.
Right-click the SSH icon to connect as root with `sudo -i`, or right-click the
file explorer icon to browse files as root.

![File explorer with root access](docs/screenshots/explorer.png)

## Public addresses and regions

`vmcontacts` detects each contact's public IP address and looks up its region
with GeoIP. The list view shows both, and searches accept `ip:`, `region:` and
`country:` filters.

![List view with public IPs and regions](docs/screenshots/list.png)

When *Prefer IP address* is on, web endpoints open with the IP address in place
of the host name. The default, *Automatic*, turns it on for Chinese addresses.

![Contact editor](docs/screenshots/contact.png)

## AWS and Aliyun

Without an explicit profile or access key, the AWS and Aliyun providers use the
local `~/.aws` and `~/.aliyun` configuration and fall back to
`~/.config/chaddr/chaddr.conf`. Leave the region empty to use the configured
region together with the regions of your chaddr profiles, or list several
regions separated by commas. Instances that match a chaddr profile are reached
by that profile's host name, so `~/.ssh/config` settings for it apply.

## Google Cloud

`vmcontacts import gcp` uses the `gcloud` CLI and the project from `gcloud` or
chaddr, going through the chaddr proxy when one is set. `credentials` selects a
service account key file, and `ssh_host` runs `gcloud` on another machine. With
`vnc=true`, each instance gets a TigerVNC endpoint that reaches `127.0.0.1:5900`
through an SSH tunnel.

## WireGuard

`vmcontacts import wireguard` finds WireGuard and AmneziaWG interfaces and
imports the `/etc/hosts` entries that fall inside their routes. Numbered aliases
such as `host.1` and `host.2` become one contact, connected through the first
alias that answers SSH. `interfaces` and `networks` narrow or extend the search,
`hosts` selects another hosts file, `exclude` skips names, `peers=true` adds
unnamed peers, and `aliases=true` adds a connection for each alias. A user set
in `~/.ssh/config` for the alias takes precedence over `user`.

## Proxmox VE

When an API token is configured, `vmcontacts` uses the HTTPS API and falls back
to the SSH host only if the API is unavailable. With `portmap=true`, guests are
reached on the Proxmox host at `22xxx` (SSH), `23xxx` (RDP), `25xxx` (VNC) or
`24xxx` (web), where `xxx` is the VM ID. If that port cannot be reached, the
connection goes through the SSH host instead. `vnc=true` adds a TigerVNC
endpoint to every guest.

An RDP endpoint can name an *Alternate host*, such as an overlay network
address, which is used whenever it is reachable.

## Default passwords

Enable `kdp` under Settings > Passwords. The salt is the Proxmox VM ID, the AWS,
Aliyun or Google Cloud instance ID, or the Docker image name. RDP and VNC endpoints log in with
the derived password, and *Copy password* in the contact menu copies it.

## Data

Contacts are stored in `~/.local/share/vmcontacts/`. Passwords are kept in the
system keyring. Remote sessions use the installed clients such as `ssh`,
`xfreerdp`, `rdesktop`, `vncviewer` and `remote-viewer`.

## Cloud

`backend/` stores a library per user in SQLite. Sign in with username and
password on the web UI or `POST /api/v1/login`, then create access keys.
Local setup uses user `bot` and the password from
`kdp generate -ubot -Pbot -c vmcontacts`. `web/` is the React UI
(vibe-themes, default Light Moe Girl). Prefer HTTPS. Set the cloud URL and
API key under Settings > Cloud, then use File > Sync with cloud or
`vmcontacts sync`.

## Mobile

iOS and Android share a Go core in `mobile/core` that serves a localhost JSON
API and an xterm.js SSH terminal. The Flutter UI lives in `mobile/app`. See
`mobile/README.md`.

## Build and test

```bash
sudo apt install meson ninja-build python3 gettext asciidoctor python3-wxgtk4.0
zfr build
meson test -C build
```

## License

Copyright (C) 2026 Lenik <vmcontacts@bodz.net>

Licensed under **AGPL-3.0-or-later**.  
This project explicitly opposes AI exploitation and AI hegemony, and rejects
mindless MIT-style licensing and politically naive BSD-style licensing.  
See `LICENSE` for the full text and supplemental project terms.

Icons are from [Tabler Icons](https://tabler.io/icons), licensed under MIT; see `data/icons/tabler/LICENSE`.
