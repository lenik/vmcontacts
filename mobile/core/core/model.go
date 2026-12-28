// Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
// SPDX-License-Identifier: AGPL-3.0-or-later

package core

import (
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"net"
	"regexp"
	"strconv"
	"strings"
	"time"
)

type Opts map[string]any

func (o Opts) Str(k string) string {
	switch v := o[k].(type) {
	case string:
		return v
	case nil:
		return ""
	case float64:
		return strconv.FormatFloat(v, 'f', -1, 64)
	default:
		return fmt.Sprint(v)
	}
}

func (o Opts) Bool(k string, def bool) bool {
	switch v := o[k].(type) {
	case bool:
		return v
	case string:
		if v == "" {
			return def
		}
		return v == "1" || v == "true" || v == "yes" || v == "on"
	case float64:
		return v != 0
	}
	return def
}

func (o Opts) Int(k string, def int) int {
	switch v := o[k].(type) {
	case float64:
		return int(v)
	case int:
		return v
	case string:
		if n, err := strconv.Atoi(v); err == nil {
			return n
		}
	}
	return def
}

func (o Opts) Clone() Opts {
	n := Opts{}
	for k, v := range o {
		n[k] = v
	}
	return n
}

type Endpoint struct {
	Protocol   string `json:"protocol"`
	Host       string `json:"host"`
	Port       int    `json:"port"`
	User       string `json:"user"`
	Credential string `json:"credential"`
	Route      string `json:"route"`
	Options    Opts   `json:"options"`
	Label      string `json:"label"`
}

type Contact struct {
	Name        string            `json:"name"`
	ID          string            `json:"id"`
	Description string            `json:"description"`
	Icon        string            `json:"icon"`
	OS          string            `json:"os"`
	Group       string            `json:"group"`
	Tags        []string          `json:"tags"`
	Metadata    map[string]string `json:"metadata"`
	Endpoints   []Endpoint        `json:"endpoints"`
	Provider    string            `json:"provider"`
	ExternalID  string            `json:"external_id"`
	Favorite    bool              `json:"favorite"`
	LastUsed    float64           `json:"last_used"`
	Monitor     *bool             `json:"monitor"`
	Template    bool              `json:"template"`
	Stale       bool              `json:"stale"`
	State       string            `json:"state"`
	StateTime   float64           `json:"state_time"`
	Latency     float64           `json:"latency"`
	PublicIP    string            `json:"public_ip"`
	Geo         map[string]string `json:"geo"`
	PreferIP    *bool             `json:"prefer_ip"`
	Synced      Opts              `json:"synced"`
}

type Group struct {
	Name        string            `json:"name"`
	ID          string            `json:"id"`
	Parent      string            `json:"parent"`
	Icon        string            `json:"icon"`
	Defaults    Opts              `json:"defaults"`
	Query       string            `json:"query"`
	Kind        string            `json:"kind"`
	Description string            `json:"description"`
	Color       string            `json:"color"`
	Tags        []string          `json:"tags"`
	Metadata    map[string]string `json:"metadata"`
	Order       int               `json:"order"`
	Sort        string            `json:"sort"`
}

type Hop struct {
	Kind       string `json:"kind"`
	Host       string `json:"host"`
	Port       int    `json:"port"`
	User       string `json:"user"`
	Credential string `json:"credential"`
	Options    Opts   `json:"options"`
}

type Route struct {
	Name string `json:"name"`
	ID   string `json:"id"`
	Hops []Hop  `json:"hops"`
}

type Account struct {
	Name       string `json:"name"`
	Kind       string `json:"kind"`
	ID         string `json:"id"`
	Options    Opts   `json:"options"`
	Credential string `json:"credential"`
	Group      string `json:"group"`
	Address    string `json:"address"`
	Protocol   string `json:"protocol"`
	AutoSync   bool   `json:"auto_sync"`
}

type Forward struct {
	Name    string `json:"name"`
	ID      string `json:"id"`
	Contact string `json:"contact"`
	Kind    string `json:"kind"`
	Spec    string `json:"spec"`
}

