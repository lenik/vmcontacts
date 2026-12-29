// Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
// SPDX-License-Identifier: AGPL-3.0-or-later

package core

import (
	"crypto/aes"
	"crypto/cipher"
	"crypto/rand"
	"encoding/base64"
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"sync"
)

type data struct {
	Backup
	Log     []LogEntry          `json:"log"`
	History map[string][]Sample `json:"history"`
	Keys    []SSHKey            `json:"keys"`
}

type SSHKey struct {
	ID     string `json:"id"`
	Name   string `json:"name"`
	Public string `json:"public"`
	Secret string `json:"secret"`
}

type Store struct {
	mu   sync.RWMutex
	dir  string
	d    data
	rev  int
	keys *vault
}

func defaultSettings() Opts {
	return Opts{
		"view": "list", "theme": "", "language": "", "log_connections": true, "monitor": true,
		"interval": 60.0, "timeout": 3.0, "geoip": true, "geoip_online": true, "alerts": true,
		"default_user": "", "font_size": 13.0, "rdp_client": "", "vnc_client": "", "ssh_client": "",
		"cloud_url": "", "cloud_key": "", "cloud_rev": 0.0, "cloud_hash": "", "cloud_insecure": true,
	}
}

func openStore(dir string, key []byte) (*Store, error) {
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return nil, err
	}
	v, err := openVault(dir, key)
	if err != nil {
		return nil, err
	}
	s := &Store{dir: dir, keys: v}
	b, err := os.ReadFile(filepath.Join(dir, "vmcontacts.json"))
	if err == nil {
		if err := json.Unmarshal(b, &s.d); err != nil {
			return nil, err
		}
	} else if !errors.Is(err, os.ErrNotExist) {
		return nil, err
	}
	s.d.fix()
	return s, nil
}

func (d *data) fix() {
	d.Format, d.Version = "vmcontacts", 1
	settings := defaultSettings()
	for k, v := range d.Settings {
		settings[k] = v
	}
	d.Settings = settings
	if d.Icons == nil {
		d.Icons = map[string]string{}
	}
	if d.Hosts == nil {
		d.Hosts = map[string]HostAlias{}
	}
	if d.History == nil {
		d.History = map[string][]Sample{}
	}
	for _, c := range d.Contacts {
		c.normalize()
	}
	for _, g := range d.Groups {
		g.normalize()
	}
	for _, r := range d.Routes {
		r.normalize()
	}
	for _, a := range d.Accounts {
		a.normalize()
	}
	if d.Contacts == nil {
		d.Contacts = []*Contact{}
	}
	if d.Groups == nil {
		d.Groups = []*Group{}
	}
	if d.Routes == nil {
		d.Routes = []*Route{}
	}
	if d.Accounts == nil {
		d.Accounts = []*Account{}
	}
	if d.Forwards == nil {
		d.Forwards = []*Forward{}
	}
}

func writeFile(path string, b []byte) error {
	tmp := path + ".tmp"
	if err := os.WriteFile(tmp, b, 0o600); err != nil {
		return err
	}
	return os.Rename(tmp, path)
}

func (s *Store) saveLocked() error {
	s.rev++
	b, err := json.Marshal(&s.d)
	if err != nil {
		return err
	}
	return writeFile(filepath.Join(s.dir, "vmcontacts.json"), b)
}

func (s *Store) update(fn func(d *data) error) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	if err := fn(&s.d); err != nil {
		return err
	}
	return s.saveLocked()
}

func (s *Store) read(fn func(d *data)) {
	s.mu.RLock()
	defer s.mu.RUnlock()
	fn(&s.d)
}

func (s *Store) settings() (o Opts) {
	s.read(func(d *data) { o = d.Settings.Clone() })
	return
}

func (s *Store) contact(id string) (*Contact, error) {
	var out *Contact
	s.read(func(d *data) {
		if c := d.contact(id); c != nil {
			out = clone(c)
			out.normalize()
		}
	})
	if out == nil {
		return nil, errors.New("No such contact.")
	}
	return out, nil
}

func find[T any](list []*T, id string, key func(*T) string) *T {
	for _, x := range list {
		if key(x) == id {
			return x
		}
	}
	return nil
}

