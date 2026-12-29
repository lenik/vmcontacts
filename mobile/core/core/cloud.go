// Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
// SPDX-License-Identifier: AGPL-3.0-or-later

package core

import (
	"bytes"
	"crypto"
	"crypto/hmac"
	"crypto/rand"
	"crypto/rsa"
	"crypto/sha1"
	"crypto/sha256"
	"crypto/x509"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"encoding/pem"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"os/exec"
	"sort"
	"strings"
	"time"
)

func runLocal(args []string, timeout time.Duration) ([]byte, error) {
	if len(args) == 0 {
		return nil, errors.New("empty command")
	}
	cmd := exec.Command(args[0], args[1:]...)
	var buf bytes.Buffer
	cmd.Stdout, cmd.Stderr = &buf, &buf
	if err := cmd.Start(); err != nil {
		return nil, fmt.Errorf("Client not found: %s", args[0])
	}
	done := make(chan error, 1)
	go func() { done <- cmd.Wait() }()
	select {
	case err := <-done:
		if err != nil {
			msg := strings.TrimSpace(buf.String())
			if msg == "" {
				msg = err.Error()
			}
			return buf.Bytes(), errors.New(msg)
		}
		return buf.Bytes(), nil
	case <-time.After(timeout):
		cmd.Process.Kill()
		return buf.Bytes(), fmt.Errorf("%s timed out.", args[0])
	}
}

func runLocalJSON(args []string, timeout time.Duration, dest any) error {
	b, err := runLocal(args, timeout)
	if err != nil {
		return err
	}
	if dest == nil || len(bytes.TrimSpace(b)) == 0 {
		return nil
	}
	return json.Unmarshal(b, dest)
}

func parseIP(s string) net.IP { return net.ParseIP(strings.Trim(s, "[]")) }

// AWS EC2

type aws struct{ base }

type awsDesc struct {
	Reservations []struct {
		Instances []awsInst `json:"Instances"`
	} `json:"Reservations"`
	NextToken string `json:"NextToken"`
}

type awsInst struct {
	InstanceId        string `json:"InstanceId"`
	InstanceType      string `json:"InstanceType"`
	ImageId           string `json:"ImageId"`
	PublicIpAddress   string `json:"PublicIpAddress"`
	PublicDnsName     string `json:"PublicDnsName"`
	PrivateIpAddress  string `json:"PrivateIpAddress"`
	PlatformDetails   string `json:"PlatformDetails"`
	Platform          string `json:"Platform"`
	VpcId             string `json:"VpcId"`
	State             struct{ Name string }
	Placement         struct{ AvailabilityZone string }
	Tags              []struct{ Key, Value string }
	NetworkInterfaces []struct {
		NetworkInterfaceId string
		PrivateIpAddress   string
		Association        struct{ PublicIp string }
		PrivateIpAddresses []struct {
			PrivateIpAddress string
			Association      struct{ PublicIp string }
		}
	}
}

func uniqIPs(in []string) []string {
	var out []string
	for _, ip := range in {
		ip = strings.TrimSpace(strings.Split(ip, "/")[0])
		if ip != "" && !contains(out, ip) {
			out = append(out, ip)
		}
	}
	return out
}

func putIPs(meta map[string]string, pubs, privs []string) {
	pubs, privs = uniqIPs(pubs), uniqIPs(privs)
	if len(pubs) > 0 {
		meta["public_ip"] = pubs[0]
		if len(pubs) > 1 {
			meta["public_ips"] = strings.Join(pubs, ",")
		}
	}
	if len(privs) > 0 {
		meta["private_ip"] = privs[0]
		if len(privs) > 1 {
			meta["private_ips"] = strings.Join(privs, ",")
		}
	}
	if all := uniqIPs(append(append([]string{}, pubs...), privs...)); len(all) > 0 {
		meta["ips"] = strings.Join(all, ",")
	}
}

func (p *aws) key() (id, secret, region string, err error) {
	id = p.opt("access_key")
	secret = p.secret
	region = p.opt("region")
	if region == "" {
		err = errors.New("No region is configured.")
	}
	if id == "" || secret == "" {
		err = errors.New("The AWS access key is missing.")
	}
	return
}

