// Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
// SPDX-License-Identifier: AGPL-3.0-or-later

package core

import (
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/gorilla/websocket"
	"golang.org/x/crypto/ssh"
)

type target struct {
	contact  *Contact
	ep       Endpoint
	host     string
	port     int
	hops     []Hop
	password string
}

func (a *App) timeout() time.Duration {
	t := a.store.settings().Int("timeout", 3)
	if t < 1 {
		t = 3
	}
	return time.Duration(t) * time.Second
}

func webURL(e Endpoint) (string, error) {
	u := e.Options.Str("url")
	if u == "" {
		h, err := validHost(e.Host)
		if err != nil {
			return "", err
		}
		p, err := validPort(e.Port, 443)
		if err != nil {
			return "", err
		}
		u = "https://" + hostPort(h, p) + "/"
	}
	pu, err := url.Parse(u)
	if err != nil || (pu.Scheme != "http" && pu.Scheme != "https") || pu.Hostname() == "" {
		return "", fmt.Errorf("Invalid URL: %s", u)
	}
	return u, nil
}

func (d *data) endpointAddr(e Endpoint) (string, int, error) {
	if e.Protocol == "web" {
		u, err := webURL(e)
		if err != nil {
			return "", 0, err
		}
		pu, _ := url.Parse(u)
		p, _ := strconv.Atoi(pu.Port())
		if p == 0 {
			p = map[string]int{"http": 80, "https": 443}[pu.Scheme]
		}
		return pu.Hostname(), p, nil
	}
	h, err := validHost(e.Host)
	if err != nil {
		return "", 0, err
	}
	if e.Protocol == "ssh" || e.Protocol == "docker" {
		p, err := validPort(d.sshPort(h, e.Port), 22)
		return h, p, err
	}
	p, err := validPort(e.Port, defaultPorts[e.Protocol])
	return h, p, err
}

func describeEndpoint(e Endpoint) string {
	if e.Protocol == "web" && e.Options.Str("url") != "" {
		return e.Options.Str("url")
	}
	if e.Protocol == "docker" {
		return "docker://" + e.Host + "/" + e.Options.Str("container")
	}
	u := ""
	if e.User != "" {
		u = e.User + "@"
	}
	p := ""
	if e.Port != 0 && e.Port != defaultPorts[e.Protocol] {
		p = ":" + strconv.Itoa(e.Port)
	}
	return e.Protocol + "://" + u + e.Host + p
}

func (a *App) targetFor(c *Contact, e Endpoint) (*target, error) {
	t := &target{contact: c}
	var err error
	a.store.read(func(d *data) {
		t.ep = d.resolve(c, e)
		if t.ep.Protocol == "web" && c.prefersIP() {
			if u, e2 := webURL(t.ep); e2 == nil {
				pu, _ := url.Parse(u)
				h := pu.Hostname()
				if !isIP(h) {
					ip := c.PublicIP
					if ip == "" && isPublic(c.Metadata["public_ip"]) {
						ip = c.Metadata["public_ip"]
					}
					if ip == "" {
						ip = resolveIP(d.address(h))
					}
					if ip != "" {
						if p := pu.Port(); p != "" {
							pu.Host = net.JoinHostPort(ip, p)
						} else if strings.Contains(ip, ":") {
							pu.Host = "[" + ip + "]"
						} else {
							pu.Host = ip
						}
						t.ep.Options["url"] = pu.String()
						t.ep.Host = ip
					}
				}
			}
		}
		if t.host, t.port, err = d.endpointAddr(t.ep); err != nil {
			return
		}
		if t.ep.Route != "" {
			r := d.route(t.ep.Route)
			if r == nil {
				err = errors.New("The route for this endpoint no longer exists.")
				return
			}
			t.hops = clone(r.Hops)
		}
		if t.ep.Protocol == "ssh" || t.ep.Protocol == "docker" {
			t.ep.User = d.sshUser(t.host, t.ep.User)
		}
	})
	if err != nil {
		return nil, err
	}
	t.password = a.store.keys.get(t.ep.Credential)
	return t, nil
}

func reachable(addr string, timeout time.Duration) bool {
	c, err := net.DialTimeout("tcp", addr, timeout)
	if err != nil {
		return false
	}
	c.Close()
	return true
}

