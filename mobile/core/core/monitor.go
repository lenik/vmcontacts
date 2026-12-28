// Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
// SPDX-License-Identifier: AGPL-3.0-or-later

package core

import (
	"encoding/json"
	"fmt"
	"net"
	"net/http"
	"sync"
	"time"
)

type probeJob struct {
	id   string
	addr string
	hops []Hop
}

func (a *App) probe(ids []string) []map[string]string {
	a.probeMu.Lock()
	defer a.probeMu.Unlock()
	want := map[string]bool{}
	for _, id := range ids {
		want[id] = true
	}
	var jobs []probeJob
	accounts := map[string]*Account{}
	a.store.read(func(d *data) {
		for _, c := range d.Contacts {
			if len(want) > 0 && !want[c.ID] || len(want) == 0 && !d.monitored(c) || len(c.Endpoints) == 0 {
				continue
			}
			if acc := d.account(c.Provider); acc != nil && !c.Stale {
				accounts[acc.ID] = clone(acc)
			}
			e := d.resolve(c, c.Endpoints[0])
			h, p, err := d.endpointAddr(e)
			if err != nil {
				continue
			}
			j := probeJob{id: c.ID, addr: hostPort(d.address(h), p)}
			if r := d.route(e.Route); r != nil {
				j.hops = clone(r.Hops)
			}
			jobs = append(jobs, j)
		}
	})
	pstate := map[string]map[string]string{}
	for id, acc := range accounts {
		if st, err := a.providerStatus(acc); err == nil {
			pstate[id] = st
		}
	}
	timeout := a.timeout()
	results := make([]Sample, len(jobs))
	sem := make(chan struct{}, 24)
	var wg sync.WaitGroup
	for i, j := range jobs {
		wg.Add(1)
		go func(i int, j probeJob) {
			defer wg.Done()
			sem <- struct{}{}
			defer func() { <-sem }()
			start := time.Now()
			c, err := a.dialer(j.hops, timeout)(j.addr)
			s := Sample{Time: now(), State: "offline"}
			if err == nil {
				c.Close()
				s.State, s.Latency = "online", float64(time.Since(start).Microseconds())/1000
			}
			results[i] = s
		}(i, j)
	}
	wg.Wait()
	var changes []map[string]string
	a.store.update(func(d *data) error {
		for i, j := range jobs {
			c := d.contact(j.id)
			if c == nil {
				continue
			}
			s := results[i]
			if ps := pstate[c.Provider][c.ExternalID]; ps == "stopped" || ps == "offline" {
				s.State, s.Latency = ps, 0
			}
			if c.State != s.State && c.State != "unknown" {
				changes = append(changes, map[string]string{"id": c.ID, "name": c.Name, "from": c.State, "to": s.State})
			}
			c.State, c.Latency, c.StateTime = s.State, s.Latency, s.Time
			d.sample(c.ID, s)
		}
		return nil
	})
	return changes
}

func (a *App) monitorLoop() {
	last := time.Time{}
	for {
		select {
		case <-a.stop:
			return
		case <-time.After(5 * time.Second):
		}
		a.reapFiles()
		s := a.store.settings()
		a.mu.Lock()
		active := time.Since(a.seen) < 2*time.Minute
		a.mu.Unlock()
		if !active || !s.Bool("monitor", true) {
			continue
		}
		iv := time.Duration(s.Int("interval", 60)) * time.Second
		if iv < 10*time.Second {
			iv = 10 * time.Second
		}
		if time.Since(last) < iv {
			continue
		}
		last = time.Now()
		if ch := a.probe(nil); len(ch) > 0 && s.Bool("alerts", true) {
			a.mu.Lock()
			a.alerts = append(a.alerts, ch...)
			a.mu.Unlock()
		}
	}
}

func resolveIP(host string) string {
	if host == "" || isIP(host) {
		return host
	}
	ips, err := net.LookupIP(host)
	if err != nil || len(ips) == 0 {
		return ""
	}
	for _, ip := range ips {
		if ip.To4() != nil {
			return ip.String()
		}
	}
	return ips[0].String()
}

var geoCache sync.Map

func lookupGeo(ip string) map[string]string {
	if v, ok := geoCache.Load(ip); ok {
		return v.(map[string]string)
	}
	cl := &http.Client{Timeout: 5 * time.Second}
	var best map[string]string
	for _, u := range []string{"https://get.geojs.io/v1/ip/geo/%s.json",
		"https://ipwho.is/%s?fields=success,country,country_code,region,city"} {
		resp, err := cl.Get(fmt.Sprintf(u, ip))
		if err != nil {
			continue
		}
		var m Opts
		err = json.NewDecoder(resp.Body).Decode(&m)
		resp.Body.Close()
		if err != nil || m.Str("country_code") == "" {
			continue
		}
		info := map[string]string{"code": m.Str("country_code"), "ip": ip}
		for _, k := range []string{"country", "region", "city"} {
			if v := m.Str(k); v != "" {
				info[k] = v
			}
		}
		best = info
		if info["region"] != "" || info["city"] != "" {
			break
		}
	}
	if best != nil {
		geoCache.Store(ip, best)
	}
	return best
}

func (a *App) detectGeo() {
	s := a.store.settings()
	if !s.Bool("geoip", true) || !s.Bool("geoip_online", true) {
		return
	}
	if !a.geoMu.TryLock() {
		return
	}
	defer a.geoMu.Unlock()
	type job struct {
		id, ip string
		hosts  []string
	}
	var jobs []job
	a.store.read(func(d *data) {
		for _, c := range d.Contacts {
			if c.Template || c.Geo["code"] != "" && (c.PublicIP == "" || c.Geo["ip"] == c.PublicIP) {
				continue
			}
			j := job{id: c.ID, ip: c.PublicIP}
			if j.ip == "" && isPublic(c.Metadata["public_ip"]) {
				j.ip = c.Metadata["public_ip"]
			}
			for _, e := range c.Endpoints {
				if e.Options.Str("provider_extra") == "console" {
					continue
				}
				if h, _, err := d.endpointAddr(e); err == nil {
					j.hosts = append(j.hosts, d.address(h))
				}
			}
			jobs = append(jobs, j)
		}
	})
	found := map[string]map[string]string{}
	for _, j := range jobs {
		ip := j.ip
		for _, h := range j.hosts {
			if ip != "" {
				break
			}
			if r := resolveIP(h); isPublic(r) {
				ip = r
			}
		}
		if !isPublic(ip) {
			continue
		}
		if g := lookupGeo(ip); g != nil {
			found[j.id] = g
		} else {
			found[j.id] = map[string]string{"ip": ip}
		}
	}
	if len(found) > 0 {
		a.store.update(func(d *data) error {
			for id, g := range found {
				if c := d.contact(id); c != nil {
					c.Geo = clone(g)
				}
			}
			return nil
		})
	}
}
