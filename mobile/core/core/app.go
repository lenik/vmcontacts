// Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
// SPDX-License-Identifier: AGPL-3.0-or-later

package core

import (
	"context"
	"embed"
	"encoding/json"
	"errors"
	"io"
	"io/fs"
	"net"
	"net/http"
	"os"
	"path"
	"strings"
	"sync"
	"time"
)

//go:embed web
var webFS embed.FS

// App is the mobile runtime: SQLite-equivalent JSON store, SSH, tunnels and HTTP.
type App struct {
	store   *Store
	mu      sync.Mutex
	khMu    sync.Mutex
	probeMu sync.Mutex
	geoMu   sync.Mutex
	terms   map[string]*termSession
	files   map[string]*fileSession
	tunnels map[string]*tunnel
	alerts  []map[string]string
	seen    time.Time
	stop    chan struct{}
	ln      net.Listener
	srv     *http.Server
	origin  string
}

// Open creates or loads a data directory. key may be empty.
func Open(dir string, key []byte) (*App, error) {
	st, err := openStore(dir, key)
	if err != nil {
		return nil, err
	}
	a := &App{
		store:   st,
		terms:   map[string]*termSession{},
		files:   map[string]*fileSession{},
		tunnels: map[string]*tunnel{},
		stop:    make(chan struct{}),
		seen:    time.Now(),
	}
	go a.monitorLoop()
	go a.detectGeo()
	return a, nil
}

// Addr is the local HTTP origin, empty until Listen.
func (a *App) Addr() string {
	a.mu.Lock()
	defer a.mu.Unlock()
	return a.origin
}

// Touch records that the UI is in the foreground so monitoring stays active.
func (a *App) Touch() {
	a.mu.Lock()
	a.seen = time.Now()
	a.mu.Unlock()
}

// Listen binds 127.0.0.1 and serves the API plus the xterm page.
func (a *App) Listen() (string, error) {
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		return "", err
	}
	mux := http.NewServeMux()
	mux.HandleFunc("/api", a.handleAPI)
	mux.HandleFunc("/term", a.serveTerm)
	sub, _ := fs.Sub(webFS, "web")
	mux.Handle("/web/", http.StripPrefix("/web/", http.FileServer(http.FS(sub))))
	mux.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/" || r.URL.Path == "/index.html" {
			http.Redirect(w, r, "/web/term.html", http.StatusFound)
			return
		}
		http.NotFound(w, r)
	})
	a.mu.Lock()
	a.ln, a.srv, a.origin = ln, &http.Server{Handler: mux}, "http://"+ln.Addr().String()
	origin := a.origin
	a.mu.Unlock()
	go a.srv.Serve(ln)
	return origin, nil
}

// Close stops the HTTP server and background loops.
func (a *App) Close() {
	select {
	case <-a.stop:
	default:
		close(a.stop)
	}
	a.mu.Lock()
	srv, terms, files, tunnels := a.srv, a.terms, a.files, a.tunnels
	a.terms, a.files, a.tunnels = map[string]*termSession{}, map[string]*fileSession{}, map[string]*tunnel{}
	a.mu.Unlock()
	if srv != nil {
		ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
		srv.Shutdown(ctx)
		cancel()
	}
	for _, t := range terms {
		a.closeTerm(t)
	}
	for id := range files {
		a.closeFiles(id)
	}
	for _, t := range tunnels {
		t.close()
	}
}

type apiReq struct {
	Op   string          `json:"op"`
	Args json.RawMessage `json:"args"`
}

func (a *App) handleAPI(w http.ResponseWriter, r *http.Request) {
	a.Touch()
	if r.Method != http.MethodPost {
		http.Error(w, "POST only", 405)
		return
	}
	body, err := io.ReadAll(io.LimitReader(r.Body, 8<<20))
	if err != nil {
		http.Error(w, err.Error(), 400)
		return
	}
	var req apiReq
	if json.Unmarshal(body, &req) != nil || req.Op == "" {
		http.Error(w, "invalid request", 400)
		return
	}
	out, err := a.dispatch(req.Op, req.Args)
	w.Header().Set("Content-Type", "application/json")
	if err != nil {
		w.WriteHeader(400)
		json.NewEncoder(w).Encode(map[string]any{"error": err.Error(), "kind": errKind(err)})
		return
	}
	if out == nil {
		out = map[string]any{"ok": true}
	}
	json.NewEncoder(w).Encode(out)
}

func errKind(err error) string {
	var hk *HostKeyError
	if errors.As(err, &hk) {
		b, _ := json.Marshal(hk)
		return "hostkey:" + string(b)
	}
	var ae *AuthError
	if errors.As(err, &ae) {
		return "auth"
	}
	if errors.Is(err, errSudo) {
		return "sudo"
	}
	return ""
}

