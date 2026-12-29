// Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
// SPDX-License-Identifier: AGPL-3.0-or-later

package core

import (
	"bytes"
	"context"
	"crypto/tls"
	"crypto/x509"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"reflect"
	"strconv"
	"strings"
	"time"

	"golang.org/x/crypto/ssh"
)

type Machine struct {
	ExternalID  string            `json:"external_id"`
	Name        string            `json:"name"`
	OS          string            `json:"os"`
	State       string            `json:"state"`
	Public      string            `json:"public"`
	Private     string            `json:"private"`
	User        string            `json:"user"`
	Protocol    string            `json:"protocol"`
	Port        int               `json:"port"`
	Options     Opts              `json:"options"`
	Metadata    map[string]string `json:"metadata"`
	Tags        []string          `json:"tags"`
	Description string            `json:"description"`
	Template    bool              `json:"template"`
	Route       string            `json:"route"`
	Credential  string            `json:"credential"`
	Extra       []Endpoint        `json:"extra"`
	MapHost     string            `json:"map_host,omitempty"`
	MapRoute    string            `json:"map_route,omitempty"`
	MapPorts    map[int]int       `json:"map_ports,omitempty"`
	Salt        string            `json:"salt,omitempty"`
	Hostname    string            `json:"hostname,omitempty"`
}

func (m *Machine) address(pref string) string {
	if m.Hostname != "" && pref != "private" {
		return m.Hostname
	}
	if pref == "private" {
		return or(m.Private, m.Public)
	}
	return or(m.Public, m.Private)
}

type Option struct {
	Key     string `json:"key"`
	Label   string `json:"label"`
	Kind    string `json:"kind"`
	Default any    `json:"default"`
}

type ProviderInfo struct {
	ID      string   `json:"id"`
	Label   string   `json:"label"`
	Options []Option `json:"options"`
	Secret  string   `json:"secret"`
	Actions []string `json:"actions"`
}

type provider interface {
	discover() ([]*Machine, error)
	status() (map[string]string, error)
	power(c *Contact, action string) error
	close()
}

var powerActions = []string{"start", "stop", "reboot"}

func opt(k, l string) Option             { return Option{k, l, "str", ""} }
func optDef(k, l, d string) Option       { return Option{k, l, "str", d} }
func optBool(k, l string, d bool) Option { return Option{k, l, "bool", d} }
func optContact(k, l string) Option      { return Option{k, l, "contact", ""} }

var userOpt = opt("user", "Default user")

var providerInfos = []ProviderInfo{
	{"proxmox", "Proxmox VE", []Option{
		optDef("url", "API URL", "https://localhost:8006"), opt("token_id", "API token ID"),
		optBool("verify", "Verify TLS certificate", true), {"ca_pem", "CA certificate", "text", ""},
		optContact("host", "SSH host contact"), optBool("sudo", "Use sudo", false),
		optBool("via_host", "Connect to guests through the SSH host", true),
		optBool("portmap", "Connect through host port mapping (22xxx SSH, 23xxx RDP)", false),
		opt("portmap_host", "Port mapping host"), optBool("vnc", "Add a TigerVNC connection for each guest", false), userOpt,
	}, "API token secret", powerActions},
	{"docker", "Docker", []Option{optContact("host", "Docker host contact"), optBool("images", "Include images", false),
		optBool("stopped", "Include stopped containers", true), optBool("sudo", "Use sudo", false),
		optDef("shell", "Shell", "/bin/sh")}, "", powerActions},
	{"aws", "AWS EC2", []Option{opt("region", "Region"), opt("access_key", "Access key ID"), userOpt},
		"Access key secret", powerActions},
	{"aliyun", "Aliyun ECS", []Option{opt("region", "Region"), opt("access_key", "Access key ID"), userOpt},
		"Access key secret", powerActions},
	{"gcp", "Google Cloud", []Option{opt("project", "Project"), opt("zone", "Zone"), opt("proxy", "Proxy"),
		opt("ssh_host", "SSH host for gcloud"), optBool("vnc", "Add a TigerVNC connection through SSH", false), userOpt},
		"Service account key (JSON)", powerActions},
	{"openstack", "OpenStack", []Option{opt("auth_url", "Authentication URL"), opt("username", "User name"),
		optDef("domain", "Domain", "Default"), opt("project", "Project"), opt("region", "Region"), userOpt},
		"Password", powerActions},
	{"wireguard", "WireGuard", []Option{opt("networks", "Networks"), {"hosts_text", "Hosts", "text", ""},
		opt("exclude", "Exclude hosts"), optBool("aliases", "Add connections for every alias", false), userOpt}, "", nil},
}