func (p *aws) call(action, region string, extra url.Values) ([]byte, error) {
	id, secret, def, err := p.key()
	if err != nil {
		args := []string{"aws", "ec2", kebab(action), "--output", "json"}
		if region != "" {
			args = append(args, "--region", region)
		} else if def != "" {
			args = append(args, "--region", def)
		}
		for k, vs := range extra {
			args = append(args, "--"+kebab(k), strings.Join(vs, ","))
		}
		return runLocal(args, 60*time.Second)
	}
	if region == "" {
		region = def
	}
	q := url.Values{"Action": {action}, "Version": {"2016-11-15"}}
	for k, vs := range extra {
		q[k] = vs
	}
	body := q.Encode()
	req, err := http.NewRequest(http.MethodPost, "https://ec2."+region+".amazonaws.com/", strings.NewReader(body))
	if err != nil {
		return nil, err
	}
	req.Header.Set("Content-Type", "application/x-www-form-urlencoded; charset=utf-8")
	signAWS(req, []byte(body), id, secret, region, "ec2")
	cl, err := p.client(true, "", "")
	if err != nil {
		return nil, err
	}
	b, _, err := fetch(cl, req)
	return b, err
}

func kebab(s string) string {
	var b strings.Builder
	for i, r := range s {
		if r >= 'A' && r <= 'Z' {
			if i > 0 {
				b.WriteByte('-')
			}
			b.WriteRune(r + 32)
		} else {
			b.WriteRune(r)
		}
	}
	return b.String()
}

func signAWS(req *http.Request, payload []byte, key, secret, region, service string) {
	now := time.Now().UTC()
	amz := now.Format("20060102T150405Z")
	date := now.Format("20060102")
	sum := sha256.Sum256(payload)
	payloadHash := hex.EncodeToString(sum[:])
	req.Header.Set("X-Amz-Date", amz)
	req.Header.Set("Host", req.URL.Host)
	req.Header.Set("X-Amz-Content-Sha256", payloadHash)
	canonHeaders := "content-type:" + req.Header.Get("Content-Type") + "\nhost:" + req.URL.Host +
		"\nx-amz-content-sha256:" + payloadHash + "\nx-amz-date:" + amz + "\n"
	signed := "content-type;host;x-amz-content-sha256;x-amz-date"
	canon := strings.Join([]string{req.Method, "/", "", canonHeaders, signed, payloadHash}, "\n")
	ch := sha256.Sum256([]byte(canon))
	scope := date + "/" + region + "/" + service + "/aws4_request"
	sts := "AWS4-HMAC-SHA256\n" + amz + "\n" + scope + "\n" + hex.EncodeToString(ch[:])
	kDate := hmacSHA256([]byte("AWS4"+secret), []byte(date))
	kReg := hmacSHA256(kDate, []byte(region))
	kSvc := hmacSHA256(kReg, []byte(service))
	kSign := hmacSHA256(kSvc, []byte("aws4_request"))
	sig := hex.EncodeToString(hmacSHA256(kSign, []byte(sts)))
	req.Header.Set("Authorization", "AWS4-HMAC-SHA256 Credential="+key+"/"+scope+", SignedHeaders="+signed+", Signature="+sig)
}

func hmacSHA256(key, msg []byte) []byte {
	m := hmac.New(sha256.New, key)
	m.Write(msg)
	return m.Sum(nil)
}

func (p *aws) machines(region string) ([]*Machine, error) {
	var out []*Machine
	token := ""
	for {
		extra := url.Values{}
		if token != "" {
			extra.Set("NextToken", token)
		}
		b, err := p.call("DescribeInstances", region, extra)
		if err != nil {
			return nil, err
		}
		d, err := decodeAWSInstances(b)
		if err != nil {
			return nil, err
		}
		for _, r := range d.Reservations {
			for _, i := range r.Instances {
				if strings.EqualFold(i.State.Name, "terminated") {
					continue
				}
				out = append(out, awsMachine(i, region))
			}
		}
		if d.NextToken == "" {
			return out, nil
		}
		token = d.NextToken
	}
}

