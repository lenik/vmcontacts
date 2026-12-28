// Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
// SPDX-License-Identifier: AGPL-3.0-or-later

package core

import (
	_ "embed"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/url"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"
)

//go:embed pve_collect.py
var pveCollect string

var portmapBase = map[int]int{51820: 20000, 2049: 21000, 22: 22000, 3389: 23000, 443: 24000,
	5900: 25000, 8080: 26000, 8443: 27000, 80: 28000, 9000: 29000}

func portmap(vmid int) map[int]int {
	if vmid < 0 || vmid >= 1000 {
		return nil
	}
	out := map[int]int{}
	for g, b := range portmapBase {
		out[g] = b + vmid
	}
	return out
}

type pveRes struct {
	Type     string  `json:"type"`
	Node     string  `json:"node"`
	VMID     int     `json:"vmid"`
	Name     string  `json:"name"`
	Status   string  `json:"status"`
	Tags     string  `json:"tags"`
	Template int     `json:"template"`
	MaxCPU   float64 `json:"maxcpu"`
	MaxMem   float64 `json:"maxmem"`
	MaxDisk  float64 `json:"maxdisk"`
}

func (r pveRes) id() string { return fmt.Sprintf("%s/%s/%d", r.Type, r.Node, r.VMID) }
func (r pveRes) path() string {
	return fmt.Sprintf("/nodes/%s/%s/%d", url.PathEscape(r.Node), r.Type, r.VMID)
}

type pveAgent struct {
	Result []struct {
		Name string `json:"name"`
		MAC  string `json:"hardware-address"`
		IPs  []struct {
			IP   string `json:"ip-address"`
			Type string `json:"ip-address-type"`
		} `json:"ip-addresses"`
	} `json:"result"`
}

type pveItem struct {
	Resource   pveRes    `json:"resource"`
	Config     Opts      `json:"config"`
	Agent      *pveAgent `json:"agent"`
	Interfaces []struct {
		Name string `json:"name"`
		Inet string `json:"inet"`
	} `json:"interfaces"`
}

type proxmox struct {
	base
	down bool
}

var (
	macRe    = regexp.MustCompile(`(?i)(?:[0-9a-f]{2}:){5}[0-9a-f]{2}`)
	cfgIPRe  = regexp.MustCompile(`(?:^|,)ip=([0-9.]+)`)
	bridgeRe = regexp.MustCompile(`(?:^|,)bridge=([^,]+)`)
	netRe    = regexp.MustCompile(`^net\d+$`)
)

func configIP(cfg Opts) string {
	for _, k := range sortedKeys(cfg) {
		if strings.HasPrefix(k, "ipconfig") || strings.HasPrefix(k, "net") {
			if m := cfgIPRe.FindStringSubmatch(cfg.Str(k)); m != nil {
				return m[1]
			}
		}
	}
	return ""
}

func configMACs(cfg Opts) []string {
	var out []string
	for _, k := range sortedKeys(cfg) {
		if netRe.MatchString(k) {
			if m := macRe.FindString(cfg.Str(k)); m != "" {
				out = append(out, strings.ToLower(m))
			}
		}
	}
	return out
}

func (it *pveItem) ip() string {
	if ip := configIP(it.Config); ip != "" {
		return ip
	}
	if it.Agent != nil {
		macs := configMACs(it.Config)
		for _, pass := range []bool{true, false} {
			for _, n := range it.Agent.Result {
				if n.Name == "lo" || contains(macs, strings.ToLower(n.MAC)) != pass {
					continue
				}
				for _, a := range n.IPs {
					if a.Type == "ipv4" && !strings.HasPrefix(a.IP, "127.") && !strings.HasPrefix(a.IP, "169.254.") {
						return a.IP
					}
				}
			}
		}
	}
	for _, n := range it.Interfaces {
		if n.Name != "lo" && n.Inet != "" {
			ip, _, _ := strings.Cut(n.Inet, "/")
			return ip
		}
	}
	return ""
}

