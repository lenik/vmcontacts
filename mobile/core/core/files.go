// Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
// SPDX-License-Identifier: AGPL-3.0-or-later

package core

import (
	"bytes"
	"errors"
	"io"
	"os"
	"path"
	"sort"
	"strings"
	"sync"
	"time"

	"github.com/pkg/sftp"
	"golang.org/x/crypto/ssh"
)

type fileSession struct {
	id   string
	cl   *ssh.Client
	fs   *sftp.Client
	root bool
	sudo string
	pass string
	mu   sync.Mutex
	used time.Time
}

type fileEntry struct {
	Name string  `json:"name"`
	Dir  bool    `json:"dir"`
	Link bool    `json:"link"`
	Size int64   `json:"size"`
	Time float64 `json:"time"`
	Mode string  `json:"mode"`
}

var errSudo = errors.New("A sudo password is required.")

const sftpProbe = `for p in /usr/lib/openssh/sftp-server /usr/libexec/openssh/sftp-server /usr/lib/ssh/sftp-server ` +
	`/usr/libexec/sftp-server /usr/lib/sftp-server /usr/lib64/ssh/sftp-server $(command -v sftp-server 2>/dev/null); ` +
	`do case $p in /*) [ -x $p ] && { echo $p; break; };; esac; done; id -u; ` +
	`command -v sudo >/dev/null && echo sudo || { command -v doas >/dev/null && echo doas; }`

func (a *App) openFiles(c *Contact, password, sudoPass string, root bool) (*fileSession, error) {
	i, err := sshIndex(c)
	if err != nil {
		return nil, err
	}
	t, err := a.target(c, i)
	if err != nil {
		return nil, err
	}
	cl, err := a.sshFor(t, password)
	if err != nil {
		return nil, err
	}
	f := &fileSession{id: newID(), cl: cl, root: root, used: time.Now()}
	if root {
		f.pass = or(sudoPass, or(password, t.password))
		if f.pass == "" {
			for _, e := range c.Endpoints {
				if p := a.store.keys.get(e.Credential); p != "" {
					f.pass = p
					break
				}
			}
		}
		err = f.startRoot()
	} else {
		f.fs, err = sftp.NewClient(cl)
	}
	if err != nil {
		cl.Close()
		return nil, err
	}
	a.mu.Lock()
	a.files[f.id] = f
	a.mu.Unlock()
	return f, nil
}

func (f *fileSession) startRoot() error {
	out, err := runSSH(f.cl, sftpProbe, nil, 20*time.Second)
	if err != nil {
		return err
	}
	lines := strings.Fields(out)
	server := ""
	for _, l := range lines {
		if strings.HasPrefix(l, "/") {
			server = l
			break
		}
	}
	if server == "" {
		return errors.New("No sftp-server was found on the remote host.")
	}
	cmd := server
	feed := ""
	switch {
	case contains(lines, "0"):
	case contains(lines, "sudo"):
		if _, err := runSSH(f.cl, "sudo -n true", nil, 15*time.Second); err == nil {
			f.sudo, cmd = "sudo -n", "sudo -n "+server
			break
		}
		if f.pass == "" {
			return errSudo
		}
		if _, err := runSSH(f.cl, "sudo -S -p '' true", []byte(f.pass+"\n"), 15*time.Second); err != nil {
			return errSudo
		}
		f.sudo = "sudo -S -p ''"
		// Read the password line byte by byte so the SFTP stream stays intact.
		cmd = `sudo -S -p 'VMC:' ` + server
		feed = f.pass + "\n"
	case contains(lines, "doas"):
		f.sudo, cmd = "doas -n", "doas -n "+server
	default:
		return errors.New("sudo is not available on the remote host.")
	}
	s, err := f.cl.NewSession()
	if err != nil {
		return err
	}
	in, _ := s.StdinPipe()
	outp, _ := s.StdoutPipe()
	errp, _ := s.StderrPipe()
	if err := s.Start(cmd); err != nil {
		return err
	}
	if feed != "" {
		seen := make(chan bool, 1)
		go func() {
			var b bytes.Buffer
			one := make([]byte, 1)
			for {
				if _, err := errp.Read(one); err != nil {
					seen <- false
					return
				}
				b.WriteByte(one[0])
				if bytes.HasSuffix(b.Bytes(), []byte("VMC:")) {
					seen <- true
					io.Copy(io.Discard, errp)
					return
				}
			}
		}()
		select {
		case ok := <-seen:
			if ok {
				io.WriteString(in, feed)
			}
		case <-time.After(3 * time.Second):
		}
	} else {
		go io.Copy(io.Discard, errp)
	}
	f.fs, err = sftp.NewClientPipe(outp, in)
	return err
}