func providerInfo(kind string) *ProviderInfo {
	for i := range providerInfos {
		if providerInfos[i].ID == kind {
			return &providerInfos[i]
		}
	}
	return nil
}

type base struct {
	a      *App
	acc    *Account
	secret string
	cl     *ssh.Client
	http   *http.Client
}

func (b *base) opt(k string) string        { return strings.TrimSpace(b.acc.Options.Str(k)) }
func (b *base) flag(k string, d bool) bool { return b.acc.Options.Bool(k, d) }

func (b *base) close() {
	if b.cl != nil {
		b.cl.Close()
		b.cl = nil
	}
	if b.http != nil {
		b.http.CloseIdleConnections()
	}
}

func (b *base) host() (*Contact, Endpoint, error) {
	c, err := b.a.store.contact(b.opt("host"))
	if err != nil {
		return nil, Endpoint{}, errors.New("The SSH host contact no longer exists.")
	}
	i, err := sshIndex(c)
	if err != nil {
		return nil, Endpoint{}, err
	}
	var e Endpoint
	b.a.store.read(func(d *data) { e = d.resolve(c, c.Endpoints[i]) })
	return c, e, nil
}

func (b *base) ssh(args ...string) (string, error) {
	if b.flag("sudo", false) {
		args = append([]string{"sudo", "-n"}, args...)
	}
	if b.cl == nil {
		c, _, err := b.host()
		if err != nil {
			return "", err
		}
		i, _ := sshIndex(c)
		t, err := b.a.target(c, i)
		if err != nil {
			return "", err
		}
		if b.cl, err = b.a.sshFor(t, ""); err != nil {
			return "", err
		}
	}
	return runSSH(b.cl, shellJoin(args...), nil, 120*time.Second)
}

func (b *base) route(name string, hops []Hop) string {
	var id string
	b.a.store.update(func(d *data) error { id = d.ensureRoute(name, hops); return nil })
	return id
}

func (b *base) existing(ext string) *Contact {
	var out *Contact
	b.a.store.read(func(d *data) {
		for _, c := range d.Contacts {
			if c.Provider == b.acc.ID && c.ExternalID == ext {
				out = clone(c)
				return
			}
		}
	})
	return out
}

func (b *base) client(verify bool, ca, proxy string) (*http.Client, error) {
	if b.http != nil {
		return b.http, nil
	}
	cfg := &tls.Config{InsecureSkipVerify: !verify}
	if ca != "" {
		pool, err := x509.SystemCertPool()
		if err != nil || pool == nil {
			pool = x509.NewCertPool()
		}
		if !pool.AppendCertsFromPEM([]byte(ca)) {
			return nil, errors.New("Cannot load the CA certificate.")
		}
		cfg.RootCAs = pool
	}
	nd := &net.Dialer{Timeout: 15 * time.Second}
	tr := &http.Transport{TLSClientConfig: cfg, Proxy: http.ProxyFromEnvironment,
		DialContext: func(ctx context.Context, n, addr string) (net.Conn, error) {
			h, p, _ := net.SplitHostPort(addr)
			return nd.DialContext(ctx, n, net.JoinHostPort(b.a.addr(h), p))
		}}
	if proxy != "" {
		u, err := url.Parse(proxy)
		if err != nil {
			return nil, err
		}
		tr.Proxy = http.ProxyURL(u)
	}
	b.http = &http.Client{Transport: tr, Timeout: 60 * time.Second}
	return b.http, nil
}

func fetch(cl *http.Client, req *http.Request) ([]byte, http.Header, error) {
	resp, err := cl.Do(req)
	if err != nil {
		var ue *url.Error
		if errors.As(err, &ue) {
			return nil, nil, ue.Err
		}
		return nil, nil, err
	}
	defer resp.Body.Close()
	body, err := io.ReadAll(io.LimitReader(resp.Body, 64<<20))
	if err != nil {
		return nil, nil, err
	}
	if resp.StatusCode >= 400 {
		msg := strings.TrimSpace(string(body))
		if len(msg) > 300 {
			msg = msg[:300]
		}
		return body, resp.Header, &httpError{resp.StatusCode, resp.Status + " " + msg}
	}
	return body, resp.Header, nil
}

type httpError struct {
	code int
	msg  string
}

func (e *httpError) Error() string { return e.msg }

