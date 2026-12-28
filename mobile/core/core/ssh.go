// Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
// SPDX-License-Identifier: AGPL-3.0-or-later

package core

import (
	"bufio"
	"bytes"
	"crypto/ed25519"
	"crypto/rand"
	"encoding/base64"
	"encoding/binary"
	"encoding/pem"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"time"

	"golang.org/x/crypto/ssh"
	"golang.org/x/crypto/ssh/knownhosts"
)

// HostKeyError reports an unknown or changed SSH host key.
type HostKeyError struct {
	Host        string `json:"host"`
	Fingerprint string `json:"fingerprint"`
	Line        string `json:"line"`
	Changed     bool   `json:"changed"`
}

func (e *HostKeyError) Error() string {
	if e.Changed {
		return "The host key of " + e.Host + " has changed."
	}
	return "The host key of " + e.Host + " is unknown."
}

type AuthError struct{ Target string }

func (e *AuthError) Error() string { return "Authentication failed for " + e.Target + "." }

type conn struct {
	net.Conn
	closers []func()
	once    sync.Once
}

func (c *conn) Close() error {
	err := c.Conn.Close()
	c.once.Do(func() {
		for i := len(c.closers) - 1; i >= 0; i-- {
			c.closers[i]()
		}
	})
	return err
}

type dialFunc func(addr string) (net.Conn, error)

func (a *App) addr(host string) (out string) {
	a.store.read(func(d *data) { out = d.address(host) })
	return
}

func direct(timeout time.Duration) dialFunc {
	return func(addr string) (net.Conn, error) { return net.DialTimeout("tcp", addr, timeout) }
}

func (a *App) knownHosts() string { return filepath.Join(a.store.dir, "known_hosts") }

func (a *App) hostKeyCallback(alias string) ssh.HostKeyCallback {
	return func(_ string, remote net.Addr, key ssh.PublicKey) error {
		a.khMu.Lock()
		defer a.khMu.Unlock()
		path := a.knownHosts()
		if _, err := os.Stat(path); err != nil {
			os.WriteFile(path, nil, 0o600)
		}
		cb, err := knownhosts.New(path)
		if err != nil {
			return err
		}
		err = cb(alias, remote, key)
		var ke *knownhosts.KeyError
		if errors.As(err, &ke) {
			return &HostKeyError{Host: alias, Fingerprint: ssh.FingerprintSHA256(key),
				Line: knownhosts.Line([]string{alias}, key), Changed: len(ke.Want) > 0}
		}
		return err
	}
}

func (a *App) trustHostKey(line string) error {
	_, _, _, _, _, err := ssh.ParseKnownHosts([]byte(line + "\n"))
	if err != nil {
		return err
	}
	a.khMu.Lock()
	defer a.khMu.Unlock()
	f, err := os.OpenFile(a.knownHosts(), os.O_APPEND|os.O_CREATE|os.O_WRONLY, 0o600)
	if err != nil {
		return err
	}
	defer f.Close()
	_, err = f.WriteString(strings.TrimSpace(line) + "\n")
	return err
}

func (a *App) forgetHostKey(host string) error {
	a.khMu.Lock()
	defer a.khMu.Unlock()
	b, _ := os.ReadFile(a.knownHosts())
	want := knownhosts.Normalize(host)
	var keep []string
	for _, l := range strings.Split(string(b), "\n") {
		if f := strings.Fields(l); len(f) > 0 && f[0] != want {
			keep = append(keep, l)
		}
	}
	return writeFile(a.knownHosts(), []byte(strings.Join(keep, "\n")+"\n"))
}