func (p *proxmox) token() string {
	if id := p.opt("token_id"); id != "" && p.secret != "" {
		return "PVEAPIToken=" + id + "=" + p.secret
	}
	return ""
}

func (p *proxmox) useAPI() bool { return p.opt("host") == "" || !p.down && p.token() != "" }

func (p *proxmox) api(method, path string, timeout time.Duration, out any) error {
	base := strings.TrimRight(p.opt("url"), "/")
	if !strings.HasPrefix(base, "https://") {
		return errors.New("The Proxmox API URL must use https.")
	}
	tok := p.token()
	if tok == "" {
		return errors.New("A Proxmox API token ID and secret are required.")
	}
	cl, err := p.client(p.flag("verify", true), p.opt("ca_pem"), "")
	if err != nil {
		return err
	}
	c2 := *cl
	c2.Timeout = timeout
	req, err := http.NewRequest(method, base+"/api2/json"+path, nil)
	if err != nil {
		return err
	}
	req.Header.Set("Authorization", tok)
	var env struct {
		Data json.RawMessage `json:"data"`
	}
	if err := fetchJSON(&c2, req, &env); err != nil {
		return fmt.Errorf("Proxmox: %w", err)
	}
	if out == nil || len(env.Data) == 0 {
		return nil
	}
	return json.Unmarshal(env.Data, out)
}

func (p *proxmox) sshCall(method, path string, out any) error {
	u, _ := url.Parse(path)
	verb := "get"
	if method == "POST" {
		verb = "create"
	}
	args := []string{"pvesh", verb, u.Path}
	for k, v := range u.Query() {
		args = append(args, "--"+k, v[0])
	}
	res, err := p.ssh(append(args, "--output-format", "json")...)
	if err != nil || out == nil || strings.TrimSpace(res) == "" {
		return err
	}
	return json.Unmarshal([]byte(res), out)
}

func (p *proxmox) call(method, path string, out any) error {
	if !p.useAPI() {
		return p.sshCall(method, path, out)
	}
	err := p.api(method, path, 15*time.Second, out)
	if err == nil || p.opt("host") == "" {
		return err
	}
	var he *httpError
	if errors.As(err, &he) && he.code != 401 && he.code < 500 {
		return err
	}
	p.down = true
	return p.sshCall(method, path, out)
}

func (p *proxmox) resources() ([]pveRes, error) {
	var all, out []pveRes
	if err := p.call("GET", "/cluster/resources?type=vm", &all); err != nil {
		return nil, err
	}
	for _, r := range all {
		if r.Template == 0 {
			out = append(out, r)
		}
	}
	return out, nil
}

func (p *proxmox) status() (map[string]string, error) {
	rs, err := p.resources()
	if err != nil {
		return nil, err
	}
	out := map[string]string{}
	for _, r := range rs {
		out[r.id()] = normState(r.Status)
	}
	return out, nil
}

func (p *proxmox) power(c *Contact, action string) error {
	parts := strings.Split(c.ExternalID, "/")
	if len(parts) != 3 || (parts[0] != "qemu" && parts[0] != "lxc") {
		return errors.New("Invalid Proxmox guest.")
	}
	vmid, err := strconv.Atoi(parts[2])
	if err != nil {
		return err
	}
	verb := map[string]string{"start": "start", "stop": "shutdown", "reboot": "reboot"}[action]
	r := pveRes{Type: parts[0], Node: parts[1], VMID: vmid}
	return p.call("POST", r.path()+"/status/"+verb, nil)
}