func upsert[T any](list []*T, v *T, key func(*T) string) []*T {
	for i, x := range list {
		if key(x) == key(v) {
			list[i] = v
			return list
		}
	}
	return append(list, v)
}

func remove[T any](list []*T, id string, key func(*T) string) []*T {
	out := list[:0]
	for _, x := range list {
		if key(x) != id {
			out = append(out, x)
		}
	}
	return out
}

func cid(c *Contact) string { return c.ID }
func gid(g *Group) string   { return g.ID }
func rid(r *Route) string   { return r.ID }
func aid(a *Account) string { return a.ID }
func fid(f *Forward) string { return f.ID }

func (d *data) contact(id string) *Contact { return find(d.Contacts, id, cid) }
func (d *data) group(id string) *Group     { return find(d.Groups, id, gid) }
func (d *data) route(id string) *Route     { return find(d.Routes, id, rid) }
func (d *data) account(id string) *Account { return find(d.Accounts, id, aid) }

func (d *data) ancestry(id string) []*Group {
	var out []*Group
	seen := map[string]bool{}
	for id != "" && !seen[id] {
		seen[id] = true
		g := d.group(id)
		if g == nil {
			break
		}
		out = append([]*Group{g}, out...)
		id = g.Parent
	}
	return out
}

func (d *data) groupPath(id string) string {
	var parts []string
	for _, g := range d.ancestry(id) {
		parts = append(parts, g.Name)
	}
	return strings.Join(parts, "/")
}

func (d *data) inherited(id, key string) any {
	chain := d.ancestry(id)
	for i := len(chain) - 1; i >= 0; i-- {
		if v, ok := chain[i].Defaults[key]; ok && v != nil && v != "" {
			return v
		}
	}
	return nil
}

func (d *data) inheritedStr(id, key string) string {
	v, _ := d.inherited(id, key).(string)
	return v
}

func (d *data) ensureGroup(path string) string {
	parent := ""
	for _, name := range strings.Split(path, "/") {
		name = strings.TrimSpace(name)
		if name == "" {
			continue
		}
		found := ""
		for _, g := range d.Groups {
			if g.Parent == parent && g.Name == name {
				found = g.ID
				break
			}
		}
		if found == "" {
			g := &Group{Name: name, Parent: parent}
			g.normalize()
			d.Groups = append(d.Groups, g)
			found = g.ID
		}
		parent = found
	}
	return parent
}

func (d *data) resolve(c *Contact, e Endpoint) Endpoint {
	e.Options = e.Options.Clone()
	if e.User == "" {
		e.User = d.inheritedStr(c.Group, "user")
	}
	if e.Credential == "" {
		e.Credential = d.inheritedStr(c.Group, "credential")
	}
	if e.Route == "" {
		e.Route = d.inheritedStr(c.Group, "route")
	}
	if e.Route == "direct" {
		e.Route = ""
	}
	if e.Protocol == "ssh" && e.Options.Str("identity") == "" {
		if id := d.inheritedStr(c.Group, "identity"); id != "" {
			e.Options["identity"] = id
		}
	}
	return e
}

func (d *data) monitored(c *Contact) bool {
	if c.Template {
		return false
	}
	if c.Monitor != nil {
		return *c.Monitor
	}
	if v, ok := d.inherited(c.Group, "monitor").(bool); ok {
		return v
	}
	return true
}

func (d *data) address(host string) string {
	if a, ok := d.Hosts[host]; ok && a.Address != "" {
		return a.Address
	}
	return host
}

func (d *data) sshPort(host string, port int) int {
	if port != 0 {
		return port
	}
	if a, ok := d.Hosts[host]; ok && a.Port != 0 {
		return a.Port
	}
	return 22
}

func (d *data) sshUser(host, user string) string {
	if user != "" {
		return user
	}
	if a, ok := d.Hosts[host]; ok && a.User != "" {
		return a.User
	}
	if u := d.Settings.Str("default_user"); u != "" {
		return u
	}
	return "root"
}