func (a *App) hostKeys() []map[string]string {
	a.khMu.Lock()
	defer a.khMu.Unlock()
	b, _ := os.ReadFile(a.knownHosts())
	out := []map[string]string{}
	for _, l := range strings.Split(string(b), "\n") {
		_, hosts, key, _, _, err := ssh.ParseKnownHosts([]byte(l + "\n"))
		if err != nil || len(hosts) == 0 {
			continue
		}
		h := hosts[0]
		if !strings.HasPrefix(h, "[") {
			h += ":22"
		} else {
			h = strings.Replace(strings.TrimPrefix(h, "["), "]:", ":", 1)
		}
		out = append(out, map[string]string{"host": h, "fingerprint": ssh.FingerprintSHA256(key)})
	}
	return out
}

func (a *App) signers(identity string) []ssh.Signer {
	var keys []SSHKey
	a.store.read(func(d *data) { keys = append(keys, d.Keys...) })
	base := filepath.Base(strings.ReplaceAll(identity, "\\", "/"))
	var first, rest []ssh.Signer
	for _, k := range keys {
		s, err := ssh.ParsePrivateKey([]byte(a.store.keys.get(k.Secret)))
		if err != nil {
			continue
		}
		if identity != "" && (k.ID == identity || k.Name == base || k.Name == identity) {
			first = append(first, s)
		} else {
			rest = append(rest, s)
		}
	}
	return append(first, rest...)
}

type sshTarget struct {
	host, user, password, identity string
	port                           int
}

func (a *App) sshClient(dial dialFunc, t sshTarget, timeout time.Duration) (*ssh.Client, error) {
	host, err := validHost(t.host)
	if err != nil {
		return nil, err
	}
	user, err := validUser(t.user)
	if err != nil {
		return nil, err
	}
	port, err := validPort(t.port, 22)
	if err != nil {
		return nil, err
	}
	addr := hostPort(a.addr(host), port)
	raw, err := dial(addr)
	if err != nil {
		return nil, err
	}
	var auth []ssh.AuthMethod
	if signers := a.signers(t.identity); len(signers) > 0 {
		auth = append(auth, ssh.PublicKeys(signers...))
	}
	if t.password != "" {
		auth = append(auth, ssh.Password(t.password), ssh.KeyboardInteractive(
			func(_, _ string, qs []string, _ []bool) ([]string, error) {
				ans := make([]string, len(qs))
				for i := range qs {
					ans[i] = t.password
				}
				return ans, nil
			}))
	}
	var keyErr error
	cb := a.hostKeyCallback(addr)
	cfg := &ssh.ClientConfig{User: user, Auth: auth, Timeout: timeout,
		HostKeyCallback: func(h string, r net.Addr, k ssh.PublicKey) error {
			keyErr = cb(h, r, k)
			return keyErr
		}}
	if algos := a.knownAlgos(addr); len(algos) > 0 {
		cfg.HostKeyAlgorithms = algos
	}
	done := make(chan struct{})
	timer := time.AfterFunc(timeout, func() {
		select {
		case <-done:
		default:
			raw.Close()
		}
	})
	c, chans, reqs, err := ssh.NewClientConn(raw, addr, cfg)
	close(done)
	timer.Stop()
	if err != nil {
		raw.Close()
		if keyErr != nil {
			return nil, keyErr
		}
		if strings.Contains(err.Error(), "unable to authenticate") {
			return nil, &AuthError{user + "@" + host}
		}
		return nil, err
	}
	return ssh.NewClient(c, chans, reqs), nil
}

func (a *App) knownAlgos(addr string) []string {
	a.khMu.Lock()
	b, _ := os.ReadFile(a.knownHosts())
	a.khMu.Unlock()
	want := knownhosts.Normalize(addr)
	var out []string
	for _, l := range strings.Split(string(b), "\n") {
		_, hosts, key, _, _, err := ssh.ParseKnownHosts([]byte(l + "\n"))
		if err != nil || !contains(hosts, want) {
			continue
		}
		if key.Type() == ssh.KeyAlgoRSA {
			out = append(out, ssh.KeyAlgoRSASHA512, ssh.KeyAlgoRSASHA256, ssh.KeyAlgoRSA)
		} else {
			out = append(out, key.Type())
		}
	}
	return out
}