func (a *App) dispatch(op string, raw json.RawMessage) (any, error) {
	arg := func(v any) error { return json.Unmarshal(raw, v) }
	switch op {
	case "snapshot":
		return a.snapshot(), nil
	case "settings":
		var o Opts
		if err := arg(&o); err != nil {
			return nil, err
		}
		return nil, a.store.update(func(d *data) error {
			for k, v := range o {
				d.Settings[k] = v
			}
			return nil
		})
	case "save_contact":
		var c Contact
		if err := arg(&c); err != nil {
			return nil, err
		}
		c.normalize()
		return map[string]any{"id": c.ID}, a.store.update(func(d *data) error {
			d.Contacts = upsert(d.Contacts, clone(&c), cid)
			return nil
		})
	case "delete_contacts":
		var ids []string
		if err := arg(&ids); err != nil {
			return nil, err
		}
		return nil, a.store.update(func(d *data) error {
			for _, id := range ids {
				d.Contacts = remove(d.Contacts, id, cid)
			}
			return nil
		})
	case "save_group":
		var g Group
		if err := arg(&g); err != nil {
			return nil, err
		}
		g.normalize()
		return map[string]any{"id": g.ID}, a.store.update(func(d *data) error {
			d.Groups = upsert(d.Groups, clone(&g), gid)
			return nil
		})
	case "delete_group":
		var id string
		if err := arg(&id); err != nil {
			return nil, err
		}
		return nil, a.store.update(func(d *data) error {
			d.Groups = remove(d.Groups, id, gid)
			for _, c := range d.Contacts {
				if c.Group == id {
					c.Group = ""
				}
			}
			return nil
		})
	case "save_route":
		var r Route
		if err := arg(&r); err != nil {
			return nil, err
		}
		r.normalize()
		return map[string]any{"id": r.ID}, a.store.update(func(d *data) error {
			d.Routes = upsert(d.Routes, clone(&r), rid)
			return nil
		})
	case "save_account":
		var acc Account
		if err := arg(&acc); err != nil {
			return nil, err
		}
		acc.normalize()
		return map[string]any{"id": acc.ID}, a.store.update(func(d *data) error {
			d.Accounts = upsert(d.Accounts, clone(&acc), aid)
			return nil
		})
	case "connect":
		var in struct {
			ID, Password string
			Index        int
			Sudo, Term   bool
		}
		if err := arg(&in); err != nil {
			return nil, err
		}
		c, err := a.store.contact(in.ID)
		if err != nil {
			return nil, err
		}
		t, err := a.target(c, in.Index)
		if err != nil {
			return nil, err
		}
		if in.Term || t.ep.Protocol == "ssh" || t.ep.Protocol == "docker" {
			ts, err := a.openTerminal(t, in.Password, in.Sudo)
			if err != nil {
				return nil, err
			}
			return map[string]any{"session": ts.id, "ws": a.Addr() + "/term?id=" + ts.id,
				"page": a.Addr() + "/web/term.html?id=" + ts.id}, nil
		}
		return a.externalURL(t)
	case "close_term":
		var id string
		if err := arg(&id); err != nil {
			return nil, err
		}
		a.mu.Lock()
		ts := a.terms[id]
		a.mu.Unlock()
		if ts != nil {
			a.closeTerm(ts)
		}
		return nil, nil
	case "probe":
		var ids []string
		arg(&ids)
		return map[string]any{"changes": a.probe(ids)}, nil
	case "refresh":
		var ids []string
		arg(&ids)
		return map[string]any{"changes": a.refresh(ids)}, nil
	case "alerts":
		a.mu.Lock()
		out := a.alerts
		a.alerts = nil
		a.mu.Unlock()
		if out == nil {
			out = []map[string]string{}
		}
		return map[string]any{"alerts": out}, nil
	case "files_open":
		var in struct {
			ID, Password, Sudo string
			Root               bool
		}
		if err := arg(&in); err != nil {
			return nil, err
		}
		c, err := a.store.contact(in.ID)
		if err != nil {
			return nil, err
		}
		f, err := a.openFiles(c, in.Password, in.Sudo, in.Root)
		if err != nil {
			return nil, err
		}
		return map[string]any{"session": f.id, "home": f.home()}, nil
	case "files_list":
		var in struct{ Session, Path string }
		if err := arg(&in); err != nil {
			return nil, err
		}
		f, err := a.fileSession(in.Session)
		if err != nil {
			return nil, err
		}
		ents, err := f.list(or(in.Path, f.home()))
		return map[string]any{"entries": ents, "path": or(in.Path, f.home())}, err
	case "files_mkdir":
		var in struct{ Session, Path string }
		if err := arg(&in); err != nil {
			return nil, err
		}
		f, err := a.fileSession(in.Session)
		if err != nil {
			return nil, err
		}
		return nil, f.fs.Mkdir(in.Path)
	case "files_rename":
		var in struct{ Session, Src, Dst string }
		if err := arg(&in); err != nil {
			return nil, err
		}
		f, err := a.fileSession(in.Session)
		if err != nil {
			return nil, err
		}
		return nil, f.fs.Rename(in.Src, in.Dst)
	case "files_remove":
		var in struct{ Session, Path string }
		if err := arg(&in); err != nil {
			return nil, err
		}
		f, err := a.fileSession(in.Session)
		if err != nil {
			return nil, err
		}
		return nil, f.remove(in.Path)
	case "files_get":
		var in struct{ Session, Path, Dest string }
		if err := arg(&in); err != nil {
			return nil, err
		}
		f, err := a.fileSession(in.Session)
		if err != nil {
			return nil, err
		}
		return nil, copyRemote(f, in.Path, in.Dest, false)
	case "files_put":
		var in struct{ Session, Path, Src string }
		if err := arg(&in); err != nil {
			return nil, err
		}
		f, err := a.fileSession(in.Session)
		if err != nil {
			return nil, err
		}
		return nil, copyRemote(f, in.Src, in.Path, true)
	case "files_close":
		var id string
		if err := arg(&id); err != nil {
			return nil, err
		}
		a.closeFiles(id)
		return nil, nil
	case "search":
		var q string
		if err := arg(&q); err != nil {
			return nil, err
		}
		var hits []*Contact
		a.store.read(func(d *data) {
			for _, c := range d.Contacts {
				if d.matches(c, q) {
					hits = append(hits, clone(c))
				}
			}
		})
		if hits == nil {
			hits = []*Contact{}
		}
		return map[string]any{"contacts": hits}, nil
	case "import":
		n, err := a.importBackup(raw)
		return map[string]any{"n": n}, err
	case "export":
		return json.RawMessage(a.export()), nil
	case "import_ssh":
		var in struct{ Text, Group string }
		if err := arg(&in); err != nil {
			return nil, err
		}
		n, err := a.importSSHConfig(in.Text, in.Group)
		return map[string]any{"n": n}, err
	case "power":
		var in struct{ ID, Action string }
		if err := arg(&in); err != nil {
			return nil, err
		}
		c, err := a.store.contact(in.ID)
		if err != nil {
			return nil, err
		}
		return nil, a.power(c, in.Action)
	case "discover":
		var id string
		if err := arg(&id); err != nil {
			return nil, err
		}
		acc, err := a.account(id)
		if err != nil {
			return nil, err
		}
		ms, err := a.discover(acc)
		if err != nil {
			return nil, err
		}
		r, err := a.applyMachines(acc, ms, nil)
		return r, err
	case "secret_put":
		var in struct{ Ref, Secret string }
		if err := arg(&in); err != nil {
			return nil, err
		}
		ref, err := a.store.keys.put(in.Secret, in.Ref)
		return map[string]any{"ref": ref}, err
	case "trust_key":
		var line string
		if err := arg(&line); err != nil {
			return nil, err
		}
		return nil, a.trustHostKey(line)
	case "add_key":
		var in struct{ Name, PEM, Passphrase string }
		if err := arg(&in); err != nil {
			return nil, err
		}
		k, err := a.addKey(in.Name, in.PEM, in.Passphrase)
		return k, err
	case "sync_cloud":
		return a.syncCloud()
	case "close_tunnel":
		var id string
		if err := arg(&id); err != nil {
			return nil, err
		}
		a.mu.Lock()
		t := a.tunnels[id]
		a.mu.Unlock()
		if t != nil {
			t.close()
		}
		return nil, nil
	default:
		return nil, errors.New("Unknown operation: " + op)
	}
}

