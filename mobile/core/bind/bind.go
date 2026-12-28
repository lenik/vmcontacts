// Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
// SPDX-License-Identifier: AGPL-3.0-or-later

// Package vmc is the gomobile surface: Start, Stop and Origin only.
package vmc

import "vmcontacts/mobile/core"

// Start opens dir and serves the JSON API on 127.0.0.1.
func Start(dir string) (string, error) { return core.Start(dir) }

// Stop shuts down the process-wide instance.
func Stop() { core.Stop() }

// Origin is the HTTP origin, or empty.
func Origin() string { return core.Origin() }