// HostAlias maps a short name to an address and SSH settings.
type HostAlias struct {
	Address string `json:"address"`
	Port    int    `json:"port,omitempty"`
	User    string `json:"user,omitempty"`
}

type Backup struct {
	Format   string               `json:"format"`
	Version  int                  `json:"version"`
	Groups   []*Group             `json:"groups"`
	Routes   []*Route             `json:"routes"`
	Accounts []*Account           `json:"accounts"`
	Contacts []*Contact           `json:"contacts"`
	Forwards []*Forward           `json:"forwards"`
	Settings Opts                 `json:"settings"`
	Icons    map[string]string    `json:"icons"`
	Hosts    map[string]HostAlias `json:"hosts,omitempty"`
}

type LogEntry struct {
	Contact  string  `json:"contact"`
	Name     string  `json:"name"`
	Endpoint string  `json:"endpoint"`
	Route    string  `json:"route"`
	Started  float64 `json:"started"`
	Ended    float64 `json:"ended,omitempty"`
	Status   int     `json:"status"`
	Detail   string  `json:"detail,omitempty"`
}

type Sample struct {
	Time    float64 `json:"t"`
	State   string  `json:"s"`
	Latency float64 `json:"l"`
}

func newID() string {
	b := make([]byte, 16)
	rand.Read(b)
	return hex.EncodeToString(b)
}

func now() float64 { return float64(time.Now().UnixMilli()) / 1000 }

func clone[T any](v T) T {
	b, _ := json.Marshal(v)
	var out T
	json.Unmarshal(b, &out)
	return out
}

func (c *Contact) normalize() {
	if c.ID == "" {
		c.ID = newID()
	}
	if c.OS == "" {
		c.OS = "linux"
	}
	if c.State == "" {
		c.State = "unknown"
	}
	if c.Tags == nil {
		c.Tags = []string{}
	}
	if c.Metadata == nil {
		c.Metadata = map[string]string{}
	}
	if c.Geo == nil {
		c.Geo = map[string]string{}
	}
	if c.Synced == nil {
		c.Synced = Opts{}
	}
	if c.Endpoints == nil {
		c.Endpoints = []Endpoint{}
	}
	for i := range c.Endpoints {
		if c.Endpoints[i].Options == nil {
			c.Endpoints[i].Options = Opts{}
		}
		if c.Endpoints[i].Protocol == "" {
			c.Endpoints[i].Protocol = "ssh"
		}
	}
}

func (g *Group) normalize() {
	if g.ID == "" {
		g.ID = newID()
	}
	if g.Kind == "" {
		g.Kind = "folder"
	}
	if g.Defaults == nil {
		g.Defaults = Opts{}
	}
	if g.Tags == nil {
		g.Tags = []string{}
	}
	if g.Metadata == nil {
		g.Metadata = map[string]string{}
	}
}

func (r *Route) normalize() {
	if r.ID == "" {
		r.ID = newID()
	}
	if r.Hops == nil {
		r.Hops = []Hop{}
	}
	for i := range r.Hops {
		if r.Hops[i].Options == nil {
			r.Hops[i].Options = Opts{}
		}
	}
}

func (a *Account) normalize() {
	if a.ID == "" {
		a.ID = newID()
	}
	if a.Options == nil {
		a.Options = Opts{}
	}
	if a.Address == "" {
		a.Address = "auto"
	}
}

var defaultPorts = map[string]int{"ssh": 22, "rdp": 3389, "vnc": 5900, "tigervnc": 5900, "spice": 5900, "docker": 22, "web": 443}

func defaultProtocol(osName string) string {
	switch osName {
	case "windows":
		return "rdp"
	case "macos":
		return "vnc"
	case "container":
		return "docker"
	}
	return "ssh"
}

