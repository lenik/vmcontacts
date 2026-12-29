// Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
// SPDX-License-Identifier: AGPL-3.0-or-later

package core

import (
	"bytes"
	"crypto/sha256"
	"crypto/tls"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"strings"
	"time"
)

type cloudSnap struct {
	Rev        int              `json:"rev"`
	Library    json.RawMessage  `json:"library"`
	Tombstones []map[string]any `json:"tombstones"`
}

func libraryHash(b []byte) string {
	sum := sha256.Sum256(b)
	return hex.EncodeToString(sum[:])
}

func stripCloudSettings(raw []byte) []byte {
	var lib map[string]any
	if json.Unmarshal(raw, &lib) != nil {
		return raw
	}
	if settings, ok := lib["settings"].(map[string]any); ok {
		for _, k := range []string{"cloud_url", "cloud_key", "cloud_rev", "cloud_hash", "cloud_insecure"} {
			delete(settings, k)
		}
	}
	out, err := json.Marshal(lib)
	if err != nil {
		return raw
	}
	return out
}

func (a *App) cloudClient() (*http.Client, string, string, error) {
	s := a.store.settings()
	url := strings.TrimRight(s.Str("cloud_url"), "/")
	ref := s.Str("cloud_key")
	key := a.store.keys.get(ref)
	if url == "" || key == "" {
		return nil, "", "", errors.New("Set the cloud URL and API key in Settings.")
	}
	tr := http.DefaultTransport.(*http.Transport).Clone()
	if s.Bool("cloud_insecure", true) {
		tr.TLSClientConfig = &tls.Config{InsecureSkipVerify: true}
	}
	return &http.Client{Timeout: 30 * time.Second, Transport: tr}, url, key, nil
}

func cloudDo(cl *http.Client, method, url, key string, body []byte) ([]byte, error) {
	var rdr io.Reader
	if body != nil {
		rdr = bytes.NewReader(body)
	}
	req, err := http.NewRequest(method, url, rdr)
	if err != nil {
		return nil, err
	}
	req.Header.Set("Authorization", "Bearer "+key)
	req.Header.Set("Content-Type", "application/json")
	resp, err := cl.Do(req)
	if err != nil {
		return nil, fmt.Errorf("Cannot reach the cloud backend: %v", err)
	}
	defer resp.Body.Close()
	raw, _ := io.ReadAll(resp.Body)
	if resp.StatusCode >= 400 {
		var e struct{ Error string }
		_ = json.Unmarshal(raw, &e)
		if e.Error != "" {
			return nil, errors.New(e.Error)
		}
		return nil, fmt.Errorf("cloud HTTP %d", resp.StatusCode)
	}
	return raw, nil
}

func (a *App) applyTombstones(stones []map[string]any) error {
	return a.store.update(func(d *data) error {
		for _, t := range stones {
			kind, _ := t["kind"].(string)
			id, _ := t["id"].(string)
			if id == "" {
				continue
			}
			switch kind {
			case "contacts":
				d.Contacts = remove(d.Contacts, id, cid)
			case "groups":
				d.Groups = remove(d.Groups, id, gid)
			case "routes":
				d.Routes = remove(d.Routes, id, rid)
			case "accounts":
				d.Accounts = remove(d.Accounts, id, aid)
			case "forwards":
				d.Forwards = remove(d.Forwards, id, fid)
			}
		}
		return nil
	})
}

