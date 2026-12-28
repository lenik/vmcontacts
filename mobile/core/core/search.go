// Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
// SPDX-License-Identifier: AGPL-3.0-or-later

package core

import "strings"

var searchKeys = map[string]bool{"tag": true, "state": true, "os": true, "proto": true, "protocol": true,
	"group": true, "host": true, "user": true, "is": true, "provider": true, "ip": true, "region": true, "country": true}

func tokenize(q string) []string {
	var out []string
	var cur strings.Builder
	quote := rune(0)
	flush := func() {
		if cur.Len() > 0 {
			out = append(out, cur.String())
			cur.Reset()
		}
	}
	for _, r := range q {
		switch {
		case quote != 0:
			if r == quote {
				quote = 0
			} else {
				cur.WriteRune(r)
			}
		case r == '"' || r == '\'':
			quote = r
		case r == ' ' || r == '\t':
			flush()
		default:
			cur.WriteRune(r)
		}
	}
	flush()
	return out
}

func searchText(c *Contact) string {
	parts := []string{c.Name, c.Description, c.OS, strings.Join(c.Tags, " "), c.PublicIP}
	for _, v := range c.Geo {
		parts = append(parts, v)
	}
	for _, e := range c.Endpoints {
		parts = append(parts, e.Host, e.User, e.Protocol, e.Label)
	}
	for k, v := range c.Metadata {
		parts = append(parts, k, v)
	}
	return strings.ToLower(strings.Join(parts, " "))
}

func (d *data) matches(c *Contact, query string) bool {
	text := ""
	for _, tok := range tokenize(query) {
		neg := strings.HasPrefix(tok, "-") && len(tok) > 1
		body := tok
		if neg {
			body = tok[1:]
		}
		key, val, sep := strings.Cut(body, ":")
		val = strings.ToLower(val)
		var hit bool
		if sep && val != "" && (searchKeys[key] || strings.HasPrefix(key, "meta.")) {
			hit = d.matchKey(c, key, val)
		} else {
			if text == "" {
				text = searchText(c)
			}
			hit = strings.Contains(text, strings.ToLower(body))
		}
		if hit == neg {
			return false
		}
	}
	return true
}

func (d *data) matchKey(c *Contact, key, val string) bool {
	anyEP := func(f func(Endpoint) bool) bool {
		for _, e := range c.Endpoints {
			if f(e) {
				return true
			}
		}
		return false
	}
	switch key {
	case "tag":
		tags := append([]string(nil), c.Tags...)
		for _, g := range d.ancestry(c.Group) {
			tags = append(tags, g.Tags...)
		}
		for _, t := range tags {
			if strings.ToLower(t) == val {
				return true
			}
		}
		return false
	case "state":
		switch val {
		case "down":
			val = "offline"
		case "up":
			val = "online"
		}
		return c.State == val
	case "os":
		return strings.ToLower(c.OS) == val
	case "proto", "protocol":
		return anyEP(func(e Endpoint) bool { return e.Protocol == val })
	case "group":
		return strings.Contains(strings.ToLower(d.groupPath(c.Group)), val)
	case "host":
		return anyEP(func(e Endpoint) bool { return strings.Contains(strings.ToLower(e.Host), val) })
	case "ip":
		return strings.Contains(c.publicIP(), val)
	case "region", "country":
		return strings.ToLower(c.Geo["code"]) == val || strings.Contains(strings.ToLower(c.regionText()), val)
	case "user":
		return anyEP(func(e Endpoint) bool { return strings.ToLower(d.resolve(c, e).User) == val })
	case "provider":
		a := d.account(c.Provider)
		return a != nil && (a.Kind == val || strings.Contains(strings.ToLower(a.Name), val))
	case "is":
		return map[string]bool{"favorite": c.Favorite, "stale": c.Stale, "template": c.Template, "imported": c.Provider != ""}[val]
	}
	mk := strings.TrimPrefix(key, "meta.")
	meta := map[string]string{}
	for _, g := range d.ancestry(c.Group) {
		for k, v := range g.Metadata {
			meta[k] = v
		}
	}
	for k, v := range c.Metadata {
		meta[k] = v
	}
	for k, v := range meta {
		if strings.ToLower(k) == mk {
			return strings.Contains(strings.ToLower(v), val)
		}
	}
	return false
}
