// Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
// SPDX-License-Identifier: AGPL-3.0-or-later

package core

import (
	"encoding/json"
	"errors"
	"fmt"
	"net/url"
	"strconv"
	"strings"
)

func (a *App) export() []byte {
	var b Backup
	a.store.read(func(d *data) { b = clone(d.Backup) })
	for _, c := range b.Contacts {
		c.normalize()
		for i := range c.Endpoints {
			if !strings.HasPrefix(c.Endpoints[i].Credential, "kdp:") {
				c.Endpoints[i].Credential = ""
			}
		}
	}
	for _, r := range b.Routes {
		r.normalize()
		for i := range r.Hops {
			r.Hops[i].Credential = ""
		}
	}
	for _, g := range b.Groups {
		g.normalize()
		delete(g.Defaults, "credential")
	}
	for _, acc := range b.Accounts {
		acc.normalize()
		acc.Credential = ""
	}
	for _, k := range []string{"kdp_passphrase", "kdp_master"} {
		if _, ok := b.Settings[k]; ok {
			b.Settings[k] = ""
		}
	}
	out, _ := json.MarshalIndent(b, "", "  ")
	return out
}

// stringifyMeta accepts metadata values of any JSON type.
func decodeBackup(raw []byte) (*Backup, error) {
	var generic map[string]any
	if err := json.Unmarshal(raw, &generic); err != nil {
		return nil, fmt.Errorf("Invalid JSON: %v", err)
	}
	if generic["format"] != "vmcontacts" {
		return nil, errors.New("This is not a vmcontacts backup.")
	}
	for _, kind := range []string{"contacts", "groups"} {
		list, _ := generic[kind].([]any)
		for _, item := range list {
			m, _ := item.(map[string]any)
			for _, key := range []string{"metadata", "geo"} {
				if mm, ok := m[key].(map[string]any); ok {
					for k, v := range mm {
						if _, isStr := v.(string); !isStr {
							mm[k] = Opts(mm).Str(k)
						}
					}
				}
			}
		}
	}
	fixed, _ := json.Marshal(generic)
	var b Backup
	if err := json.Unmarshal(fixed, &b); err != nil {
		return nil, fmt.Errorf("Invalid JSON: %v", err)
	}
	if b.Version > 1 {
		return nil, errors.New("This backup was made by a newer version.")
	}
	return &b, nil
}

func (a *App) importBackup(raw []byte) (int, error) {
	b, err := decodeBackup(raw)
	if err != nil {
		return 0, err
	}
	err = a.store.update(func(d *data) error {
		for _, g := range b.Groups {
			g.normalize()
			d.Groups = upsert(d.Groups, g, gid)
		}
		for _, r := range b.Routes {
			r.normalize()
			d.Routes = upsert(d.Routes, r, rid)
		}
		for _, acc := range b.Accounts {
			acc.normalize()
			if old := d.account(acc.ID); old != nil && acc.Credential == "" {
				acc.Credential = old.Credential
			}
			d.Accounts = upsert(d.Accounts, acc, aid)
		}
		for _, f := range b.Forwards {
			d.Forwards = upsert(d.Forwards, f, fid)
		}
		for _, c := range b.Contacts {
			c.normalize()
			if old := d.contact(c.ID); old != nil {
				for i := range c.Endpoints {
					if i < len(old.Endpoints) && old.Endpoints[i].Protocol == c.Endpoints[i].Protocol &&
						(c.Endpoints[i].Credential == "" || strings.HasPrefix(c.Endpoints[i].Credential, "kdp:")) &&
						old.Endpoints[i].Credential != "" {
						c.Endpoints[i].Credential = old.Endpoints[i].Credential
					}
				}
			}
			d.Contacts = upsert(d.Contacts, c, cid)
		}
		for k, v := range b.Icons {
			d.Icons[k] = v
		}
		for k, v := range b.Hosts {
			d.Hosts[k] = v
		}
		for k, v := range b.Settings {
			switch k {
			case "view", "theme", "language", "interval", "kdp_passphrase", "kdp_master",
				"cloud_url", "cloud_key", "cloud_rev", "cloud_hash", "cloud_insecure":
				continue
			}
			d.Settings[k] = v
		}
		d.fix()
		return nil
	})
	return len(b.Contacts), err
}