func awsMachine(i awsInst, region string) *Machine {
	ips := []string{i.PublicIpAddress}
	privs := []string{i.PrivateIpAddress}
	for _, n := range i.NetworkInterfaces {
		ips = append(ips, n.Association.PublicIp)
		privs = append(privs, n.PrivateIpAddress)
		for _, a := range n.PrivateIpAddresses {
			ips = append(ips, a.Association.PublicIp)
			privs = append(privs, a.PrivateIpAddress)
		}
	}
	ips, privs = uniqIPs(ips), uniqIPs(privs)
	name := i.InstanceId
	var tags []string
	for _, t := range i.Tags {
		if t.Key == "Name" && t.Value != "" {
			name = t.Value
		} else if t.Key != "" && !strings.HasPrefix(t.Key, "aws:") {
			if t.Value != "" {
				tags = append(tags, t.Key+"="+t.Value)
			} else {
				tags = append(tags, t.Key)
			}
		}
	}
	pub := first(ips)
	if pub == "" {
		pub = i.PublicDnsName
	}
	nics := []string{}
	for _, n := range i.NetworkInterfaces {
		if n.NetworkInterfaceId != "" {
			nics = append(nics, n.NetworkInterfaceId)
		}
	}
	meta := map[string]string{"instance_id": i.InstanceId, "instance_type": i.InstanceType, "region": region,
		"zone": i.Placement.AvailabilityZone, "image": i.ImageId, "image_id": i.ImageId, "vpc": i.VpcId, "nics": strings.Join(nics, ",")}
	putIPs(meta, ips, privs)
	return &Machine{ExternalID: i.InstanceId, Name: name, OS: guessOS(i.PlatformDetails, i.Platform, i.ImageId),
		State: normState(i.State.Name), Public: pub, Private: first(privs), Salt: i.InstanceId, Tags: tags,
		Metadata: meta}
}

func (p *aws) discover() ([]*Machine, error) {
	rs, err := regions(p.opt("region"), nil, "")
	if err != nil {
		return nil, err
	}
	var out []*Machine
	user := p.opt("user")
	for _, r := range rs {
		ms, err := p.machines(r)
		if err != nil {
			return nil, err
		}
		p.fillImages(ms, r)
		for _, m := range ms {
			m.User = user
		}
		out = append(out, ms...)
	}
	return out, nil
}

func (p *aws) status() (map[string]string, error) { return statusOf(p.discover()) }

func (p *aws) power(c *Contact, action string) error {
	region := c.Metadata["region"]
	if region == "" {
		region = p.opt("region")
	}
	if region == "" {
		return errors.New("No region is configured.")
	}
	name := map[string]string{"start": "StartInstances", "stop": "StopInstances", "reboot": "RebootInstances"}[action]
	_, err := p.call(name, region, url.Values{"InstanceId.1": {c.ExternalID}})
	return err
}

// Aliyun ECS

type aliyun struct{ base }