func (d *data) refs() map[string]bool {
	out := map[string]bool{}
	add := func(r string) {
		if r != "" && !strings.HasPrefix(r, "kdp:") {
			out[r] = true
		}
	}
	for _, c := range d.Contacts {
		for _, e := range c.Endpoints {
			add(e.Credential)
		}
	}
	for _, r := range d.Routes {
		for _, h := range r.Hops {
			add(h.Credential)
		}
	}
	for _, g := range d.Groups {
		add(g.Defaults.Str("credential"))
	}
	for _, a := range d.Accounts {
		add(a.Credential)
	}
	for _, k := range d.Keys {
		add(k.Secret)
	}
	return out
}

func (s *Store) gc() {
	var refs map[string]bool
	s.read(func(d *data) { refs = d.refs() })
	s.keys.retain(refs)
}

func (d *data) ensureRoute(name string, hops []Hop) string {
	want, _ := json.Marshal(hops)
	for _, r := range d.Routes {
		if r.Name == name {
			have, _ := json.Marshal(r.Hops)
			if string(have) == string(want) {
				return r.ID
			}
		}
	}
	r := &Route{Name: name, Hops: hops}
	r.normalize()
	d.Routes = append(d.Routes, r)
	return r.ID
}

func (d *data) addLog(e LogEntry) {
	if !d.Settings.Bool("log_connections", true) {
		return
	}
	d.Log = append(d.Log, e)
	if len(d.Log) > 1000 {
		d.Log = append([]LogEntry(nil), d.Log[len(d.Log)-1000:]...)
	}
}

func (d *data) sample(id string, sm Sample) {
	h := append(d.History[id], sm)
	if len(h) > 120 {
		h = append([]Sample(nil), h[len(h)-120:]...)
	}
	d.History[id] = h
}

// vault keeps secrets encrypted with AES-GCM. The key comes from the
// platform keystore when the host app provides one.
type vault struct {
	mu   sync.Mutex
	path string
	aead cipher.AEAD
	m    map[string]string
}

func openVault(dir string, key []byte) (*vault, error) {
	if len(key) == 0 {
		kp := filepath.Join(dir, "vault.key")
		b, err := os.ReadFile(kp)
		if errors.Is(err, os.ErrNotExist) {
			b = make([]byte, 32)
			rand.Read(b)
			err = writeFile(kp, b)
		}
		if err != nil {
			return nil, err
		}
		key = b
	}
	block, err := aes.NewCipher(key)
	if err != nil {
		return nil, err
	}
	aead, err := cipher.NewGCM(block)
	if err != nil {
		return nil, err
	}
	v := &vault{path: filepath.Join(dir, "vault.json"), aead: aead, m: map[string]string{}}
	if b, err := os.ReadFile(v.path); err == nil {
		json.Unmarshal(b, &v.m)
	}
	return v, nil
}

func (v *vault) flush() error {
	b, _ := json.Marshal(v.m)
	return writeFile(v.path, b)
}

func (v *vault) put(secret, ref string) (string, error) {
	v.mu.Lock()
	defer v.mu.Unlock()
	if ref == "" || strings.HasPrefix(ref, "kdp:") {
		ref = newID()
	}
	nonce := make([]byte, v.aead.NonceSize())
	rand.Read(nonce)
	v.m[ref] = base64.StdEncoding.EncodeToString(v.aead.Seal(nonce, nonce, []byte(secret), []byte(ref)))
	return ref, v.flush()
}

func (v *vault) get(ref string) string {
	if ref == "" {
		return ""
	}
	v.mu.Lock()
	defer v.mu.Unlock()
	b, err := base64.StdEncoding.DecodeString(v.m[ref])
	n := v.aead.NonceSize()
	if err != nil || len(b) < n {
		return ""
	}
	out, err := v.aead.Open(nil, b[:n], b[n:], []byte(ref))
	if err != nil {
		return ""
	}
	return string(out)
}

func (v *vault) retain(refs map[string]bool) {
	v.mu.Lock()
	defer v.mu.Unlock()
	changed := false
	for k := range v.m {
		if !refs[k] {
			delete(v.m, k)
			changed = true
		}
	}
	if changed {
		v.flush()
	}
}

func sortedKeys[V any](m map[string]V) []string {
	out := make([]string, 0, len(m))
	for k := range m {
		out = append(out, k)
	}
	sort.Strings(out)
	return out
}