func fetchJSON(cl *http.Client, req *http.Request, out any) error {
	body, _, err := fetch(cl, req)
	if err != nil {
		return err
	}
	if out == nil || len(bytes.TrimSpace(body)) == 0 {
		return nil
	}
	return json.Unmarshal(body, out)
}

func (a *App) provider(acc *Account) (provider, error) {
	b := base{a: a, acc: acc, secret: a.store.keys.get(acc.Credential)}
	switch acc.Kind {
	case "proxmox":
		return &proxmox{base: b}, nil
	case "docker":
		return &docker{b}, nil
	case "aws":
		return &aws{b}, nil
	case "aliyun":
		return &aliyun{b}, nil
	case "gcp":
		return &gcp{base: b}, nil
	case "openstack":
		return &openstack{base: b}, nil
	case "wireguard":
		return &wireguard{b}, nil
	}
	return nil, fmt.Errorf("Unknown provider: %s", acc.Kind)
}

func (a *App) providerStatus(acc *Account) (map[string]string, error) {
	p, err := a.provider(acc)
	if err != nil {
		return nil, err
	}
	defer p.close()
	return p.status()
}

func statusOf(ms []*Machine, err error) (map[string]string, error) {
	if err != nil {
		return nil, err
	}
	out := map[string]string{}
	for _, m := range ms {
		out[m.ExternalID] = m.State
	}
	return out, nil
}

func guessOS(hints ...string) string {
	t := strings.ToLower(strings.Join(hints, " "))
	switch {
	case strings.Contains(t, "mac") || strings.Contains(t, "darwin"):
		return "macos"
	case strings.Contains(t, "win"):
		return "windows"
	}
	for _, pair := range [][2]string{
		{"debian", "debian"}, {"ubuntu", "ubuntu"}, {"centos", "centos"}, {"rocky", "rocky"},
		{"alma", "alma"}, {"fedora", "fedora"}, {"alpine", "alpine"}, {"arch", "arch"},
		{"opensuse", "opensuse"}, {"suse", "suse"}, {"rhel", "redhat"}, {"redhat", "redhat"},
		{"amazon", "amazon"}, {"alinux", "alinux"}, {"anolis", "anolis"}, {"kylin", "kylin"},
		{"openeuler", "openeuler"}, {"openwrt", "openwrt"}, {"freebsd", "freebsd"},
		{"openbsd", "openbsd"}, {"netbsd", "netbsd"}, {"gentoo", "gentoo"}, {"nixos", "nixos"},
		{"void", "void"}, {"kali", "kali"}, {"mint", "mint"}, {"bookworm", "debian"},
		{"bullseye", "debian"}, {"trixie", "debian"}, {"buster", "debian"},
	} {
		if strings.Contains(t, pair[0]) {
			return pair[1]
		}
	}
	if strings.Contains(t, "bsd") {
		return "bsd"
	}
	return "linux"
}

func normState(v string) string {
	switch strings.ToLower(v) {
	case "running", "active", "up", "online":
		return "online"
	case "stopped", "shutoff", "exited", "created", "paused", "suspended", "shelved_offloaded", "shelved":
		return "stopped"
	case "terminated", "error", "dead", "crashed":
		return "offline"
	}
	return "unknown"
}

func words(s string) []string {
	return strings.FieldsFunc(s, func(r rune) bool { return r == ',' || r == ' ' || r == '\n' || r == '\t' })
}

func regions(s string, aliases map[string]string, def string) ([]string, error) {
	list := words(s)
	if len(list) == 0 && def != "" {
		list = []string{def}
	}
	if len(list) == 0 {
		return nil, errors.New("No region is configured.")
	}
	for i, r := range list {
		list[i] = or(aliases[r], r)
		if !hostRe.MatchString(list[i]) {
			return nil, fmt.Errorf("Invalid region: %s", r)
		}
	}
	return list, nil
}

func first(s []string) string {
	if len(s) > 0 {
		return s[0]
	}
	return ""
}

func fallback(host string, port int, route, mapHost string, mapPort int) map[string]any {
	return map[string]any{"host": host, "port": float64(port), "route": route, "mapped": []any{mapHost, float64(mapPort)}}
}

// Import and merge.

func kdpOn(s Opts, m *Machine, proto, cred string) bool {
	return m.Salt != "" && s.Bool("kdp_enabled", false) && cred == "" && (proto == "rdp" || proto == "vnc" || proto == "tigervnc")
}