func (f *fileSession) shell(args ...string) (string, error) {
	cmd := shellJoin(args...)
	var in []byte
	if f.sudo != "" {
		cmd = f.sudo + " " + cmd
		if strings.HasPrefix(f.sudo, "sudo -S") {
			in = []byte(f.pass + "\n")
		}
	}
	return runSSH(f.cl, cmd, in, 120*time.Second)
}

func (f *fileSession) home() string {
	if f.root {
		if st, err := f.fs.Stat("/root"); err == nil && st.IsDir() {
			return "/root"
		}
	}
	h, err := f.fs.Getwd()
	if err != nil {
		return "/"
	}
	return h
}

func (f *fileSession) list(dir string) ([]fileEntry, error) {
	infos, err := f.fs.ReadDir(dir)
	if err != nil {
		return nil, err
	}
	out := make([]fileEntry, 0, len(infos))
	for _, i := range infos {
		e := fileEntry{Name: i.Name(), Dir: i.IsDir(), Size: i.Size(), Time: float64(i.ModTime().Unix()),
			Mode: i.Mode().String(), Link: i.Mode()&os.ModeSymlink != 0}
		if e.Link {
			if st, err := f.fs.Stat(path.Join(dir, i.Name())); err == nil {
				e.Dir = st.IsDir()
			}
		}
		out = append(out, e)
	}
	sort.Slice(out, func(i, j int) bool {
		if out[i].Dir != out[j].Dir {
			return out[i].Dir
		}
		return strings.ToLower(out[i].Name) < strings.ToLower(out[j].Name)
	})
	return out, nil
}

func (f *fileSession) remove(p string) error {
	st, err := f.fs.Lstat(p)
	if err != nil {
		return err
	}
	if !st.IsDir() {
		return f.fs.Remove(p)
	}
	if path.Clean(p) == "/" {
		return errors.New("Refusing to remove /.")
	}
	if _, err := f.shell("rm", "-rf", "--", p); err == nil {
		return nil
	}
	return f.fs.RemoveAll(p)
}

func (f *fileSession) copy(src, dst string) error {
	_, err := f.shell("cp", "-a", "--", src, dst)
	return err
}

func (a *App) fileSession(id string) (*fileSession, error) {
	a.mu.Lock()
	f := a.files[id]
	a.mu.Unlock()
	if f == nil {
		return nil, errors.New("The file session has ended.")
	}
	f.mu.Lock()
	f.used = time.Now()
	f.mu.Unlock()
	return f, nil
}

func (a *App) closeFiles(id string) {
	a.mu.Lock()
	f := a.files[id]
	delete(a.files, id)
	a.mu.Unlock()
	if f != nil {
		f.fs.Close()
		f.cl.Close()
	}
}

func (a *App) reapFiles() {
	a.mu.Lock()
	var old []string
	for id, f := range a.files {
		f.mu.Lock()
		if time.Since(f.used) > 15*time.Minute {
			old = append(old, id)
		}
		f.mu.Unlock()
	}
	a.mu.Unlock()
	for _, id := range old {
		a.closeFiles(id)
	}
}