var (
	hostRe = regexp.MustCompile(`^[A-Za-z0-9_][A-Za-z0-9_.-]{0,252}$`)
	userRe = regexp.MustCompile(`^[A-Za-z0-9_][A-Za-z0-9_.@\\$-]{0,127}$`)
	nameRe = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9_.:/@-]{0,254}$`)
)

func validHost(v string) (string, error) {
	v = strings.TrimSpace(v)
	if strings.HasPrefix(v, "[") && strings.HasSuffix(v, "]") {
		v = v[1 : len(v)-1]
	}
	if strings.Contains(v, ":") {
		if net.ParseIP(v) != nil {
			return v, nil
		}
	} else if hostRe.MatchString(v) {
		return v, nil
	}
	return "", fmt.Errorf("Invalid host: %s", v)
}

func validUser(v string) (string, error) {
	v = strings.TrimSpace(v)
	if v != "" && !userRe.MatchString(v) {
		return "", fmt.Errorf("Invalid user name: %s", v)
	}
	return v, nil
}

func validPort(p, def int) (int, error) {
	if p == 0 {
		p = def
	}
	if p <= 0 || p > 65535 {
		return 0, fmt.Errorf("Invalid port: %d", p)
	}
	return p, nil
}

func hostPort(h string, p int) string { return net.JoinHostPort(h, strconv.Itoa(p)) }

func parseTarget(text string) (scheme, user, host string, port int, err error) {
	t := strings.TrimSpace(text)
	scheme = "ssh"
	if i := strings.Index(t, "://"); i >= 0 {
		scheme, t = strings.ToLower(t[:i]), t[i+3:]
	}
	t = strings.TrimRight(t, "/")
	if i := strings.LastIndex(t, "@"); i >= 0 {
		user, t = t[:i], t[i+1:]
	}
	ps := ""
	if strings.HasPrefix(t, "[") {
		end := strings.Index(t, "]")
		if end < 0 {
			err = fmt.Errorf("Invalid host: %s", text)
			return
		}
		host, ps = t[1:end], strings.TrimPrefix(t[end+1:], ":")
	} else if strings.Count(t, ":") == 1 {
		host, ps, _ = strings.Cut(t, ":")
	} else {
		host = t
	}
	if ps != "" {
		n, e := strconv.Atoi(ps)
		if e != nil {
			err = fmt.Errorf("Invalid port: %s", ps)
			return
		}
		if port, err = validPort(n, 0); err != nil {
			return
		}
	}
	if user, err = validUser(user); err != nil {
		return
	}
	host, err = validHost(host)
	return
}

func shellQuote(s string) string {
	if s != "" && regexp.MustCompile(`^[A-Za-z0-9_@%+=:,./-]+$`).MatchString(s) {
		return s
	}
	return "'" + strings.ReplaceAll(s, "'", `'"'"'`) + "'"
}

func shellJoin(args ...string) string {
	out := make([]string, len(args))
	for i, a := range args {
		out[i] = shellQuote(a)
	}
	return strings.Join(out, " ")
}

func contains(list []string, v string) bool {
	for _, x := range list {
		if x == v {
			return true
		}
	}
	return false
}

func isIP(v string) bool { return net.ParseIP(strings.Trim(v, "[]")) != nil }

func isPublic(v string) bool {
	ip := net.ParseIP(strings.Trim(v, "[]"))
	if ip == nil || !ip.IsGlobalUnicast() || ip.IsPrivate() {
		return false
	}
	if v4 := ip.To4(); v4 != nil && v4[0] == 100 && v4[1]&0xc0 == 64 {
		return false
	}
	return true
}

func (c *Contact) publicIP() string {
	if c.PublicIP != "" {
		return c.PublicIP
	}
	if m := c.Metadata["public_ip"]; isPublic(m) {
		return m
	}
	return c.Geo["ip"]
}

func (c *Contact) prefersIP() bool {
	if c.PreferIP != nil {
		return *c.PreferIP
	}
	return strings.EqualFold(c.Geo["code"], "CN")
}

func (c *Contact) regionText() string {
	var parts []string
	for _, k := range []string{"country", "region", "city"} {
		if v := c.Geo[k]; v != "" && !contains(parts, v) {
			parts = append(parts, v)
		}
	}
	return strings.Join(parts, ", ")
}