func (a *App) target(c *Contact, index int) (*target, error) {
	if len(c.Endpoints) == 0 {
		return nil, fmt.Errorf("%s has no endpoints.", c.Name)
	}
	if index < 0 || index >= len(c.Endpoints) {
		return nil, errors.New("No such endpoint.")
	}
	e := c.Endpoints[index]
	t, err := a.targetFor(c, e)
	if err != nil {
		return nil, err
	}
	if len(t.hops) > 0 {
		return t, nil
	}
	if alt := t.ep.Options.Str("alt_host"); alt != "" && t.ep.Protocol == "rdp" {
		if reachable(hostPort(a.addr(alt), t.port), a.timeout()) {
			t.host = alt
			return t, nil
		}
	}
	if fb, ok := t.ep.Options["fallback"].(map[string]any); ok {
		o := Opts(fb)
		mapped, _ := o["mapped"].([]any)
		if len(mapped) == 2 && fmt.Sprint(mapped[0]) == e.Host && fmt.Sprint(mapped[1]) == strconv.Itoa(e.Port) &&
			o.Str("host") != "" && o.Str("route") != "" && !reachable(hostPort(a.addr(t.host), t.port), a.timeout()) {
			alt := e
			alt.Host, alt.Port, alt.Route = o.Str("host"), o.Int("port", 0), o.Str("route")
			alt.Options = e.Options.Clone()
			delete(alt.Options, "fallback")
			if t2, err := a.targetFor(c, alt); err == nil {
				return t2, nil
			}
		}
	}
	return t, nil
}

func sshIndex(c *Contact) (int, error) {
	first := -1
	for i, e := range c.Endpoints {
		if e.Protocol == "ssh" {
			if e.Options.Str("provider_extra") != "console" {
				return i, nil
			}
			if first < 0 {
				first = i
			}
		}
	}
	if first >= 0 {
		return first, nil
	}
	return 0, fmt.Errorf("%s has no SSH endpoint.", c.Name)
}

func (a *App) sshFor(t *target, password string) (*ssh.Client, error) {
	if password == "" {
		password = t.password
	}
	return a.sshClient(a.dialer(t.hops, 10*time.Second),
		sshTarget{t.host, t.ep.User, password, t.ep.Options.Str("identity"), t.port}, 20*time.Second)
}

func (a *App) runOn(c *Contact, cmd string, timeout time.Duration) (string, error) {
	i, err := sshIndex(c)
	if err != nil {
		return "", err
	}
	t, err := a.target(c, i)
	if err != nil {
		return "", err
	}
	cl, err := a.sshFor(t, "")
	if err != nil {
		return "", err
	}
	defer cl.Close()
	return runSSH(cl, cmd, nil, timeout)
}

func (a *App) logStart(t *target) func(int, string) {
	entry := LogEntry{Contact: t.contact.ID, Name: t.contact.Name, Endpoint: describeEndpoint(t.ep),
		Route: describeRoute(t.hops), Started: now()}
	a.store.update(func(d *data) error {
		if c := d.contact(t.contact.ID); c != nil {
			c.LastUsed = entry.Started
		}
		d.addLog(entry)
		return nil
	})
	return func(status int, detail string) {
		a.store.update(func(d *data) error {
			for i := len(d.Log) - 1; i >= 0; i-- {
				if d.Log[i].Started == entry.Started && d.Log[i].Contact == entry.Contact {
					d.Log[i].Ended, d.Log[i].Status, d.Log[i].Detail = now(), status, detail
					break
				}
			}
			return nil
		})
	}
}

// tunnel exposes a routed destination on a local port for external clients.
type tunnel struct {
	ID      string  `json:"id"`
	Name    string  `json:"name"`
	Local   string  `json:"local"`
	Dest    string  `json:"dest"`
	Started float64 `json:"started"`
	ln      net.Listener
	close   func()
}