func httpConnect(c net.Conn, dest, user, pass string) error {
	req := "CONNECT " + dest + " HTTP/1.1\r\nHost: " + dest + "\r\n"
	if user != "" {
		req += "Proxy-Authorization: Basic " + base64.StdEncoding.EncodeToString([]byte(user+":"+pass)) + "\r\n"
	}
	if _, err := io.WriteString(c, req+"\r\n"); err != nil {
		return err
	}
	resp, err := http.ReadResponse(bufio.NewReader(&byteReader{c}), nil)
	if err != nil {
		return err
	}
	if resp.StatusCode/100 != 2 {
		return fmt.Errorf("HTTP proxy refused the connection: %s", resp.Status)
	}
	return nil
}

type byteReader struct{ r io.Reader }

func (b *byteReader) Read(p []byte) (int, error) {
	if len(p) > 1 {
		p = p[:1]
	}
	return b.r.Read(p)
}

func socksConnect(c net.Conn, dest, user, pass string) error {
	host, ps, err := net.SplitHostPort(dest)
	if err != nil {
		return err
	}
	port, _ := strconv.Atoi(ps)
	methods := []byte{5, 1, 0}
	if user != "" {
		methods = []byte{5, 2, 0, 2}
	}
	if _, err := c.Write(methods); err != nil {
		return err
	}
	buf := make([]byte, 2)
	if _, err := io.ReadFull(c, buf); err != nil {
		return err
	}
	switch buf[1] {
	case 0:
	case 2:
		msg := append([]byte{1, byte(len(user))}, user...)
		msg = append(append(msg, byte(len(pass))), pass...)
		c.Write(msg)
		if _, err := io.ReadFull(c, buf); err != nil {
			return err
		}
		if buf[1] != 0 {
			return errors.New("SOCKS5 authentication failed.")
		}
	default:
		return errors.New("SOCKS5 proxy rejected the authentication methods.")
	}
	req := []byte{5, 1, 0}
	if ip := net.ParseIP(host); ip != nil {
		if v4 := ip.To4(); v4 != nil {
			req = append(append(req, 1), v4...)
		} else {
			req = append(append(req, 4), ip.To16()...)
		}
	} else {
		req = append(append(req, 3, byte(len(host))), host...)
	}
	req = binary.BigEndian.AppendUint16(req, uint16(port))
	c.Write(req)
	head := make([]byte, 4)
	if _, err := io.ReadFull(c, head); err != nil {
		return err
	}
	if head[1] != 0 {
		return fmt.Errorf("SOCKS5 proxy could not connect (code %d).", head[1])
	}
	n := map[byte]int{1: 4, 4: 16}[head[3]]
	if head[3] == 3 {
		l := make([]byte, 1)
		io.ReadFull(c, l)
		n = int(l[0])
	}
	_, err = io.ReadFull(c, make([]byte, n+2))
	return err
}

// dialer returns a function that reaches addresses through hops.
func (a *App) dialer(hops []Hop, timeout time.Duration) dialFunc {
	dial := direct(timeout)
	for _, h := range hops {
		h, prev := h, dial
		secret := a.store.keys.get(h.Credential)
		switch h.Kind {
		case "ssh":
			var port int
			var user string
			a.store.read(func(d *data) { port, user = d.sshPort(h.Host, h.Port), d.sshUser(h.Host, h.User) })
			t := sshTarget{h.Host, user, secret, h.Options.Str("identity"), port}
			dial = func(addr string) (net.Conn, error) {
				cl, err := a.sshClient(prev, t, timeout+10*time.Second)
				if err != nil {
					return nil, err
				}
				c, err := cl.Dial("tcp", addr)
				if err != nil {
					cl.Close()
					return nil, err
				}
				return &conn{Conn: c, closers: []func(){func() { cl.Close() }}}, nil
			}
		case "http", "socks5":
			def := map[string]int{"http": 8080, "socks5": 1080}[h.Kind]
			port, err := validPort(h.Port, def)
			proxy := hostPort(a.addr(h.Host), port)
			dial = func(addr string) (net.Conn, error) {
				if err != nil {
					return nil, err
				}
				c, e := prev(proxy)
				if e != nil {
					return nil, e
				}
				c.SetDeadline(time.Now().Add(timeout + 10*time.Second))
				if h.Kind == "http" {
					e = httpConnect(c, addr, h.User, secret)
				} else {
					e = socksConnect(c, addr, h.User, secret)
				}
				if e != nil {
					c.Close()
					return nil, e
				}
				c.SetDeadline(time.Time{})
				return c, nil
			}
		default:
			kind := h.Kind
			dial = func(string) (net.Conn, error) { return nil, fmt.Errorf("Unknown route type: %s", kind) }
		}
	}
	return dial
}

