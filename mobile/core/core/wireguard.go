// Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
// SPDX-License-Identifier: AGPL-3.0-or-later

package core

import (
	"errors"
	"net"
	"os"
	"strings"
	"sync"
	"time"
)

type wireguard struct{ base }

type wgPeer struct {
	name, ip, netw string
	online         bool
}

func parseHostsText(text string) [][2]string {
	var out [][2]string
	for _, line := range strings.Split(text, "\n") {
		if i := strings.Index(line, "#"); i >= 0 {
			line = line[:i]
		}
		parts := strings.Fields(line)
		if len(parts) < 2 {
			continue
		}
		ip := parseIP(strings.Split(parts[0], "%")[0])
		if ip == nil {
			continue
		}
		for _, name := range parts[1:] {
			out = append(out, [2]string{ip.String(), name})
		}
	}
	return out
}

func (p *wireguard) hosts() ([][2]string, error) {
	text := p.opt("hosts_text")
	if text == "" {
		path := or(p.opt("hosts"), "/etc/hosts")
		b, err := os.ReadFile(path)
		if err != nil {
			return nil, err
		}
		text = string(b)
	}
	return parseHostsText(text), nil
}

func (p *wireguard) nets() ([]*net.IPNet, error) {
	var out []*net.IPNet
	for _, s := range words(p.opt("networks")) {
		_, n, err := net.ParseCIDR(s)
		if err != nil {
			ip := parseIP(s)
			if ip == nil {
				return nil, err
			}
			bits := 32
			if ip.To4() == nil {
				bits = 128
			}
			_, n, err = net.ParseCIDR(ip.String() + "/" + itoa(bits))
			if err != nil {
				return nil, err
			}
		}
		ones, bits := n.Mask.Size()
		if ones <= 1 || bits == 0 {
			continue
		}
		out = append(out, n)
	}
	return out, nil
}

func (p *wireguard) discover() ([]*Machine, error) {
	hosts, err := p.hosts()
	if err != nil {
		return nil, err
	}
	nets, err := p.nets()
	if err != nil {
		return nil, err
	}
	if len(nets) == 0 {
		return nil, errors.New("No WireGuard networks were configured.")
	}
	skip := map[string]bool{}
	for _, x := range words(p.opt("exclude")) {
		skip[x] = true
	}
	groups := map[string][]wgPeer{}
	seen := map[string]bool{}
	for _, h := range hosts {
		ip, name := h[0], h[1]
		if seen[ip] || skip[name] {
			continue
		}
		addr := parseIP(ip)
		var best *net.IPNet
		for _, n := range nets {
			if n.Contains(addr) {
				if best == nil {
					best = n
					continue
				}
				o1, _ := n.Mask.Size()
				o2, _ := best.Mask.Size()
				if o1 > o2 {
					best = n
				}
			}
		}
		if best == nil {
			continue
		}
		seen[ip] = true
		key := name
		if i := strings.LastIndex(name, "."); i > 0 && isDigits(name[i+1:]) {
			key = name[:i]
		}
		groups[key] = append(groups[key], wgPeer{name: name, ip: ip, netw: best.String()})
	}
	user := p.opt("user")
	public := map[string][]string{}
	for _, h := range hosts {
		if isPublic(h[0]) {
			key := h[1]
			if i := strings.LastIndex(key, "."); i > 0 && isDigits(key[i+1:]) {
				key = key[:i]
			}
			if !contains(public[key], h[0]) {
				public[key] = append(public[key], h[0])
			}
		}
	}
	var out []*Machine
	for name, items := range groups {
		if skip[name] {
			continue
		}
		p.probe(items)
		live := []wgPeer{}
		for _, x := range items {
			if x.online {
				live = append(live, x)
			}
		}
		best := items[0]
		if len(live) > 0 {
			best = live[0]
		}
		aliases := make([]string, 0, len(items))
		nets := make([]string, 0, len(items))
		for _, x := range items {
			aliases = append(aliases, x.name+"="+x.ip)
			if !contains(nets, x.netw) {
				nets = append(nets, x.netw)
			}
		}
		meta := map[string]string{"wireguard_ip": best.ip, "wireguard_aliases": strings.Join(aliases, ", "),
			"wireguard_networks": strings.Join(nets, ", ")}
		if pubs := public[name]; len(pubs) > 0 {
			meta["public_ip"] = pubs[0]
			if len(pubs) > 1 {
				meta["public_ips"] = strings.Join(pubs, ",")
			}
		}
		m := &Machine{ExternalID: name, Name: name, State: "offline", Private: best.ip, Hostname: best.name,
			Public: meta["public_ip"], User: user, Protocol: "ssh", Tags: []string{"wireguard"},
			Metadata: meta}
		if len(live) > 0 {
			m.State = "online"
		}
		if p.flag("aliases", false) {
			for _, x := range items {
				if x.ip == best.ip {
					continue
				}
				m.Extra = append(m.Extra, Endpoint{Protocol: "ssh", Host: x.ip, Port: 22, User: user, Label: x.name})
			}
		}
		out = append(out, m)
	}
	return out, nil
}

func (p *wireguard) probe(items []wgPeer) {
	var wg sync.WaitGroup
	sem := make(chan struct{}, 16)
	for i := range items {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			sem <- struct{}{}
			defer func() { <-sem }()
			c, err := net.DialTimeout("tcp", net.JoinHostPort(items[i].ip, "22"), 2*time.Second)
			if err == nil {
				c.Close()
				items[i].online = true
			}
		}(i)
	}
	wg.Wait()
}

func (p *wireguard) status() (map[string]string, error) { return statusOf(p.discover()) }

func (p *wireguard) power(*Contact, string) error {
	return errors.New("WireGuard peers cannot be powered on or off.")
}

func isDigits(s string) bool {
	if s == "" {
		return false
	}
	for _, r := range s {
		if r < '0' || r > '9' {
			return false
		}
	}
	return true
}
