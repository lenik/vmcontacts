// Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
// SPDX-License-Identifier: AGPL-3.0-or-later

package core

import (
	"strings"
	"sync"
	"time"
)

const osReleaseCmd = "uname -s; if [ -f /etc/os-release ]; then cat /etc/os-release; elif [ -f /usr/lib/os-release ]; then cat /usr/lib/os-release; fi"

func parseOSRelease(text string) (string, string) {
	fields := map[string]string{}
	var rest []string
	for _, raw := range strings.Split(text, "\n") {
		line := strings.TrimSpace(raw)
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}
		if i := strings.Index(line, "="); i >= 0 {
			fields[strings.TrimSpace(line[:i])] = strings.Trim(strings.TrimSpace(line[i+1:]), `"'`)
		} else {
			rest = append(rest, line)
		}
	}
	ident := strings.ToLower(fields["ID"])
	pretty := or(fields["PRETTY_NAME"], or(fields["NAME"], strings.Join(rest, " ")))
	guessed := guessOS(ident, fields["ID_LIKE"], fields["PRETTY_NAME"], fields["NAME"], strings.Join(rest, " "))
	if ident != "" && guessed == "linux" {
		guessed = ident
	}
	return guessed, pretty
}

func (a *App) remoteOS(c *Contact) (string, string) {
	i, err := sshIndex(c)
	if err != nil {
		return "", ""
	}
	t, err := a.target(c, i)
	if err != nil {
		return "", ""
	}
	users := []string{}
	bot := or(a.store.settings().Str("kdp_user"), "bot")
	users = append(users, bot)
	if t.ep.User != "" && t.ep.User != bot {
		users = append(users, t.ep.User)
	}
	for _, user := range users {
		t2 := *t
		t2.ep.User = user
		cl, err := a.sshFor(&t2, "")
		if err != nil {
			continue
		}
		out, err := runSSH(cl, osReleaseCmd, nil, 8*time.Second)
		cl.Close()
		if err != nil || strings.TrimSpace(out) == "" {
			continue
		}
		return parseOSRelease(out)
	}
	return "", ""
}

func (a *App) refreshOS(ids []string, force bool) {
	want := map[string]bool{}
	for _, id := range ids {
		want[id] = true
	}
	var todo []*Contact
	a.store.read(func(d *data) {
		for _, c := range d.Contacts {
			if c.Template || (len(want) > 0 && !want[c.ID]) {
				continue
			}
			if !force && c.OS != "" && c.OS != "linux" && c.OS != "other" {
				continue
			}
			todo = append(todo, clone(c))
		}
	})
	type hit struct {
		id, os, pretty string
	}
	ch := make(chan hit, len(todo))
	sem := make(chan struct{}, 8)
	var wg sync.WaitGroup
	for _, c := range todo {
		guessed := guessOS(c.Name, c.Metadata["image"], c.Metadata["image_name"], c.Metadata["image_origin"],
			c.Metadata["os_release"], c.Metadata["ostype"], c.OS)
		if guessed != "linux" && guessed != "other" && guessed != "" {
			ch <- hit{c.ID, guessed, c.Metadata["os_release"]}
			if !force {
				continue
			}
		}
		wg.Add(1)
		go func(c *Contact) {
			defer wg.Done()
			sem <- struct{}{}
			defer func() { <-sem }()
			osID, pretty := a.remoteOS(c)
			if osID != "" || pretty != "" {
				ch <- hit{c.ID, osID, pretty}
			}
		}(c)
	}
	wg.Wait()
	close(ch)
	a.store.update(func(d *data) error {
		for h := range ch {
			c := d.contact(h.id)
			if c == nil {
				continue
			}
			if h.pretty != "" {
				if c.Metadata == nil {
					c.Metadata = map[string]string{}
				}
				c.Metadata["os_release"] = h.pretty
			}
			if h.os != "" {
				c.OS = h.os
			}
		}
		return nil
	})
}

