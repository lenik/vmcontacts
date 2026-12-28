// Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
// SPDX-License-Identifier: AGPL-3.0-or-later

package core

import "sync"

var (
	bindMu sync.Mutex
	bound  *App
)

// Start opens dir and serves the JSON API on 127.0.0.1. gomobile calls this.
func Start(dir string) (string, error) {
	bindMu.Lock()
	defer bindMu.Unlock()
	if bound != nil {
		if o := bound.Addr(); o != "" {
			return o, nil
		}
		bound.Close()
		bound = nil
	}
	a, err := Open(dir, nil)
	if err != nil {
		return "", err
	}
	origin, err := a.Listen()
	if err != nil {
		a.Close()
		return "", err
	}
	bound = a
	return origin, nil
}

// Stop shuts down the process-wide instance started by Start.
func Stop() {
	bindMu.Lock()
	a := bound
	bound = nil
	bindMu.Unlock()
	if a != nil {
		a.Close()
	}
}

// Origin is the HTTP origin of the process-wide instance, or empty.
func Origin() string {
	bindMu.Lock()
	defer bindMu.Unlock()
	if bound == nil {
		return ""
	}
	return bound.Addr()
}