func (p *proxmox) discover() ([]*Machine, error) {
	var items []*pveItem
	var neigh map[string]string
	if p.useAPI() {
		rs, err := p.resources()
		if err != nil {
			return nil, err
		}
		if !p.down {
			items = make([]*pveItem, len(rs))
			var wg sync.WaitGroup
			sem := make(chan struct{}, 6)
			for i, r := range rs {
				it := &pveItem{Resource: r, Config: Opts{}}
				items[i] = it
				wg.Add(1)
				go func() {
					defer wg.Done()
					sem <- struct{}{}
					defer func() { <-sem }()
					if p.api("GET", r.path()+"/config", 15*time.Second, &it.Config) != nil {
						return
					}
					if configIP(it.Config) != "" || r.Status != "running" {
						return
					}
					agent, _, _ := strings.Cut(it.Config.Str("agent"), ",")
					if r.Type == "qemu" && (agent == "1" || agent == "enabled=1") {
						var ag pveAgent
						if p.api("GET", r.path()+"/agent/network-get-interfaces", 5*time.Second, &ag) == nil {
							it.Agent = &ag
						}
					} else if r.Type == "lxc" {
						p.api("GET", r.path()+"/interfaces", 5*time.Second, &it.Interfaces)
					}
				}()
			}
			wg.Wait()
		}
	}
	if !p.useAPI() {
		out, err := p.ssh("python3", "-c", pveCollect)
		if err != nil {
			return nil, err
		}
		var res struct {
			Items []*pveItem        `json:"items"`
			Neigh map[string]string `json:"neigh"`
		}
		if err := json.Unmarshal([]byte(out), &res); err != nil {
			return nil, err
		}
		items, neigh = res.Items, res.Neigh
		if neigh == nil {
			neigh = map[string]string{}
		}
	}
	return p.build(items, neigh)
}

func (p *proxmox) neighbors() map[string]string {
	out := map[string]string{}
	res, err := p.ssh("ip", "-4", "-j", "neigh")
	if err != nil {
		return out
	}
	var rows []struct{ Dst, Lladdr string }
	json.Unmarshal([]byte(res), &rows)
	for _, r := range rows {
		m := strings.ToLower(r.Lladdr)
		if m != "" && out[m] == "" {
			out[m] = r.Dst
		}
	}
	return out
}

func (p *proxmox) knownIP(r pveRes) string {
	c := p.existing(r.id())
	if c == nil || len(c.Endpoints) == 0 {
		return ""
	}
	e := c.Endpoints[0]
	if fb, ok := e.Options["fallback"].(map[string]any); ok {
		return Opts(fb).Str("host")
	}
	if p.flag("portmap", false) && e.Port != 0 {
		return ""
	}
	return e.Host
}

