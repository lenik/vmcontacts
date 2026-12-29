// Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
// SPDX-License-Identifier: AGPL-3.0-or-later

package core

import (
	"encoding/json"
	"net/http"
	"strings"
	"testing"
	"time"
)

func TestOpenListenSnapshot(t *testing.T) {
	dir := t.TempDir()
	a, err := Open(dir, nil)
	if err != nil {
		t.Fatal(err)
	}
	defer a.Close()
	origin, err := a.Listen()
	if err != nil {
		t.Fatal(err)
	}
	if !strings.HasPrefix(origin, "http://127.0.0.1:") {
		t.Fatalf("origin %s", origin)
	}
	raw, err := a.Call("save_contact", `{"name":"web-1","os":"linux","endpoints":[{"protocol":"ssh","host":"127.0.0.1","port":22,"user":"root"}]}`)
	if err != nil {
		t.Fatal(err)
	}
	var saved struct {
		ID string `json:"id"`
	}
	if err := json.Unmarshal([]byte(raw), &saved); err != nil || saved.ID == "" {
		t.Fatalf("save: %s %v", raw, err)
	}
	snap, err := a.Call("snapshot", "")
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(snap, `"web-1"`) {
		t.Fatalf("snapshot missing contact: %s", snap)
	}
	cl := &http.Client{Timeout: 2 * time.Second}
	resp, err := cl.Get(origin + "/web/term.html")
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != 200 {
		t.Fatalf("term.html %d", resp.StatusCode)
	}
}

func TestSharePublicIPs(t *testing.T) {
	dir := t.TempDir()
	a, err := Open(dir, nil)
	if err != nil {
		t.Fatal(err)
	}
	defer a.Close()
	if _, err := a.Call("save_contact", `{"name":"kr1","public_ip":"3.37.84.51","metadata":{"public_ip":"3.37.84.51"},"endpoints":[{"protocol":"ssh","host":"kr1.4"}]}`); err != nil {
		t.Fatal(err)
	}
	if _, err := a.Call("save_contact", `{"name":"ss-kr1","public_ip":"3.37.84.51","metadata":{"public_ip":"3.37.84.51","public_ips":"3.37.84.51,3.39.77.104"},"endpoints":[{"protocol":"ssh","host":"kr1"}]}`); err != nil {
		t.Fatal(err)
	}
	a.sharePublicIPs()
	snap, err := a.Call("snapshot", "")
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(snap, "3.39.77.104") || strings.Count(snap, "3.39.77.104") < 2 {
		t.Fatalf("shared public IPs missing: %s", snap)
	}
}