func copyRemote(f *fileSession, from, to string, put bool) error {
	if put {
		in, err := os.Open(from)
		if err != nil {
			return err
		}
		defer in.Close()
		out, err := f.fs.Create(to)
		if err != nil {
			return err
		}
		defer out.Close()
		_, err = io.Copy(out, in)
		return err
	}
	in, err := f.fs.Open(from)
	if err != nil {
		return err
	}
	defer in.Close()
	if err := os.MkdirAll(path.Dir(to), 0o700); err != nil {
		return err
	}
	out, err := os.Create(to)
	if err != nil {
		return err
	}
	defer out.Close()
	_, err = io.Copy(out, in)
	return err
}

func (a *App) snapshot() map[string]any {
	out := map[string]any{}
	a.store.read(func(d *data) {
		out["contacts"] = d.Contacts
		out["groups"] = d.Groups
		out["routes"] = d.Routes
		out["accounts"] = d.Accounts
		out["forwards"] = d.Forwards
		out["settings"] = d.Settings
		out["log"] = d.Log
		out["keys"] = func() []SSHKey {
			ks := make([]SSHKey, len(d.Keys))
			for i, k := range d.Keys {
				ks[i] = k
				ks[i].Secret = ""
			}
			return ks
		}()
		out["rev"] = a.store.rev
	})
	a.mu.Lock()
	tuns := make([]*tunnel, 0, len(a.tunnels))
	for _, t := range a.tunnels {
		tuns = append(tuns, t)
	}
	a.mu.Unlock()
	out["tunnels"] = tuns
	out["origin"] = a.Addr()
	return out
}

// Call is a JSON RPC used by gomobile and tests: op plus a JSON argument.
func (a *App) Call(op, argsJSON string) (string, error) {
	raw := json.RawMessage("null")
	if strings.TrimSpace(argsJSON) != "" {
		raw = json.RawMessage(argsJSON)
	}
	out, err := a.dispatch(op, raw)
	if err != nil {
		return "", err
	}
	if out == nil {
		return `{"ok":true}`, nil
	}
	b, err := json.Marshal(out)
	return string(b), err
}