func (p *proxmox) build(items []*pveItem, neigh map[string]string) ([]*Machine, error) {
	var he *Endpoint
	route := ""
	if p.opt("host") != "" {
		c, e, err := p.host()
		if err != nil {
			return nil, err
		}
		he = &e
		if p.flag("via_host", true) {
			var hops []Hop
			p.a.store.read(func(d *data) {
				if r := d.route(e.Route); r != nil {
					hops = clone(r.Hops)
				}
			})
			o := Opts{}
			if id := e.Options.Str("identity"); id != "" {
				o["identity"] = id
			}
			route = p.route("via "+c.Name, append(hops, Hop{"ssh", e.Host, e.Port, e.User, e.Credential, o}))
		}
	}
	mapHost, mapRoute := "", "direct"
	if p.flag("portmap", false) {
		mapHost = p.opt("portmap_host")
		if mapHost == "" && he != nil {
			mapHost = he.Host
		} else if mapHost == "" {
			if u, err := url.Parse(p.opt("url")); err == nil {
				mapHost = u.Hostname()
			}
		}
		if he != nil && mapHost == he.Host && he.Route != "" {
			mapRoute = he.Route
		}
	}
	sudo := ""
	if p.flag("sudo", false) {
		sudo = "sudo "
	}
	var ms []*Machine
	for _, it := range items {
		r, cfg := it.Resource, it.Config
		if cfg == nil {
			cfg = Opts{}
			it.Config = cfg
		}
		macs := configMACs(cfg)
		ip := it.ip()
		if ip == "" {
			if neigh == nil {
				ip = p.knownIP(r)
				if ip == "" && he != nil && len(macs) > 0 {
					neigh = p.neighbors()
				}
			}
			for _, m := range macs {
				if ip == "" {
					ip = neigh[m]
				}
			}
		}
		ostype := cfg.Str("ostype")
		osName := guessOS(ostype)
		if contains([]string{"w2k", "w2k3", "w2k8", "wxp", "wvista"}, ostype) {
			osName = "windows"
		}
		disk, bridge := "", ""
		if r.MaxDisk > 0 {
			disk = strconv.FormatFloat(float64(int64(r.MaxDisk/(1<<30)*10+0.5))/10, 'f', 1, 64)
		}
		if m := bridgeRe.FindStringSubmatch(cfg.Str("net0")); m != nil {
			bridge = m[1]
		}
		tags := strings.FieldsFunc(or(r.Tags, cfg.Str("tags")), func(r rune) bool { return r == ';' || r == ',' })
		m := &Machine{ExternalID: r.id(), Name: or(r.Name, itoa(r.VMID)), OS: osName, State: normState(r.Status),
			Private: ip, User: or(p.opt("user"), cfg.Str("ciuser")), Description: strings.TrimSpace(cfg.Str("description")),
			Tags: tags, Route: route, Salt: itoa(r.VMID),
			Metadata: map[string]string{"vmid": itoa(r.VMID), "node": r.Node, "type": r.Type, "ostype": ostype,
				"cpus": strconv.FormatFloat(r.MaxCPU, 'f', -1, 64), "memory_mb": itoa(int(r.MaxMem) >> 20),
				"disk_gb": disk, "private_ip": ip, "mac": first(macs), "bridge": bridge}}
		proto := or(p.acc.Protocol, defaultProtocol(m.OS))
		var ports map[int]int
		if mapHost != "" {
			ports = portmap(r.VMID)
		}
		if ports != nil {
			m.MapHost, m.MapRoute, m.MapPorts = mapHost, mapRoute, ports
			if proto != "ssh" && p.acc.Address != "private" {
				o := Opts{"provider_extra": "ssh"}
				if ip != "" && route != "" {
					o["fallback"] = fallback(ip, 0, route, mapHost, ports[22])
				}
				m.Extra = append(m.Extra, Endpoint{Protocol: "ssh", Host: mapHost, Port: ports[22], User: m.User,
					Route: mapRoute, Options: o, Label: "SSH"})
			}
		}
		if p.flag("vnc", false) && proto != "vnc" && proto != "tigervnc" {
			x := Endpoint{Protocol: "tigervnc", Host: ip, User: m.User, Route: route,
				Options: Opts{"provider_extra": "vnc"}, Label: "VNC"}
			if ports != nil && p.acc.Address != "private" {
				if ip != "" && route != "" {
					x.Options["fallback"] = fallback(ip, 0, route, mapHost, ports[5900])
				}
				x.Host, x.Port, x.Route = mapHost, ports[5900], mapRoute
			}
			if x.Host != "" {
				m.Extra = append(m.Extra, x)
			}
		}
		if he != nil {
			cmd := ""
			if r.Type == "lxc" {
				cmd = fmt.Sprintf("%spct enter %d", sudo, r.VMID)
			} else if strings.Contains(cfg.Str("vga"), "serial") {
				cmd = fmt.Sprintf("%sqm terminal %d", sudo, r.VMID)
			}
			if cmd != "" {
				o := Opts{"command": cmd, "provider_extra": "console"}
				if id := he.Options.Str("identity"); id != "" {
					o["identity"] = id
				}
				m.Extra = append(m.Extra, Endpoint{Protocol: "ssh", Host: he.Host, Port: he.Port, User: he.User,
					Credential: he.Credential, Route: or(he.Route, "direct"), Options: o, Label: "Console"})
			}
		}
		ms = append(ms, m)
	}
	return ms, nil
}

type docker struct{ base }

func jsonLines(out string) []Opts {
	var rows []Opts
	for _, l := range strings.Split(out, "\n") {
		l = strings.TrimSpace(l)
		if strings.HasPrefix(l, "{") {
			var o Opts
			if json.Unmarshal([]byte(l), &o) == nil {
				rows = append(rows, o)
			}
		}
	}
	return rows
}

func dockerSalt(img string) string {
	if strings.HasPrefix(img, "sha256:") {
		img = img[7:]
		if len(img) > 12 {
			img = img[:12]
		}
	}
	return img
}

