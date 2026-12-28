// Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
// SPDX-License-Identifier: AGPL-3.0-or-later

package main

import (
	"flag"
	"fmt"
	"os"
	"os/signal"
	"path/filepath"
	"syscall"

	"vmcontacts/mobile/core"
)

func main() {
	dir := flag.String("dir", defaultDir(), "data directory")
	flag.Parse()
	app, err := core.Open(*dir, nil)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
	defer app.Close()
	origin, err := app.Listen()
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
	fmt.Println(origin)
	ch := make(chan os.Signal, 1)
	signal.Notify(ch, syscall.SIGINT, syscall.SIGTERM)
	<-ch
}

func defaultDir() string {
	if h, err := os.UserConfigDir(); err == nil && h != "" {
		return filepath.Join(h, "vmcontacts")
	}
	home, _ := os.UserHomeDir()
	return filepath.Join(home, ".vmcontacts")
}