func (a *App) importSSHConfig(text, group string) (int, error) {
	type block struct {
		hosts []string
		kv    map[string]string
	}
	var blocks []*block
	var cur *block
	for _, raw := range strings.Split(text, "\n") {
		line := strings.TrimSpace(raw)
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}
		parts := tokenize(strings.Replace(line, "=", " ", 1))
		if len(parts) < 2 {
			continue
		}
		key := strings.ToLower(parts[0])
		switch key {
		case "host":
			cur = &block{parts[1:], map[string]string{}}
			blocks = append(blocks, cur)
		case "match":
			cur = nil
		default:
			if cur != nil {
				if _, ok := cur.kv[key]; !ok {
					cur.kv[key] = parts[1]
				}
			}
		}
	}
	aliases := map[string]*block{}
	var order []string
	for _, b := range blocks {
		for _, h := range b.hosts {
			if strings.ContainsAny(h, "*?!") || aliases[h] != nil {
				continue
			}
			aliases[h] = b
			order = append(order, h)
		}
	}
	n := 0
	err := a.store.update(func(d *data) error {
		existing := map[string]bool{}
		for _, c := range d.Contacts {
			if len(c.Endpoints) > 0 {
				existing[c.Name+"|"+c.Endpoints[0].Host] = true
			}
		}
		for _, alias := range order {
			b := aliases[alias]
			host := or(b.kv["hostname"], alias)
			if existing[alias+"|"+host] {
				continue
			}
			if _, err := validHost(host); err != nil {
				continue
			}
			port, _ := strconv.Atoi(b.kv["port"])
			port, err := validPort(port, 22)
			if err != nil {
				continue
			}
			user, err := validUser(b.kv["user"])
			if err != nil {
				continue
			}
			e := Endpoint{Protocol: "ssh", Host: host, Port: port, User: user, Options: Opts{}}
			if id := b.kv["identityfile"]; id != "" {
				e.Options["identity"] = id
			}
			if jump := b.kv["proxyjump"]; jump != "" && !strings.EqualFold(jump, "none") {
				var hops []Hop
				for _, spec := range strings.Split(jump, ",") {
					_, u, h, p, err := parseTarget(spec)
					if err != nil {
						hops = nil
						break
					}
					if jb := aliases[h]; jb != nil {
						u = or(u, jb.kv["user"])
						if p == 0 {
							p, _ = strconv.Atoi(jb.kv["port"])
						}
						h = or(jb.kv["hostname"], h)
					}
					if p == 0 {
						p = 22
					}
					hops = append(hops, Hop{Kind: "ssh", Host: h, Port: p, User: u, Options: Opts{}})
				}
				if len(hops) > 0 {
					e.Route = d.ensureRoute("jump: "+jump, hops)
				}
			}
			c := &Contact{Name: alias, Group: group, Endpoints: []Endpoint{e}}
			c.normalize()
			d.Contacts = append(d.Contacts, c)
			n++
		}
		return nil
	})
	return n, err
}

func (a *App) importRemmina(text string) (int, error) {
	sec := map[string]string{}
	in := false
	for _, raw := range strings.Split(text, "\n") {
		line := strings.TrimSpace(raw)
		if strings.HasPrefix(line, "[") {
			in = line == "[remmina]"
			continue
		}
		if k, v, ok := strings.Cut(line, "="); ok && in {
			sec[strings.ToLower(strings.TrimSpace(k))] = strings.TrimSpace(v)
		}
	}
	proto := map[string]string{"SSH": "ssh", "RDP": "rdp", "VNC": "vnc", "SPICE": "spice", "WWW": "web"}[strings.ToUpper(sec["protocol"])]
	server := sec["server"]
	if proto == "" || server == "" {
		return 0, errors.New("No Remmina profile found.")
	}
	e := Endpoint{Protocol: proto, User: sec["username"], Options: Opts{}}
	if proto == "web" {
		e.Options["url"] = server
		if _, err := webURL(e); err != nil {
			return 0, err
		}
		u, _ := url.Parse(server)
		e.Host = u.Hostname()
	} else {
		_, _, h, p, err := parseTarget(server)
		if err != nil {
			return 0, err
		}
		e.Host, e.Port = h, p
	}
	if proto == "rdp" && sec["domain"] != "" {
		e.Options["domain"] = sec["domain"]
	}
	if proto == "ssh" && sec["ssh_privatekey"] != "" {
		e.Options["identity"] = sec["ssh_privatekey"]
	}
	name := or(sec["name"], e.Host)
	n := 0
	err := a.store.update(func(d *data) error {
		for _, c := range d.Contacts {
			if c.Name == name && len(c.Endpoints) > 0 && c.Endpoints[0].Host == e.Host {
				return nil
			}
		}
		if sec["ssh_tunnel_enabled"] == "1" && sec["ssh_tunnel_server"] != "" {
			if _, _, h, p, err := parseTarget(sec["ssh_tunnel_server"]); err == nil {
				if p == 0 {
					p = 22
				}
				e.Route = d.ensureRoute("jump: "+h, []Hop{{Kind: "ssh", Host: h, Port: p, User: sec["ssh_tunnel_username"], Options: Opts{}}})
			}
		}
		c := &Contact{Name: name, Description: sec["notes"], Group: d.ensureGroup(sec["group"]), Endpoints: []Endpoint{e}}
		if proto == "rdp" {
			c.OS = "windows"
		}
		c.normalize()
		d.Contacts = append(d.Contacts, c)
		n++
		return nil
	})
	return n, err
}

func parseHostsFile(text string) map[string]HostAlias {
	out := map[string]HostAlias{}
	for _, raw := range strings.Split(text, "\n") {
		line, _, _ := strings.Cut(raw, "#")
		f := strings.Fields(line)
		if len(f) < 2 || !isIP(f[0]) {
			continue
		}
		for _, n := range f[1:] {
			if n == "localhost" || strings.HasPrefix(n, "ip6-") {
				continue
			}
			if _, ok := out[n]; !ok {
				out[n] = HostAlias{Address: f[0]}
			}
		}
	}
	return out
}