func (p *aliyun) call(action, region string, extra map[string]string) (map[string]any, error) {
	key := p.opt("access_key")
	secret := p.secret
	if key == "" || secret == "" {
		args := []string{"aliyun", "ecs", action, "--RegionId", region}
		for k, v := range extra {
			args = append(args, "--"+k, v)
		}
		var out map[string]any
		return out, runLocalJSON(args, 60*time.Second, &out)
	}
	q := map[string]string{
		"Format": "JSON", "Version": "2014-05-26", "AccessKeyId": key,
		"SignatureMethod": "HMAC-SHA1", "SignatureVersion": "1.0",
		"Timestamp":      time.Now().UTC().Format("2006-01-02T15:04:05Z"),
		"SignatureNonce": newID(), "Action": action, "RegionId": region,
	}
	for k, v := range extra {
		q[k] = v
	}
	keys := make([]string, 0, len(q))
	for k := range q {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	enc := func(s string) string { return strings.ReplaceAll(url.QueryEscape(s), "+", "%20") }
	var canon []string
	for _, k := range keys {
		canon = append(canon, enc(k)+"="+enc(q[k]))
	}
	stringToSign := "GET&%2F&" + enc(strings.Join(canon, "&"))
	mac := hmac.New(sha1.New, []byte(secret+"&"))
	mac.Write([]byte(stringToSign))
	q["Signature"] = base64.StdEncoding.EncodeToString(mac.Sum(nil))
	u := "https://ecs." + region + ".aliyuncs.com/?"
	parts := make([]string, 0, len(q))
	for k, v := range q {
		parts = append(parts, enc(k)+"="+enc(v))
	}
	cl, err := p.client(true, "", "")
	if err != nil {
		return nil, err
	}
	req, err := http.NewRequest(http.MethodGet, u+strings.Join(parts, "&"), nil)
	if err != nil {
		return nil, err
	}
	var out map[string]any
	if err := fetchJSON(cl, req, &out); err != nil {
		return nil, err
	}
	if code, _ := out["Code"].(string); code != "" {
		return nil, fmt.Errorf("%s: %v", code, out["Message"])
	}
	return out, nil
}

func (p *aliyun) discover() ([]*Machine, error) {
	rs, err := regions(p.opt("region"), nil, "cn-hangzhou")
	if err != nil {
		return nil, err
	}
	var out []*Machine
	user := p.opt("user")
	for _, region := range rs {
		page := 1
		for {
			data, err := p.call("DescribeInstances", region, map[string]string{
				"PageNumber": fmt.Sprint(page), "PageSize": "100",
			})
			if err != nil {
				return nil, err
			}
			inst := mapsAt(data, "Instances", "Instance")
			for _, item := range inst {
				m := aliMachine(item, region)
				m.User = user
				out = append(out, m)
			}
			total, _ := data["TotalCount"].(float64)
			if len(inst) == 0 || float64(len(out)) >= total {
				break
			}
			page++
		}
	}
	return out, nil
}

func mapsAt(m map[string]any, keys ...string) []map[string]any {
	var cur any = m
	for _, k := range keys {
		mm, _ := cur.(map[string]any)
		cur = mm[k]
	}
	switch v := cur.(type) {
	case []any:
		out := make([]map[string]any, 0, len(v))
		for _, x := range v {
			if mm, ok := x.(map[string]any); ok {
				out = append(out, mm)
			}
		}
		return out
	case map[string]any:
		return []map[string]any{v}
	}
	return nil
}

func jsStr(m map[string]any, k string) string {
	return Opts(m).Str(k)
}

func aliIPs(m map[string]any, path ...string) []string {
	var cur any = m
	for _, k := range path {
		mm, _ := cur.(map[string]any)
		cur = mm[k]
	}
	switch v := cur.(type) {
	case []any:
		out := make([]string, 0, len(v))
		for _, x := range v {
			if s, ok := x.(string); ok && s != "" {
				out = append(out, s)
			}
		}
		return out
	case string:
		if v != "" {
			return []string{v}
		}
	}
	return nil
}

func aliMachine(i map[string]any, region string) *Machine {
	id := jsStr(i, "InstanceId")
	pubs := aliIPs(i, "PublicIpAddress", "IpAddress")
	if eip, _ := i["EipAddress"].(map[string]any); eip != nil {
		if ip := jsStr(eip, "IpAddress"); ip != "" {
			pubs = append(pubs, ip)
		}
	}
	pubs = uniqIPs(pubs)
	privs := uniqIPs(append(aliIPs(i, "VpcAttributes", "PrivateIpAddress", "IpAddress"),
		aliIPs(i, "InnerIpAddress", "IpAddress")...))
	pub, priv := first(pubs), first(privs)
	var tags []string
	for _, t := range mapsAt(i, "Tags", "Tag") {
		k := jsStr(t, "TagKey")
		if k != "" && !strings.HasPrefix(k, "acs:") {
			tags = append(tags, k+"="+jsStr(t, "TagValue"))
		}
	}
	meta := map[string]string{"instance_id": id, "instance_type": jsStr(i, "InstanceType"),
		"region": or(jsStr(i, "RegionId"), region), "zone": jsStr(i, "ZoneId"), "image": jsStr(i, "ImageId")}
	putIPs(meta, pubs, privs)
	return &Machine{ExternalID: id, Name: or(jsStr(i, "InstanceName"), id),
		OS:    guessOS(jsStr(i, "OSType"), jsStr(i, "OSNameEn"), jsStr(i, "OSName")),
		State: normState(jsStr(i, "Status")), Public: pub, Private: priv, Description: jsStr(i, "Description"),
		Tags: tags, Salt: id, Metadata: meta}
}

func (p *aliyun) status() (map[string]string, error) { return statusOf(p.discover()) }

func (p *aliyun) power(c *Contact, action string) error {
	region := or(c.Metadata["region"], p.opt("region"))
	if region == "" {
		region = "cn-hangzhou"
	}
	name := map[string]string{"start": "StartInstance", "stop": "StopInstance", "reboot": "RebootInstance"}[action]
	_, err := p.call(name, region, map[string]string{"InstanceId": c.ExternalID})
	return err
}

// Google Cloud

type gcp struct{ base }

func (p *gcp) discover() ([]*Machine, error) {
	items, err := p.instances()
	if err != nil {
		return nil, err
	}
	project := p.opt("project")
	user := p.opt("user")
	var out []*Machine
	for _, i := range items {
		m := gcpMachine(i, project)
		m.User = user
		if p.flag("vnc", false) {
			m.Extra = []Endpoint{{Protocol: "tigervnc", Host: "127.0.0.1", Port: 5900,
				Options: Opts{"provider_extra": "vnc"}}}
		}
		out = append(out, m)
	}
	return out, nil
}

func (p *gcp) instances() ([]map[string]any, error) {
	if p.secret == "" {
		args := []string{"gcloud", "compute", "instances", "list", "--format=json", "--quiet"}
		if p.opt("project") != "" {
			args = append(args, "--project="+p.opt("project"))
		}
		var rows []map[string]any
		return rows, runLocalJSON(args, 90*time.Second, &rows)
	}
	tok, err := gcpToken(p.secret)
	if err != nil {
		return nil, err
	}
	project := p.opt("project")
	if project == "" {
		return nil, errors.New("No project is configured.")
	}
	cl, err := p.client(true, "", p.opt("proxy"))
	if err != nil {
		return nil, err
	}
	var items []map[string]any
	u := "https://compute.googleapis.com/compute/v1/projects/" + url.PathEscape(project) + "/aggregated/instances"
	for {
		req, err := http.NewRequest(http.MethodGet, u, nil)
		if err != nil {
			return nil, err
		}
		req.Header.Set("Authorization", "Bearer "+tok)
		var data map[string]any
		if err := fetchJSON(cl, req, &data); err != nil {
			return nil, err
		}
		scopes, _ := data["items"].(map[string]any)
		for _, s := range scopes {
			mm, _ := s.(map[string]any)
			for _, x := range asMaps(mm["instances"]) {
				items = append(items, x)
			}
		}
		token, _ := data["nextPageToken"].(string)
		if token == "" {
			return items, nil
		}
		u = "https://compute.googleapis.com/compute/v1/projects/" + url.PathEscape(project) +
			"/aggregated/instances?pageToken=" + url.QueryEscape(token)
	}
}

func asMaps(v any) []map[string]any {
	list, _ := v.([]any)
	out := make([]map[string]any, 0, len(list))
	for _, x := range list {
		if m, ok := x.(map[string]any); ok {
			out = append(out, m)
		}
	}
	return out
}

func gcpMachine(i map[string]any, project string) *Machine {
	id := jsStr(i, "id")
	name := or(jsStr(i, "name"), id)
	zone := tailURL(jsStr(i, "zone"))
	var ips, privs []string
	for _, n := range asMaps(i["networkInterfaces"]) {
		privs = append(privs, jsStr(n, "networkIP"))
		ips = append(ips, jsStr(n, "ipv6Address"))
		for _, a := range asMaps(n["accessConfigs"]) {
			ips = append(ips, jsStr(a, "natIP"))
		}
		for _, a := range asMaps(n["ipv6AccessConfigs"]) {
			ips = append(ips, jsStr(a, "externalIpv6"))
		}
	}
	ips, privs = uniqIPs(ips), uniqIPs(privs)
	private := first(privs)
	var licenses []string
	for _, d := range asMaps(i["disks"]) {
		for _, x := range asMaps(i["licenses"]) {
			_ = x
		}
		if raw, ok := d["licenses"].([]any); ok {
			for _, x := range raw {
				if s, ok := x.(string); ok {
					licenses = append(licenses, tailURL(s))
				}
			}
		}
	}
	status := jsStr(i, "status")
	state := normState(status)
	if strings.EqualFold(status, "TERMINATED") || strings.EqualFold(status, "SUSPENDED") {
		state = "stopped"
	}
	var tags []string
	if labels, _ := i["labels"].(map[string]any); labels != nil {
		for k, v := range labels {
			if strings.HasPrefix(k, "goog-") {
				continue
			}
			tags = append(tags, k+"="+fmt.Sprint(v))
		}
	}
	if t, _ := i["tags"].(map[string]any); t != nil {
		for _, x := range asMaps(map[string]any{"x": t["items"]}) {
			_ = x
		}
		if items, ok := t["items"].([]any); ok {
			for _, x := range items {
				if s, ok := x.(string); ok {
					tags = append(tags, s)
				}
			}
		}
	}
	region := zone
	if i := strings.LastIndex(zone, "-"); i > 0 {
		region = zone[:i]
	}
	meta := map[string]string{"instance_id": id, "instance_name": name, "instance_type": tailURL(jsStr(i, "machineType")),
		"project": project, "region": region, "zone": zone, "image": first(licenses)}
	putIPs(meta, ips, privs)
	return &Machine{ExternalID: id, Name: name, OS: guessOS(licenses...), State: state, Public: first(ips),
		Private: private, Description: jsStr(i, "description"), Tags: tags, Salt: id, Metadata: meta}
}

func tailURL(s string) string {
	s = strings.TrimRight(s, "/")
	if i := strings.LastIndex(s, "/"); i >= 0 {
		return s[i+1:]
	}
	return s
}

func gcpToken(saJSON string) (string, error) {
	var sa struct {
		ClientEmail string `json:"client_email"`
		PrivateKey  string `json:"private_key"`
		TokenURI    string `json:"token_uri"`
	}
	if err := json.Unmarshal([]byte(saJSON), &sa); err != nil {
		return "", errors.New("Invalid service account key.")
	}
	if sa.TokenURI == "" {
		sa.TokenURI = "https://oauth2.googleapis.com/token"
	}
	block, _ := pem.Decode([]byte(sa.PrivateKey))
	if block == nil {
		return "", errors.New("Invalid service account key.")
	}
	key, err := parseRSA(block.Bytes)
	if err != nil {
		return "", err
	}
	now := time.Now().Unix()
	header, _ := json.Marshal(map[string]string{"alg": "RS256", "typ": "JWT"})
	claims, _ := json.Marshal(map[string]any{
		"iss": sa.ClientEmail, "scope": "https://www.googleapis.com/auth/compute",
		"aud": sa.TokenURI, "iat": now, "exp": now + 3600,
	})
	enc := func(b []byte) string { return base64.RawURLEncoding.EncodeToString(b) }
	msg := enc(header) + "." + enc(claims)
	sum := sha256.Sum256([]byte(msg))
	sig, err := rsa.SignPKCS1v15(rand.Reader, key, crypto.SHA256, sum[:])
	if err != nil {
		return "", err
	}
	form := url.Values{"grant_type": {"urn:ietf:params:oauth:grant-type:jwt-bearer"}, "assertion": {msg + "." + enc(sig)}}
	resp, err := http.Post(sa.TokenURI, "application/x-www-form-urlencoded", strings.NewReader(form.Encode()))
	if err != nil {
		return "", err
	}
	defer resp.Body.Close()
	body, _ := io.ReadAll(io.LimitReader(resp.Body, 1<<20))
	var tok struct {
		AccessToken string `json:"access_token"`
		Error       string `json:"error"`
	}
	json.Unmarshal(body, &tok)
	if tok.AccessToken == "" {
		return "", fmt.Errorf("Google token: %s", or(tok.Error, resp.Status))
	}
	return tok.AccessToken, nil
}

func parseRSA(der []byte) (*rsa.PrivateKey, error) {
	if k, err := x509.ParsePKCS8PrivateKey(der); err == nil {
		if rk, ok := k.(*rsa.PrivateKey); ok {
			return rk, nil
		}
	}
	return x509.ParsePKCS1PrivateKey(der)
}

func (p *gcp) status() (map[string]string, error) { return statusOf(p.discover()) }

func (p *gcp) power(c *Contact, action string) error {
	zone := c.Metadata["zone"]
	name := or(c.Metadata["instance_name"], c.Name)
	if zone == "" || name == "" {
		return errors.New("The instance zone is missing.")
	}
	verb := map[string]string{"start": "start", "stop": "stop", "reboot": "reset"}[action]
	if p.secret == "" {
		args := []string{"gcloud", "compute", "instances", verb, name, "--zone=" + zone, "--quiet"}
		if p.opt("project") != "" {
			args = append(args, "--project="+p.opt("project"))
		}
		_, err := runLocal(args, 90*time.Second)
		return err
	}
	tok, err := gcpToken(p.secret)
	if err != nil {
		return err
	}
	project := or(p.opt("project"), c.Metadata["project"])
	u := fmt.Sprintf("https://compute.googleapis.com/compute/v1/projects/%s/zones/%s/instances/%s/%s",
		url.PathEscape(project), url.PathEscape(zone), url.PathEscape(name), verb)
	req, err := http.NewRequest(http.MethodPost, u, strings.NewReader("{}"))
	if err != nil {
		return err
	}
	req.Header.Set("Authorization", "Bearer "+tok)
	req.Header.Set("Content-Type", "application/json")
	cl, err := p.client(true, "", p.opt("proxy"))
	if err != nil {
		return err
	}
	_, _, err = fetch(cl, req)
	return err
}

// OpenStack

type openstack struct{ base }

func (p *openstack) discover() ([]*Machine, error) {
	if p.opt("auth_url") == "" || p.opt("username") == "" {
		args := []string{"openstack", "server", "list", "--long", "-f", "json"}
		if p.opt("region") != "" {
			args = append([]string{"openstack", "--os-region-name", p.opt("region")}, args[1:]...)
		}
		var rows []map[string]any
		if err := runLocalJSON(args, 60*time.Second, &rows); err != nil {
			return nil, err
		}
		var out []*Machine
		user := p.opt("user")
		for _, r := range rows {
			m := osMachineCLI(r)
			m.User = user
			out = append(out, m)
		}
		return out, nil
	}
	tok, compute, err := p.token()
	if err != nil {
		return nil, err
	}
	cl, err := p.client(true, "", "")
	if err != nil {
		return nil, err
	}
	req, err := http.NewRequest(http.MethodGet, strings.TrimRight(compute, "/")+"/servers/detail", nil)
	if err != nil {
		return nil, err
	}
	req.Header.Set("X-Auth-Token", tok)
	var data struct {
		Servers []osServer `json:"servers"`
	}
	if err := fetchJSON(cl, req, &data); err != nil {
		return nil, err
	}
	user := p.opt("user")
	out := make([]*Machine, 0, len(data.Servers))
	for _, s := range data.Servers {
		m := osMachine(s)
		m.User = user
		out = append(out, m)
	}
	return out, nil
}

type osServer struct {
	ID, Name, Status string
	Flavor           struct {
		ID, OriginalName string `json:"original_name"`
	}
	Image     struct{ ID, Name string }
	Addresses map[string][]struct {
		Addr string `json:"addr"`
	} `json:"addresses"`
	Metadata map[string]string
}

func osMachine(s osServer) *Machine {
	var pubs, privs []string
	for _, addrs := range s.Addresses {
		for _, a := range addrs {
			ip := netParse(a.Addr)
			if ip == nil {
				continue
			}
			if ip.IsPrivate() {
				privs = append(privs, a.Addr)
			} else {
				pubs = append(pubs, a.Addr)
			}
		}
	}
	pubs, privs = uniqIPs(pubs), uniqIPs(privs)
	pub, priv := first(pubs), first(privs)
	meta := map[string]string{"server_id": s.ID, "flavor": or(s.Flavor.OriginalName, s.Flavor.ID),
		"image": or(s.Image.Name, s.Image.ID)}
	putIPs(meta, pubs, privs)
	return &Machine{ExternalID: s.ID, Name: or(s.Name, s.ID), OS: guessOS(s.Image.Name), State: normState(s.Status),
		Public: pub, Private: priv, Metadata: meta}
}

func osMachineCLI(r map[string]any) *Machine {
	id := jsStr(r, "ID")
	pub, priv := splitAddresses(r["Networks"])
	image := jsStr(r, "Image Name")
	if image == "" {
		image = jsStr(r, "Image")
	}
	return &Machine{ExternalID: id, Name: or(jsStr(r, "Name"), id), OS: guessOS(image), State: normState(jsStr(r, "Status")),
		Public: pub, Private: priv, Metadata: map[string]string{"server_id": id, "flavor": jsStr(r, "Flavor"),
			"image": image, "zone": jsStr(r, "Availability Zone"), "private_ip": priv, "public_ip": pub}}
}

func splitAddresses(v any) (pub, priv string) {
	switch t := v.(type) {
	case map[string]any:
		for _, x := range t {
			p, r := splitAddresses(x)
			if pub == "" {
				pub = p
			}
			if priv == "" {
				priv = r
			}
		}
	case []any:
		for _, x := range t {
			p, r := splitAddresses(x)
			if pub == "" {
				pub = p
			}
			if priv == "" {
				priv = r
			}
		}
	case string:
		for _, ip := range strings.FieldsFunc(t, func(r rune) bool {
			return r == ',' || r == ' ' || r == ';'
		}) {
			n := netParse(ip)
			if n == nil {
				continue
			}
			if n.IsPrivate() {
				if priv == "" {
					priv = ip
				}
			} else if pub == "" {
				pub = ip
			}
		}
	}
	return
}

func netParse(s string) net.IP { return parseIP(s) }

func (p *openstack) token() (token, compute string, err error) {
	body, _ := json.Marshal(map[string]any{
		"auth": map[string]any{
			"identity": map[string]any{
				"methods": []string{"password"},
				"password": map[string]any{"user": map[string]any{
					"name": p.opt("username"), "password": p.secret,
					"domain": map[string]string{"name": or(p.opt("domain"), "Default")},
				}},
			},
			"scope": map[string]any{"project": map[string]any{
				"name": p.opt("project"), "domain": map[string]string{"name": or(p.opt("domain"), "Default")},
			}},
		},
	})
	u := strings.TrimRight(p.opt("auth_url"), "/")
	if !strings.HasSuffix(u, "/auth/tokens") {
		if !strings.Contains(u, "/v3") {
			u += "/v3"
		}
		u += "/auth/tokens"
	}
	cl, err := p.client(true, "", "")
	if err != nil {
		return "", "", err
	}
	req, err := http.NewRequest(http.MethodPost, u, strings.NewReader(string(body)))
	if err != nil {
		return "", "", err
	}
	req.Header.Set("Content-Type", "application/json")
	respBody, hdr, err := fetch(cl, req)
	if err != nil {
		return "", "", err
	}
	token = hdr.Get("X-Subject-Token")
	var cat struct {
		Token struct {
			Catalog []struct {
				Type      string `json:"type"`
				Endpoints []struct {
					Interface, URL, Region string
				}
			} `json:"catalog"`
		} `json:"token"`
	}
	json.Unmarshal(respBody, &cat)
	want := p.opt("region")
	for _, s := range cat.Token.Catalog {
		if s.Type != "compute" {
			continue
		}
		for _, e := range s.Endpoints {
			if e.Interface == "public" && (want == "" || e.Region == want) {
				return token, e.URL, nil
			}
		}
	}
	return token, "", errors.New("No compute endpoint in the service catalog.")
}

func (p *openstack) status() (map[string]string, error) { return statusOf(p.discover()) }

func (p *openstack) power(c *Contact, action string) error {
	if p.opt("auth_url") == "" {
		args := []string{"openstack", "server", action, c.ExternalID}
		if p.opt("region") != "" {
			args = []string{"openstack", "--os-region-name", p.opt("region"), "server", action, c.ExternalID}
		}
		_, err := runLocal(args, 120*time.Second)
		return err
	}
	tok, compute, err := p.token()
	if err != nil {
		return err
	}
	body := `{"os-start":null}`
	switch action {
	case "stop":
		body = `{"os-stop":null}`
	case "reboot":
		body = `{"reboot":{"type":"SOFT"}}`
	}
	req, err := http.NewRequest(http.MethodPost, strings.TrimRight(compute, "/")+"/servers/"+c.ExternalID+"/action", strings.NewReader(body))
	if err != nil {
		return err
	}
	req.Header.Set("X-Auth-Token", tok)
	req.Header.Set("Content-Type", "application/json")
	cl, err := p.client(true, "", "")
	if err != nil {
		return err
	}
	_, _, err = fetch(cl, req)
	return err
}