func (a *App) openTunnel(name, listen, dest string, dial dialFunc, extra func()) (*tunnel, error) {
	ln, err := net.Listen("tcp", listen)
	if err != nil {
		return nil, err
	}
	t := &tunnel{ID: newID(), Name: name, Local: ln.Addr().String(), Dest: dest, Started: now(), ln: ln}
	var once sync.Once
	t.close = func() {
		once.Do(func() {
			ln.Close()
			if extra != nil {
				extra()
			}
			a.mu.Lock()
			delete(a.tunnels, t.ID)
			a.mu.Unlock()
		})
	}
	a.mu.Lock()
	a.tunnels[t.ID] = t
	a.mu.Unlock()
	go func() {
		for {
			c, err := ln.Accept()
			if err != nil {
				return
			}
			go func() {
				defer c.Close()
				if dest == "" {
					serveSocks(c, dial)
					return
				}
				up, err := dial(dest)
				if err != nil {
					return
				}
				defer up.Close()
				pipe(c, up)
			}()
		}
	}()
	return t, nil
}

func pipe(a, b net.Conn) {
	done := make(chan struct{}, 2)
	cp := func(dst, src net.Conn) {
		io.Copy(dst, src)
		done <- struct{}{}
	}
	go cp(a, b)
	go cp(b, a)
	<-done
}

func serveSocks(c net.Conn, dial dialFunc) {
	h := make([]byte, 2)
	if _, err := io.ReadFull(c, h); err != nil || h[0] != 5 {
		return
	}
	io.ReadFull(c, make([]byte, h[1]))
	c.Write([]byte{5, 0})
	r := make([]byte, 4)
	if _, err := io.ReadFull(c, r); err != nil || r[1] != 1 {
		return
	}
	var host string
	switch r[3] {
	case 1, 4:
		b := make([]byte, map[byte]int{1: 4, 4: 16}[r[3]])
		io.ReadFull(c, b)
		host = net.IP(b).String()
	case 3:
		l := make([]byte, 1)
		io.ReadFull(c, l)
		b := make([]byte, l[0])
		io.ReadFull(c, b)
		host = string(b)
	default:
		return
	}
	p := make([]byte, 2)
	io.ReadFull(c, p)
	up, err := dial(hostPort(host, int(binary.BigEndian.Uint16(p))))
	if err != nil {
		c.Write([]byte{5, 5, 0, 1, 0, 0, 0, 0, 0, 0})
		return
	}
	defer up.Close()
	c.Write([]byte{5, 0, 0, 1, 0, 0, 0, 0, 0, 0})
	pipe(c, up)
}

func (a *App) startForward(f *Forward) (*tunnel, error) {
	c, err := a.store.contact(f.Contact)
	if err != nil {
		return nil, err
	}
	i, err := sshIndex(c)
	if err != nil {
		return nil, err
	}
	t, err := a.target(c, i)
	if err != nil {
		return nil, err
	}
	parts := strings.Split(f.Spec, ":")
	listen, dest := "", ""
	switch f.Kind {
	case "L":
		switch len(parts) {
		case 3:
			listen, dest = "127.0.0.1:"+parts[0], parts[1]+":"+parts[2]
		case 4:
			listen, dest = parts[0]+":"+parts[1], parts[2]+":"+parts[3]
		default:
			return nil, fmt.Errorf("Invalid port forward: %s", f.Spec)
		}
	case "D":
		switch len(parts) {
		case 1:
			listen = "127.0.0.1:" + parts[0]
		case 2:
			listen = f.Spec
		default:
			return nil, fmt.Errorf("Invalid port forward: %s", f.Spec)
		}
	default:
		return nil, errors.New("Only local and dynamic forwards are supported on mobile.")
	}
	cl, err := a.sshFor(t, "")
	if err != nil {
		return nil, err
	}
	name := f.Name
	if name == "" {
		name = c.Name
	}
	tn, err := a.openTunnel(name, listen, dest, func(addr string) (net.Conn, error) { return cl.Dial("tcp", addr) },
		func() { cl.Close() })
	if err != nil {
		cl.Close()
		return nil, err
	}
	go func() { cl.Wait(); tn.close() }()
	return tn, nil
}