func fields(acc *Account, m *Machine, s Opts) Opts {
	proto := or(acc.Protocol, or(m.Protocol, defaultProtocol(m.OS)))
	port, opts := 0, Opts{}
	if proto == m.Protocol {
		port, opts = m.Port, m.Options.Clone()
	}
	meta := map[string]string{}
	for k, v := range m.Metadata {
		if v != "" {
			meta[k] = v
		}
	}
	tags := append([]string{}, m.Tags...)
	host, route, cred, user := m.address(acc.Address), m.Route, m.Credential, m.User
	if m.MapHost != "" && acc.Address != "private" && proto != "docker" {
		if mp := m.MapPorts[defaultPorts[proto]]; mp != 0 {
			if host != "" && m.Route != "" {
				opts["fallback"] = fallback(host, port, m.Route, m.MapHost, mp)
			}
			host, port, route = m.MapHost, mp, or(m.MapRoute, "direct")
		}
	}
	if m.Salt != "" && s.Bool("kdp_enabled", false) {
		meta["kdp_salt"] = m.Salt
		if kdpOn(s, m, proto, m.Credential) {
			cred, user = "kdp:"+m.Salt, or(s.Str("kdp_login"), user)
		}
	}
	return clone(Opts{"name": m.Name, "description": m.Description, "os": m.OS, "protocol": proto, "host": host,
		"port": port, "user": user, "options": opts, "metadata": meta, "tags": tags, "route": route, "credential": cred})
}

func extras(m *Machine, s Opts) []Endpoint {
	out := clone(m.Extra)
	for i := range out {
		e := &out[i]
		if e.Options == nil {
			e.Options = Opts{}
		}
		if kdpOn(s, m, e.Protocol, e.Credential) {
			e.Credential, e.User = "kdp:"+m.Salt, or(s.Str("kdp_login"), e.User)
		}
	}
	return out
}

func record(f Opts) Opts {
	r := f.Clone()
	delete(r, "route")
	delete(r, "credential")
	return r
}

func strMap(v any) map[string]string {
	out := map[string]string{}
	m, _ := v.(map[string]any)
	for k := range m {
		out[k] = Opts(m).Str(k)
	}
	return out
}

func strList(v any) []string {
	out := []string{}
	l, _ := v.([]any)
	for _, x := range l {
		out = append(out, fmt.Sprint(x))
	}
	return out
}

func optsOf(v any) Opts {
	m, _ := v.(map[string]any)
	return Opts(m).Clone()
}

func toContact(acc *Account, m *Machine, s Opts) *Contact {
	f := fields(acc, m, s)
	e := Endpoint{Protocol: f.Str("protocol"), Host: f.Str("host"), Port: f.Int("port", 0), User: f.Str("user"),
		Options: optsOf(f["options"]), Route: f.Str("route"), Credential: f.Str("credential")}
	c := &Contact{Name: f.Str("name"), Description: f.Str("description"), OS: f.Str("os"), Group: acc.Group,
		Tags: strList(f["tags"]), Metadata: strMap(f["metadata"]), Endpoints: append([]Endpoint{e}, extras(m, s)...),
		Provider: acc.ID, ExternalID: m.ExternalID, Template: m.Template, State: m.State, Synced: record(f),
		PublicIP: or(m.Public, strMap(f["metadata"])["public_ip"])}
	c.normalize()
	return c
}

func same(a, b any) bool { return reflect.DeepEqual(clone(a), clone(b)) }