func (a *App) refresh(ids []string) []map[string]string {
	want := map[string]bool{}
	for _, id := range ids {
		want[id] = true
	}
	accounts := map[string]*Account{}
	a.store.read(func(d *data) {
		for _, c := range d.Contacts {
			if len(want) > 0 && !want[c.ID] {
				continue
			}
			if acc := d.account(c.Provider); acc != nil {
				accounts[acc.ID] = clone(acc)
			}
		}
	})
	for _, acc := range accounts {
		if ms, err := a.discover(acc); err == nil {
			a.applyMachines(acc, ms, nil)
		}
	}
	a.sharePublicIPs()
	a.refreshOS(ids, true)
	return a.probe(ids)
}

func splitPublicIPs(text string) []string {
	var out []string
	for _, part := range strings.FieldsFunc(text, func(r rune) bool {
		return r == ',' || r == ';' || r == ' ' || r == '\t'
	}) {
		ip := strings.Trim(part, "[]")
		if isPublic(ip) && !contains(out, ip) {
			out = append(out, ip)
		}
	}
	return out
}

func contactPublicIPs(c *Contact) []string {
	var found []string
	add := func(ip string) {
		ip = strings.Trim(strings.TrimSpace(ip), "[]")
		if isPublic(ip) && !contains(found, ip) {
			found = append(found, ip)
		}
	}
	if c.Metadata != nil {
		for _, ip := range splitPublicIPs(c.Metadata["public_ips"]) {
			add(ip)
		}
		add(c.Metadata["public_ip"])
	}
	add(c.PublicIP)
	if c.Geo != nil {
		add(c.Geo["ip"])
	}
	var v4, v6 []string
	for _, ip := range found {
		if strings.Contains(ip, ":") {
			v6 = append(v6, ip)
		} else {
			v4 = append(v4, ip)
		}
	}
	return append(v4, v6...)
}

func (a *App) sharePublicIPs() {
	a.store.update(func(d *data) error {
		contacts := make([]*Contact, 0, len(d.Contacts))
		for _, c := range d.Contacts {
			if c != nil && !c.Template {
				contacts = append(contacts, c)
			}
		}
		parent := map[string]string{}
		for _, c := range contacts {
			parent[c.ID] = c.ID
		}
		var find func(string) string
		find = func(id string) string {
			for parent[id] != id {
				parent[id] = parent[parent[id]]
				id = parent[id]
			}
			return id
		}
		union := func(a, b string) {
			ra, rb := find(a), find(b)
			if ra != rb {
				parent[rb] = ra
			}
		}
		byIP := map[string]string{}
		byName := map[string][]*Contact{}
		for _, c := range contacts {
			byName[strings.ToLower(c.Name)] = append(byName[strings.ToLower(c.Name)], c)
			for _, ip := range contactPublicIPs(c) {
				if prev, ok := byIP[ip]; ok {
					union(c.ID, prev)
				} else {
					byIP[ip] = c.ID
				}
			}
		}
		for _, c := range contacts {
			for _, e := range c.Endpoints {
				host := strings.ToLower(strings.Trim(e.Host, "[]"))
				if host == "" || isIP(host) {
					continue
				}
				for _, other := range byName[host] {
					if other.ID != c.ID {
						union(c.ID, other.ID)
					}
				}
			}
		}
		groups := map[string][]*Contact{}
		for _, c := range contacts {
			root := find(c.ID)
			groups[root] = append(groups[root], c)
		}
		for _, members := range groups {
			if len(members) < 2 {
				continue
			}
			var ips []string
			for _, c := range members {
				for _, ip := range contactPublicIPs(c) {
					if !contains(ips, ip) {
						ips = append(ips, ip)
					}
				}
			}
			var v4, v6 []string
			for _, ip := range ips {
				if strings.Contains(ip, ":") {
					v6 = append(v6, ip)
				} else {
					v4 = append(v4, ip)
				}
			}
			ips = append(v4, v6...)
			if len(ips) < 2 {
				continue
			}
			text := strings.Join(ips, ",")
			for _, c := range members {
				if c.Metadata == nil {
					c.Metadata = map[string]string{}
				}
				c.Metadata["public_ips"] = text
				if c.PublicIP == "" {
					c.PublicIP = ips[0]
				}
			}
		}
		return nil
	})
}