// externalURL builds a link that hands the connection to another app.
func (a *App) externalURL(t *target) (map[string]any, error) {
	host, port := a.addr(t.host), t.port
	out := map[string]any{}
	if len(t.hops) > 0 {
		tn, err := a.openTunnel(t.contact.Name, "127.0.0.1:0", hostPort(host, port), a.dialer(t.hops, 10*time.Second), nil)
		if err != nil {
			return nil, err
		}
		h, p, _ := net.SplitHostPort(tn.Local)
		host = h
		port, _ = strconv.Atoi(p)
		out["tunnel"] = tn.ID
	}
	s := a.store.settings()
	hp := hostPort(host, port)
	user := t.ep.User
	var link string
	switch t.ep.Protocol {
	case "web":
		u, _ := webURL(t.ep)
		pu, _ := url.Parse(u)
		if pu.Hostname() != host {
			pu.Host = hp
		}
		link = pu.String()
	case "rdp":
		if tpl := s.Str("rdp_client"); tpl != "" {
			link = fillTemplate(tpl, host, port, user)
		} else {
			link = "rdp://full%20address=s:" + url.PathEscape(hp)
			if user != "" {
				if dm := t.ep.Options.Str("domain"); dm != "" {
					user = dm + "\\" + user
				}
				link += "&username=s:" + url.QueryEscape(user)
			}
		}
	case "vnc", "tigervnc":
		if tpl := s.Str("vnc_client"); tpl != "" {
			link = fillTemplate(tpl, host, port, user)
		} else {
			link = "vnc://" + hp
		}
	case "spice":
		link = fillTemplate(or(s.Str("vnc_client"), "spice://{host}:{port}"), host, port, user)
	case "ssh":
		link = fillTemplate(or(s.Str("ssh_client"), "ssh://{user}@{host}:{port}"), host, port, user)
	default:
		return nil, fmt.Errorf("%s connections are not supported on mobile.", t.ep.Protocol)
	}
	out["url"] = link
	out["address"] = hp
	out["has_password"] = t.password != ""
	return out, nil
}

func or(a, b string) string {
	if a != "" {
		return a
	}
	return b
}

func fillTemplate(tpl, host string, port int, user string) string {
	return strings.NewReplacer("{host}", host, "{port}", strconv.Itoa(port), "{user}", url.PathEscape(user)).Replace(tpl)
}

// terminal sessions

type termSession struct {
	id     string
	t      *target
	cl     *ssh.Client
	cmd    string
	mu     sync.Mutex
	ws     *websocket.Conn
	sess   *ssh.Session
	stdin  io.WriteCloser
	buf    []byte
	closed bool
	end    func(int, string)
}

func (a *App) openTerminal(t *target, password string, sudo bool) (*termSession, error) {
	cmd := t.ep.Options.Str("command")
	switch t.ep.Protocol {
	case "docker":
		name := t.ep.Options.Str("container")
		shell := or(t.ep.Options.Str("shell"), "/bin/sh")
		if !nameRe.MatchString(name) || !nameRe.MatchString(strings.TrimLeft(shell, "/")) {
			return nil, errors.New("Invalid container.")
		}
		args := []string{"docker", "exec", "-it"}
		if u := t.ep.Options.Str("exec_user"); u != "" {
			if _, err := validUser(u); err != nil {
				return nil, err
			}
			args = append(args, "-u", u)
		}
		cmd = shellJoin(append(args, name, shell)...)
	case "ssh":
		if sudo {
			if cmd != "" {
				cmd = "sudo -i -- sh -c " + shellQuote(cmd)
			} else {
				cmd = "if command -v sudo >/dev/null 2>&1; then exec sudo -i; else exec doas -s; fi"
			}
		}
	default:
		return nil, errors.New("This endpoint is not a terminal.")
	}
	cl, err := a.sshFor(t, password)
	if err != nil {
		return nil, err
	}
	ts := &termSession{id: newID(), t: t, cl: cl, cmd: cmd, end: a.logStart(t)}
	a.mu.Lock()
	a.terms[ts.id] = ts
	a.mu.Unlock()
	time.AfterFunc(60*time.Second, func() {
		ts.mu.Lock()
		idle := ts.sess == nil
		ts.mu.Unlock()
		if idle {
			a.closeTerm(ts)
		}
	})
	return ts, nil
}

func (a *App) closeTerm(ts *termSession) {
	ts.mu.Lock()
	if ts.closed {
		ts.mu.Unlock()
		return
	}
	ts.closed = true
	ws := ts.ws
	ts.mu.Unlock()
	ts.cl.Close()
	if ws != nil {
		ws.Close()
	}
	a.mu.Lock()
	delete(a.terms, ts.id)
	a.mu.Unlock()
	ts.end(0, "")
}