func (a *App) replaceLibrary(raw json.RawMessage) error {
	b, err := decodeBackup(raw)
	if err != nil {
		return err
	}
	keepC, keepG, keepR, keepA, keepF := map[string]bool{}, map[string]bool{}, map[string]bool{}, map[string]bool{}, map[string]bool{}
	for _, c := range b.Contacts {
		keepC[c.ID] = true
	}
	for _, g := range b.Groups {
		keepG[g.ID] = true
	}
	for _, r := range b.Routes {
		keepR[r.ID] = true
	}
	for _, acc := range b.Accounts {
		keepA[acc.ID] = true
	}
	for _, f := range b.Forwards {
		keepF[f.ID] = true
	}
	if err := a.store.update(func(d *data) error {
		var contacts []*Contact
		for _, c := range d.Contacts {
			if keepC[c.ID] {
				contacts = append(contacts, c)
			}
		}
		d.Contacts = contacts
		var groups []*Group
		for _, g := range d.Groups {
			if keepG[g.ID] {
				groups = append(groups, g)
			}
		}
		d.Groups = groups
		var routes []*Route
		for _, r := range d.Routes {
			if keepR[r.ID] {
				routes = append(routes, r)
			}
		}
		d.Routes = routes
		var accounts []*Account
		for _, acc := range d.Accounts {
			if keepA[acc.ID] {
				accounts = append(accounts, acc)
			}
		}
		d.Accounts = accounts
		var forwards []*Forward
		for _, f := range d.Forwards {
			if keepF[f.ID] {
				forwards = append(forwards, f)
			}
		}
		d.Forwards = forwards
		return nil
	}); err != nil {
		return err
	}
	_, err = a.importBackup(raw)
	return err
}

func (a *App) mergeLibrary(raw json.RawMessage) error {
	b, err := decodeBackup(raw)
	if err != nil {
		return err
	}
	return a.store.update(func(d *data) error {
		for _, g := range b.Groups {
			if d.group(g.ID) == nil {
				g.normalize()
				d.Groups = append(d.Groups, g)
			}
		}
		for _, r := range b.Routes {
			if find(d.Routes, r.ID, rid) == nil {
				r.normalize()
				d.Routes = append(d.Routes, r)
			}
		}
		for _, acc := range b.Accounts {
			if d.account(acc.ID) == nil {
				acc.normalize()
				d.Accounts = append(d.Accounts, acc)
			}
		}
		for _, f := range b.Forwards {
			if find(d.Forwards, f.ID, fid) == nil {
				d.Forwards = append(d.Forwards, f)
			}
		}
		for _, c := range b.Contacts {
			if d.contact(c.ID) == nil {
				c.normalize()
				d.Contacts = append(d.Contacts, c)
			}
		}
		for k, v := range b.Icons {
			if d.Icons[k] == "" {
				d.Icons[k] = v
			}
		}
		for k, v := range b.Hosts {
			if _, ok := d.Hosts[k]; !ok {
				d.Hosts[k] = v
			}
		}
		d.fix()
		return nil
	})
}

func (a *App) syncCloud() (map[string]any, error) {
	cl, base, key, err := a.cloudClient()
	if err != nil {
		return nil, err
	}
	s := a.store.settings()
	since := s.Int("cloud_rev", 0)
	lastHash := s.Str("cloud_hash")
	local := stripCloudSettings(a.export())
	unchanged := lastHash != "" && libraryHash(local) == lastHash
	raw, err := cloudDo(cl, http.MethodGet, fmt.Sprintf("%s/api/v1/library?since=%d", base, since), key, nil)
	if err != nil {
		return nil, err
	}
	var snap cloudSnap
	if err := json.Unmarshal(raw, &snap); err != nil {
		return nil, err
	}
	if err := a.applyTombstones(snap.Tombstones); err != nil {
		return nil, err
	}
	var remote Backup
	_ = json.Unmarshal(snap.Library, &remote)
	emptyLocal := true
	a.store.read(func(d *data) { emptyLocal = len(d.Contacts) == 0 })
	if unchanged || (lastHash == "" && emptyLocal && len(remote.Contacts) > 0) {
		if err := a.replaceLibrary(snap.Library); err != nil {
			return nil, err
		}
	} else if err := a.mergeLibrary(snap.Library); err != nil {
		return nil, err
	}
	body, _ := json.Marshal(map[string]any{"library": json.RawMessage(stripCloudSettings(a.export()))})
	put, err := cloudDo(cl, http.MethodPut, base+"/api/v1/library", key, body)
	if err != nil {
		return nil, err
	}
	var out cloudSnap
	if err := json.Unmarshal(put, &out); err != nil {
		return nil, err
	}
	hash := libraryHash(stripCloudSettings(a.export()))
	_ = a.store.update(func(d *data) error {
		d.Settings["cloud_rev"] = float64(out.Rev)
		d.Settings["cloud_hash"] = hash
		return nil
	})
	n := 0
	a.store.read(func(d *data) { n = len(d.Contacts) })
	return map[string]any{"rev": out.Rev, "contacts": n}, nil
}