func describeRoute(hops []Hop) string {
	var out []string
	for _, h := range hops {
		u := ""
		if h.User != "" {
			u = h.User + "@"
		}
		p := h.Port
		if p == 0 {
			p = map[string]int{"ssh": 22, "http": 8080, "socks5": 1080}[h.Kind]
		}
		out = append(out, h.Kind+"://"+u+hostPort(h.Host, p))
	}
	return strings.Join(out, " > ")
}

func runSSH(cl *ssh.Client, cmd string, stdin []byte, timeout time.Duration) (string, error) {
	s, err := cl.NewSession()
	if err != nil {
		return "", err
	}
	defer s.Close()
	var out, errb bytes.Buffer
	s.Stdout, s.Stderr = &out, &errb
	if stdin != nil {
		s.Stdin = bytes.NewReader(stdin)
	}
	t := time.AfterFunc(timeout, func() { s.Close() })
	defer t.Stop()
	if err := s.Run(cmd); err != nil {
		msg := strings.TrimSpace(errb.String())
		if msg == "" {
			msg = err.Error()
		}
		return out.String(), errors.New(msg)
	}
	return out.String(), nil
}

func (a *App) addKey(name, pemText, passphrase string) (SSHKey, error) {
	var signer ssh.Signer
	var err error
	if strings.TrimSpace(pemText) == "" {
		_, priv, e := ed25519.GenerateKey(rand.Reader)
		if e != nil {
			return SSHKey{}, e
		}
		block, e := ssh.MarshalPrivateKey(priv, name)
		if e != nil {
			return SSHKey{}, e
		}
		pemText = string(pem.EncodeToMemory(block))
		signer, err = ssh.NewSignerFromKey(priv)
	} else {
		pemText = strings.TrimSpace(strings.ReplaceAll(pemText, "\r\n", "\n")) + "\n"
		signer, err = ssh.ParsePrivateKey([]byte(pemText))
		var missing *ssh.PassphraseMissingError
		if errors.As(err, &missing) {
			if passphrase == "" {
				return SSHKey{}, errors.New("This key needs a passphrase.")
			}
			raw, e := ssh.ParseRawPrivateKeyWithPassphrase([]byte(pemText), []byte(passphrase))
			if e != nil {
				return SSHKey{}, e
			}
			block, e := ssh.MarshalPrivateKey(raw, name)
			if e != nil {
				return SSHKey{}, e
			}
			pemText = string(pem.EncodeToMemory(block))
			signer, err = ssh.NewSignerFromKey(raw)
		}
	}
	if err != nil {
		return SSHKey{}, err
	}
	if name == "" {
		name = "id_" + strings.TrimPrefix(signer.PublicKey().Type(), "ssh-")
	}
	ref, err := a.store.keys.put(pemText, "")
	if err != nil {
		return SSHKey{}, err
	}
	k := SSHKey{ID: newID(), Name: name, Secret: ref,
		Public: strings.TrimSpace(string(ssh.MarshalAuthorizedKey(signer.PublicKey()))) + " " + name}
	return k, a.store.update(func(d *data) error { d.Keys = append(d.Keys, k); return nil })
}