var upgrader = websocket.Upgrader{CheckOrigin: func(r *http.Request) bool {
	o := r.Header.Get("Origin")
	return o == "" || o == "http://"+r.Host
}}

type termMsg struct {
	Type string `json:"type"`
	Data string `json:"data"`
	Cols int    `json:"cols"`
	Rows int    `json:"rows"`
}

func (a *App) serveTerm(w http.ResponseWriter, r *http.Request) {
	a.mu.Lock()
	ts := a.terms[r.URL.Query().Get("id")]
	a.mu.Unlock()
	if ts == nil {
		http.Error(w, "no such session", 404)
		return
	}
	ws, err := upgrader.Upgrade(w, r, nil)
	if err != nil {
		return
	}
	defer ws.Close()
	cols, _ := strconv.Atoi(r.URL.Query().Get("cols"))
	rows, _ := strconv.Atoi(r.URL.Query().Get("rows"))
	if cols <= 0 || rows <= 0 {
		cols, rows = 80, 24
	}
	ts.mu.Lock()
	if ts.ws != nil {
		ts.ws.Close()
	}
	ts.ws = ws
	if len(ts.buf) > 0 {
		ws.WriteMessage(websocket.BinaryMessage, ts.buf)
	}
	start := ts.sess == nil
	ts.mu.Unlock()
	if start {
		if err := a.startShell(ts, cols, rows); err != nil {
			ws.WriteMessage(websocket.BinaryMessage, []byte(err.Error()+"\r\n"))
			a.closeTerm(ts)
			return
		}
	} else {
		ts.sess.WindowChange(rows, cols)
	}
	for {
		_, b, err := ws.ReadMessage()
		if err != nil {
			break
		}
		var m termMsg
		if json.Unmarshal(b, &m) != nil {
			continue
		}
		switch m.Type {
		case "input":
			ts.stdin.Write([]byte(m.Data))
		case "resize":
			if m.Cols > 0 && m.Rows > 0 {
				ts.sess.WindowChange(m.Rows, m.Cols)
			}
		}
	}
	ts.mu.Lock()
	if ts.ws == ws {
		ts.ws = nil
	}
	ts.mu.Unlock()
	time.AfterFunc(5*time.Minute, func() {
		ts.mu.Lock()
		idle := ts.ws == nil
		ts.mu.Unlock()
		if idle {
			a.closeTerm(ts)
		}
	})
}

type termWriter struct{ ts *termSession }

func (w termWriter) Write(p []byte) (int, error) {
	ts := w.ts
	ts.mu.Lock()
	defer ts.mu.Unlock()
	ts.buf = append(ts.buf, p...)
	if len(ts.buf) > 256<<10 {
		ts.buf = append([]byte(nil), ts.buf[len(ts.buf)-256<<10:]...)
	}
	if ts.ws != nil {
		ts.ws.SetWriteDeadline(time.Now().Add(10 * time.Second))
		if err := ts.ws.WriteMessage(websocket.BinaryMessage, p); err != nil {
			ts.ws.Close()
			ts.ws = nil
		}
	}
	return len(p), nil
}

func (a *App) startShell(ts *termSession, cols, rows int) error {
	s, err := ts.cl.NewSession()
	if err != nil {
		return err
	}
	if err := s.RequestPty("xterm-256color", rows, cols, ssh.TerminalModes{ssh.ECHO: 1, ssh.IUTF8: 1}); err != nil {
		s.Close()
		return err
	}
	s.Setenv("LANG", "en_US.UTF-8")
	in, err := s.StdinPipe()
	if err != nil {
		s.Close()
		return err
	}
	s.Stdout, s.Stderr = termWriter{ts}, termWriter{ts}
	ts.mu.Lock()
	ts.sess, ts.stdin = s, in
	ts.mu.Unlock()
	if ts.cmd != "" {
		err = s.Start(ts.cmd)
	} else {
		err = s.Shell()
	}
	if err != nil {
		return err
	}
	go func() {
		s.Wait()
		a.closeTerm(ts)
	}()
	return nil
}