func (d *docker) machine(e Endpoint, m *Machine) *Machine {
	o := Opts{"shell": or(d.opt("shell"), "/bin/sh")}
	if id := e.Options.Str("identity"); id != "" {
		o["identity"] = id
	}
	if d.flag("sudo", false) {
		o["sudo"] = true
	}
	for k, v := range m.Options {
		o[k] = v
	}
	m.OS, m.Protocol, m.Private, m.Port, m.User = "container", "docker", e.Host, e.Port, e.User
	m.Route, m.Credential, m.Options = or(e.Route, "direct"), e.Credential, o
	return m
}

func (d *docker) containers() ([]*Machine, error) {
	if d.opt("host") == "" {
		return nil, errors.New("Choose a Docker host contact.")
	}
	_, e, err := d.host()
	if err != nil {
		return nil, err
	}
	args := []string{"docker", "ps"}
	if d.flag("stopped", true) {
		args = append(args, "-a")
	}
	out, err := d.ssh(append(args, "--no-trunc", "--format", "{{json .}}")...)
	if err != nil {
		return nil, err
	}
	var ms []*Machine
	for _, r := range jsonLines(out) {
		name, _, _ := strings.Cut(r.Str("Names"), ",")
		id := r.Str("ID")
		if name == "" {
			name = id
		}
		ms = append(ms, d.machine(e, &Machine{ExternalID: "container:" + name, Name: name, State: normState(r.Str("State")),
			Options: Opts{"container": name}, Salt: dockerSalt(r.Str("Image")),
			Metadata: map[string]string{"container_id": id, "image": r.Str("Image"), "ports": r.Str("Ports"), "status": r.Str("Status")}}))
	}
	return ms, nil
}

func (d *docker) discover() ([]*Machine, error) {
	ms, err := d.containers()
	if err != nil || !d.flag("images", false) {
		return ms, err
	}
	_, e, _ := d.host()
	out, err := d.ssh("docker", "images", "--format", "{{json .}}")
	if err != nil {
		return nil, err
	}
	seen := map[string]bool{}
	for _, r := range jsonLines(out) {
		repo, tag := r.Str("Repository"), r.Str("Tag")
		ref := r.Str("ID")
		if repo != "" && repo != "<none>" && tag != "<none>" {
			ref = repo + ":" + tag
		}
		if ref == "" || seen[ref] {
			continue
		}
		seen[ref] = true
		ms = append(ms, d.machine(e, &Machine{ExternalID: "image:" + ref, Name: ref, State: "unknown", Template: true,
			Options: Opts{"image": ref, "account": d.acc.ID}, Salt: dockerSalt(ref),
			Metadata: map[string]string{"image_id": r.Str("ID"), "size": r.Str("Size")}}))
	}
	return ms, nil
}

func (d *docker) status() (map[string]string, error) { return statusOf(d.containers()) }

func (d *docker) power(c *Contact, action string) error {
	kind, name, _ := strings.Cut(c.ExternalID, ":")
	if kind != "container" || !nameRe.MatchString(name) {
		return errors.New("Images cannot be powered on or off.")
	}
	verb := map[string]string{"start": "start", "stop": "stop", "reboot": "restart"}[action]
	_, err := d.ssh("docker", verb, name)
	return err
}

func (a *App) startImage(c *Contact, name string) error {
	if len(c.Endpoints) == 0 || !nameRe.MatchString(name) {
		return errors.New("Invalid container name.")
	}
	img := c.Endpoints[0].Options.Str("image")
	if !nameRe.MatchString(img) {
		return errors.New("Invalid image.")
	}
	acc, err := a.account(c.Provider)
	if err != nil {
		return err
	}
	d := &docker{base{a: a, acc: acc}}
	defer d.close()
	if _, err := d.ssh("docker", "run", "-d", "-it", "--name", name, img); err != nil {
		return err
	}
	ms, err := a.discover(acc)
	if err != nil {
		return err
	}
	_, err = a.applyMachines(acc, ms, map[string]bool{"container:" + name: true})
	return err
}