func merge(c *Contact, acc *Account, m *Machine, s Opts) {
	old := c.Synced
	f := fields(acc, m, s)
	if f.Str("host") == "" && old.Str("host") != "" {
		f["host"] = old["host"]
	}
	upd := func(cur *string, k string) {
		if v, ok := old[k]; !ok || v == *cur {
			*cur = f.Str(k)
		}
	}
	upd(&c.Name, "name")
	upd(&c.Description, "description")
	upd(&c.OS, "os")
	if len(c.Endpoints) > 0 {
		e := &c.Endpoints[0]
		upd(&e.Protocol, "protocol")
		upd(&e.Host, "host")
		upd(&e.User, "user")
		if _, ok := old["port"]; !ok || old.Int("port", 0) == e.Port {
			e.Port = f.Int("port", 0)
		}
		if v, ok := old["options"]; !ok || same(v, e.Options) {
			e.Options = optsOf(f["options"])
		}
		if r := f.Str("route"); r != "" && e.Host == f.Str("host") {
			e.Route = r
		}
		cred := f.Str("credential")
		switch {
		case strings.HasPrefix(cred, "kdp:"):
			if (e.Credential == "" || strings.HasPrefix(e.Credential, "kdp:")) && e.Protocol == f.Str("protocol") {
				e.Credential = cred
			}
		case cred != "":
			e.Credential = cred
		case strings.HasPrefix(e.Credential, "kdp:"):
			e.Credential = ""
		}
	}
	for _, x := range extras(m, s) {
		tag := x.Options.Str("provider_extra")
		var cur *Endpoint
		for i := range c.Endpoints {
			if c.Endpoints[i].Options.Str("provider_extra") == tag {
				cur = &c.Endpoints[i]
				break
			}
		}
		if cur == nil {
			c.Endpoints = append(c.Endpoints, x)
			continue
		}
		fb, hasFB := x.Options["fallback"]
		if (tag == "ssh" || tag == "vnc") && hasFB {
			cur.Host, cur.Port, cur.Route = x.Host, x.Port, x.Route
			cur.User = or(x.User, cur.User)
			cur.Options["fallback"] = fb
		} else if tag == "vnc" && x.Route != "" && cur.Host == x.Host {
			cur.Route = x.Route
		}
	}
	oldMeta := strMap(old["metadata"])
	for k, v := range strMap(f["metadata"]) {
		if cur, ok := c.Metadata[k]; !ok || cur == oldMeta[k] {
			c.Metadata[k] = v
		}
	}
	oldTags, newTags := strList(old["tags"]), strList(f["tags"])
	removed := strList(old["removed_tags"])
	kept := []string{}
	for _, t := range c.Tags {
		if !contains(oldTags, t) {
			kept = append(kept, t)
		}
	}
	for _, t := range oldTags {
		if !contains(c.Tags, t) {
			removed = append(removed, t)
		}
	}
	gone := []string{}
	for _, t := range newTags {
		if contains(removed, t) {
			gone = append(gone, t)
		} else if !contains(kept, t) {
			kept = append(kept, t)
		}
	}
	c.Tags = kept
	f["removed_tags"] = gone
	c.Synced = clone(record(f))
	c.Stale, c.State, c.Template = false, m.State, m.Template
	if ip := or(m.Public, c.Metadata["public_ip"]); ip != "" {
		c.PublicIP = ip
	}
}

type syncResult struct {
	Added   int `json:"added"`
	Updated int `json:"updated"`
	Stale   int `json:"stale"`
}

func (a *App) discover(acc *Account) ([]*Machine, error) {
	p, err := a.provider(acc)
	if err != nil {
		return nil, err
	}
	defer p.close()
	ms, err := p.discover()
	if err != nil {
		return nil, err
	}
	for _, m := range ms {
		if m.OS == "" {
			m.OS = "linux"
		}
		if m.State == "" {
			m.State = "unknown"
		}
	}
	if ms == nil {
		ms = []*Machine{}
	}
	return ms, nil
}

func (a *App) applyMachines(acc *Account, ms []*Machine, selected map[string]bool) (syncResult, error) {
	var r syncResult
	err := a.store.update(func(d *data) error {
		have := map[string]*Contact{}
		for _, c := range d.Contacts {
			if c.Provider == acc.ID {
				have[c.ExternalID] = c
			}
		}
		seen := map[string]bool{}
		for _, m := range ms {
			seen[m.ExternalID] = true
			if c := have[m.ExternalID]; c != nil {
				merge(c, acc, m, d.Settings)
				r.Updated++
			} else if selected == nil || selected[m.ExternalID] {
				d.Contacts = append(d.Contacts, toContact(acc, m, d.Settings))
				r.Added++
			}
		}
		for ext, c := range have {
			if !seen[ext] && !c.Stale {
				c.Stale = true
				r.Stale++
			}
		}
		return nil
	})
	return r, err
}

func (a *App) account(id string) (*Account, error) {
	var out *Account
	a.store.read(func(d *data) {
		if x := d.account(id); x != nil {
			out = clone(x)
			out.normalize()
		}
	})
	if out == nil {
		return nil, errors.New("No such provider account.")
	}
	return out, nil
}

func (a *App) power(c *Contact, action string) error {
	if !contains(powerActions, action) {
		return fmt.Errorf("Unknown action: %s", action)
	}
	acc, err := a.account(c.Provider)
	if err != nil {
		return err
	}
	p, err := a.provider(acc)
	if err != nil {
		return err
	}
	defer p.close()
	return p.power(c, action)
}

func itoa(n int) string { return strconv.Itoa(n) }
